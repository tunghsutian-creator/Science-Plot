"""A saved page renders and releases the exact independently pinned panels."""
import csv
from copy import deepcopy
import json
from pathlib import Path

from PIL import Image
import pymupdf
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.panel_assembly import archive_source_data
from test_ftir_stack_archive_review import _source as spectral_source


def _dsc(path: Path, first: float, sample: str = "A"):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerows((("Temperature", "Heat Flow"), ("C", "W/g"), (sample, sample)))
        writer.writerows((40 + point * 2, None if point == 6 else first + point * .01)
                         for point in range(15))
    return path


def _triplet(result):
    with Path(result["source_data"]).open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == result["data_rows"]
    pdf = Path(result["pdf"])
    assert file_sha256(pdf) == result["pdf_sha256"] == result["tiff_source_pdf_sha256"]
    assert file_sha256(Path(result["source_data"])) == result["source_data_sha256"]
    assert {row["pdf_sha256"] for row in rows} == {result["pdf_sha256"]}
    with pymupdf.open(pdf) as native, Image.open(result["tiff"]) as image:
        page, = native
        pixels = page.get_pixmap(dpi=300, alpha=False, colorspace=pymupdf.csRGB)
        assert image.info["dpi"] == (300., 300.) and image.size == (pixels.width, pixels.height)
        assert image.tobytes() == pixels.samples and page.get_drawings()
        return rows, (page.rect, page.get_text(), page.get_drawings(), len(page.get_images()))


@pytest.mark.comprehensive
def test_exact_saved_page_publication_scopes_two_families_and_distinct_revisions(tmp_path, capfd, monkeypatch):
    def cli(*args, code=0):
        status = main([*map(str, args), "--json"])
        reply = json.loads(capfd.readouterr().out)
        assert status == code, json.dumps(reply, ensure_ascii=False)
        return reply

    def wire(name, payload):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def save_task(name, source, rule, *args):
        task = tmp_path / name
        coordinates = ("--x", "temperature", "--y", "heat_flow") if rule != "ftir_spectrum" else ()
        result = cli("task", "create", source, "--rule", rule, "--task-dir", task, "--full", *coordinates, *args)
        if result["status"] == "needs_input":
            assert result["question"]["field"] == "semantic_plan", result
            confirmed = {"expected_question_id": result["question"]["question_id"], "confirm_plan": True}
            result = cli("task", "resume", task, "--response", wire(name + " approval", confirmed), "--full")
        return result["result"]

    archive = tmp_path / "Paper.sciplot"
    old_dsc = _dsc(tmp_path / "Old DSC.csv", .31)
    new_dsc = _dsc(tmp_path / "Corrected DSC.csv", .76)
    dsc_sha, corrected_sha = file_sha256(old_dsc), file_sha256(new_dsc)
    old_ftir = spectral_source(tmp_path / "Retained FTIR.csv", 2, 31)
    ftir_sha = file_sha256(old_ftir)
    dsc = save_task("DSC", old_dsc, "ordinary_xy", "--project-file", archive)
    project_id = dsc["project_id"]
    stack = save_task("FTIR", old_ftir, "ftir_spectrum", "--curve-display", "stacked_offset",
                      "--append-to", archive, "--expected-project-id", project_id,
                      "--expected-generation", dsc["generation"])
    unrelated = _dsc(tmp_path / "Do not publish.csv", 1024.25, "Private unselected")
    unselected = save_task("Other", unrelated, "dsc_curve", "--append-to", archive, "--expected-generation", stack["generation"])

    image = tmp_path / "Image.png"
    Image.new("RGB", (24, 18), (17, 49, 91)).save(image)
    image_sha = file_sha256(image)
    grid = {"op": "create_page", "name": "Paper", "rows": 2, "columns": 2,
            "width_mm": 289, "height_mm": 192, "row_weights": [1., 1.2], "column_weights": [1., 1.3]}

    def panel(identity, plot_id, row, column):
        return {"op": "add_figure", "id": identity, "plot_id": plot_id, "row": row, "column": column}

    main_page = [grid, panel("dsc-first", dsc["plot_id"], 0, 0), panel("selected-spectra", stack["plot_id"], 0, 1),
                 panel("dsc-second", dsc["plot_id"], 1, 0),
                 {"op": "add_asset", "id": "selected-diagram", "row": 1, "column": 1, "source": {
                     "kind": "archive_asset_import", "binding": {"path": str(image), "expected_sha256": image_sha}}},
                 {"op": "set_crop", "id": "selected-diagram", "crop": [.125, .25, .875, 1.]}]

    def compose(page, ops, previous=None):
        before = [] if previous is None else ["--expected-revision", previous]
        return cli("compose", "archive-apply", archive, "--page", page, *before,
                   "--operations", "@" + str(wire(page + " operations", ops)))

    assert compose("paper", main_page)["revision"] == 0
    assert compose("response", [{**grid, "name": "Response"}, *deepcopy(main_page[1:])])["revision"] == 0
    last = cli("plot", "open", archive, "--figure", dsc["plot_id"], "--direct")
    target_layer, = (key for key, target in last["edit_targets"].items() if target["kind"] == "layer")
    # Genuine current-mode paper before the input correction, for visual parity.
    formats = "pdf,tiff_300,source_data"

    def release(page, rev, name, *, gen=None, historic=False, code=0, pdf=False, pins=True, project=project_id):
        exact = ["--source-policy", "exact_saved_bindings"] if historic else []
        expected = [] if gen is None else ["--expected-generation", gen]
        dest = tmp_path / name
        return cli("compose", "archive-export-pdf" if pdf else "archive-export-source-data", archive,
                   "--page", page, "--expected-revision", rev, "--out", dest, *expected, *exact,
                   *(["--project-id", project] if pins else []), *([] if pdf else ["--formats", formats]), code=code)

    before_release = release("paper", 0, "Originally submitted")
    before_rows, before_pdf = _triplet(before_release)
    assert before_pdf[3] == 1
    old_dsc.unlink()
    old_ftir.unlink()
    unrelated.unlink()
    image.unlink()

    current_source = ("plot", "replace-series-source", archive, new_dsc, "--plot-id", dsc["plot_id"], "--revision", 0,
                      "--expected-generation", last["generation"], "--x-column", 0, "--y-column", 1,
                      "--layer-id", target_layer, "--direct")
    requested = cli(*current_source)
    approval = requested["apply_request"]
    current = cli(*current_source, "--apply", "--plan-id", approval["plan_id"], "--source-sha256", approval["source_sha256"])
    assert current["revision"] == 1
    spectra_start = cli("plot", "open", archive, "--figure", stack["plot_id"], "--direct")
    caption = "Revised spectra title"
    spectra_edit = {"mode": "apply", "plot_id": stack["plot_id"], "base_revision": 0,
                    "expected_project_id": project_id, "expected_revision": spectra_start["revision_token"],
                    "property": "axis.label", "target_id": "axis:x", "value": caption, "idempotency_key": "changed FTIR caption"}
    spectra_current = cli("plot", "intent", archive, "--request", wire("FTIR caption", spectra_edit), "--direct")
    assert spectra_current["revision"] == 1 and spectra_current["scientific_hash"] == spectra_start["scientific_hash"]
    # A mixed saved plate must not look up old vs new twice through one plot ID.
    rebind = {"op": "rebind_figure", "id": "dsc-second", "expected_plot_revision": current["revision"]}
    assert compose("response", [rebind], previous=0)["revision"] == 1
    new_dsc.unlink()
    archive = archive.rename(tmp_path / "Offline Paper.sciplot")
    mixed_gen = cli("plot", "open", archive, "--figure", dsc["plot_id"], "--direct")["generation"]
    before_mixed = file_sha256(archive), archive.stat().st_ino
    assert release("response", 1, "mixed-current-stale", code=1)["reason_code"] == "assembly_archive_source_stale"
    mixed = release("response", 1, "Mixed old and new", gen=mixed_gen, historic=True)
    mixed_rows, _ = _triplet(mixed)
    pins = {(r["panel_id"], r["plot_revision"], r["source_sha256"]) for r in mixed_rows if r["plot_id"] == dsc["plot_id"]}
    assert pins == {("dsc-first", "0", dsc_sha), ("dsc-second", "1", corrected_sha)}
    assert {(panel["id"], panel["evidence"]["source"]["revision"]) for panel in mixed["panels"]
            if panel["evidence"]["source"].get("plot_id") == dsc["plot_id"]} == {
                ("dsc-first", 0), ("dsc-second", 1)}
    assert (file_sha256(archive), archive.stat().st_ino) == before_mixed
    rebind["id"] = "dsc-first"
    new_caption = {**rebind, "id": "selected-spectra", "expected_plot_revision": spectra_current["revision"]}
    assert compose("response", [rebind, new_caption], previous=1)["revision"] == 2
    gen = cli("plot", "open", archive, "--figure", dsc["plot_id"], "--direct")["generation"]
    fence = file_sha256(archive), archive.stat().st_ino

    assert release("paper", 0, "ordinary-stale", code=1)["reason_code"] == "assembly_archive_source_stale"
    for name, pins in (("old-generation", {"gen": last["generation"]}), ("wrong-identity", {"project": "wrong"}),
                       ("no-pin", {"pins": False}), ("missing-generation", {"gen": None})):
        options = {"gen": gen, **pins}
        assert release("paper", 0, name, historic=True, code=1, **options)["reason_code"]
        assert not (tmp_path / name).exists()
    assert release("response", 1, "overwritten", gen=gen, historic=True, code=1)["reason_code"] == "assembly_revision_conflict"
    assert not (tmp_path / "overwritten").exists()

    events = []
    native = PersistentWorker.run

    def watch(self, command, **kwargs):
        events.append(command[3])
        return native(self, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", watch)
    historical = release("paper", 0, "Historical plate", gen=gen, historic=True)
    assert historical["source_policy"] == "exact_saved_bindings"
    assert historical["source_currentness"] == "saved_bindings_verified" and historical["generation"] == gen
    baseline_counts = tuple(events)
    assert baseline_counts
    events.clear()
    rebound = release("response", 2, "Current plate", gen=gen)
    assert tuple(events) == baseline_counts
    old_rows, old_pdf = _triplet(historical)
    new_rows, new_pdf = _triplet(rebound)
    assert before_pdf == old_pdf
    assert old_pdf[0] == new_pdf[0] and old_pdf[2] != new_pdf[2]
    assert caption not in old_pdf[1] and caption in new_pdf[1]
    assert {(row["page_id"], row["page_revision"]) for row in old_rows} == {("paper", "0")}
    assert {(row["page_id"], row["page_revision"]) for row in new_rows} == {("response", "2")}
    dsc_layers = {"dsc-first", "dsc-second"}
    for emitted, expected_sha, expected_y, expected_revision in (
            (old_rows, dsc_sha, .31, "0"), (new_rows, corrected_sha, .76, "1")):
        assert {r["source_sha256"] for r in emitted} == {expected_sha, ftir_sha, image_sha}
        for panel_id in dsc_layers:
            rows = [r for r in emitted if r["panel_id"] == panel_id and r["quantity"] == "y"]
            assert {r["plot_revision"] for r in rows} == {expected_revision}
            assert [int(r["row_0"]) for r in rows] == list(range(3, 18))
            assert all(r["raw_value"] == r["mapped_value"] == r["plotted_value"] for r in rows)
            assert float(rows[0]["raw_value"]) == expected_y and rows[6]["raw_value"] == ""
        spectra = [r for r in emitted if r["panel_id"] == "selected-spectra" and r["quantity"] == "y"]
        assert len(spectra) == 62 and {s["display_policy"] for s in spectra} == {"spectral_stack_v1"}
        assert {s["plot_revision"] for s in spectra} == {expected_revision}
        assert float(spectra[0]["raw_value"]) == pytest.approx(float(spectra[0]["mapped_value"]))
        assert abs(float(spectra[0]["mapped_value"]) - float(spectra[0]["plotted_value"])) > 1.
        assert all(unselected["plot_id"] != r["plot_id"] and r["sample"] != "Private unselected" for r in emitted)

    events.clear()
    assert release("paper", 0, "Historical plate", gen=gen, historic=True, code=1)["reason_code"] == "assembly_output_exists"
    assert not events
    exact_pdf = release("paper", 0, "Historical PDF.pdf", gen=gen, historic=True, pdf=True)
    assert exact_pdf["source_currentness"] == "saved_bindings_verified"
    with pymupdf.open(exact_pdf["pdf"]) as document:
        result, = document
        assert (result.rect, result.get_text(), result.get_drawings(), len(result.get_images())) == old_pdf

    old_rows_fn = archive_source_data._figure_rows
    def partial(session, owner, figure, curves, **options):
        if figure["plot_id"] == stack["plot_id"]:
            yield {"record": "missing_source_data"}
        else:
            yield from old_rows_fn(session, owner, figure, curves, **options)
    monkeypatch.setattr(archive_source_data, "_figure_rows", partial)
    failed = release("paper", 0, "No incomplete evidence", gen=gen, historic=True, code=1)
    assert failed["reason_code"] == "assembly_archive_source_data_unavailable"
    assert failed["issues"][0]["panel_id"] == "selected-spectra"
    assert not (tmp_path / "No incomplete evidence").exists() and not list(tmp_path.glob(".sciplot-publication-*"))
    assert (file_sha256(archive), archive.stat().st_ino) == fence
