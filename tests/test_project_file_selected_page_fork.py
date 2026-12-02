"""Move one editable plate and independently verify its selected source closure."""
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw
import pymupdf
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.panel_assembly.archive_assets import asset_member_name
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from test_dma_archive_review import _source as dma_source
from test_ftir_stack_archive_review import _source as ftir_source


def _xlsx(path, first, sentinel):
    book = Workbook()
    sheet = book.active
    sheet.title = "DSC runs"
    for row in (("Temperature", "Heat Flow"), ("C", "W/g"), ("E1", "E1")):
        sheet.append(row)
    for point in range(15):
        sheet.append((40 + 2 * point, None if point == 6 else round(first + .01 * point, 6)))
    omitted = book.create_sheet("Another sheet")
    omitted.sheet_state = "hidden"
    omitted["A1"] = sentinel
    book.save(path)
    return path


def _png(path, shading):
    image = Image.new("RGB", (48, 32), shading)
    draw = ImageDraw.Draw(image)
    draw.rectangle((5, 5, 37, 26), fill=(20, 65, 128))
    draw.rectangle((1, 0, 4, 30), fill=(250, 153, 79))
    image.save(path)
    return path


def _diagram(path):
    with pymupdf.open() as document:
        page = document.new_page(width=180, height=130)
        page.draw_rect(pymupdf.Rect(20, 20, 95, 80), color=(0.1, 0.4, 0.65), width=2)
        page.insert_text((24, 62), "Selected reference")
        document.save(path)
    return path


def _build_selected_page(tmp, cli, page_count):
    """Real original authoring using the existing public science/saved page owners."""
    large = page_count > 2
    archive = tmp / "Original article.sciplot"
    old_dsc = _xlsx(tmp / "Before.xlsx", .31, "selected raw old: exact hidden cell")
    new_dsc = _xlsx(tmp / "After.xlsx", .76, "selected raw corrected: exact hidden cell")
    excluded = _xlsx(tmp / "Unrelated.xlsx", 120.4, "unrelated workbook hidden sentinel")
    spectra = ftir_source(tmp / "Selected FTIR.csv", 2, 31)
    selected_image = _png(tmp / "Cropped full image.png", (13, 31, 51))
    other_image = _png(tmp / "Other image.png", (210, 45, 76))
    selected_pdf = _diagram(tmp / "Selected vector asset.pdf") if large else None
    files = [old_dsc, new_dsc, excluded, spectra, selected_image, other_image]
    if selected_pdf is not None:
        extra_excluded = _xlsx(tmp / "Other investigation.xlsx", 501., "second unrelated hidden workbook")
        dma = dma_source(tmp / "Selected DMA.csv", 2, 13)
        extra_other_image = _png(tmp / "Other large image.png", (211, 49, 167))
        files.extend((selected_pdf, extra_excluded, dma, extra_other_image))
    indexed_raw = {item.name: (file_sha256(item), item.read_bytes()) for item in files}
    generations = []

    def wire(name, value):
        dest = tmp / f"{name}.json"
        dest.write_text(json.dumps(value), encoding="utf-8")
        return dest

    def author(name, file, rule, *args, project_pin=False):
        task = tmp / f"task-{name}"
        dest = ["--project-file", archive] if not generations else [
            "--append-to", archive, "--expected-generation", generations[-1]["generation"]]
        if project_pin:
            dest.extend(("--expected-project-id", generations[0]["project_id"]))
        response = cli("task", "create", file, "--rule", rule, "--task-dir", task, "--full", *dest, *args)
        if response["status"] == "needs_input":
            question = response["question"]
            assert question["field"] == "semantic_plan", response
            response = cli("task", "resume", task, "--response", wire(name + "-approve", {
                "expected_question_id": question["question_id"], "confirm_plan": True}), "--full")
        receipt = response["result"]
        generations.append(receipt)
        return receipt["plot_id"]

    dsc_opts = ("--x", "temperature", "--y", "heat_flow", "--source-block", "source:0/table:0/block:0")
    dsc_plot = author("ordinary DSC", old_dsc, "ordinary_xy", *dsc_opts)
    ftir_plot = author("stacked FTIR", spectra, "ftir_spectrum", "--curve-display", "stacked_offset", project_pin=True)
    other_plot = author("unselected", excluded, "dsc_curve", *dsc_opts)
    if large:
        dma_plot = author("native DMA", dma, "dma_temperature_sweep", "--x", "temperature", "--y", "storage_modulus",
                          project_pin=True)
        other_plot2 = author("second unselected", extra_excluded, "dsc_curve", *dsc_opts)
    project_id = generations[0]["project_id"]

    def figure(name, plot, row, col, **extra):
        return {"op": "add_figure", "id": name, "plot_id": plot, "row": row, "column": col, **extra}

    def media(name, file, row, col):
        return {"op": "add_asset", "id": name, "row": row, "column": col, "source": {
            "kind": "archive_asset_import", "binding": {"path": str(file), "expected_sha256": indexed_raw[file.name][0]}}}

    def page(page_id, ops, previous=None):
        stamp = [] if previous is None else ["--expected-revision", previous]
        return cli("compose", "archive-apply", archive, "--page", page_id, *stamp,
                   "--operations", "@" + str(wire(page_id + "-layout", ops)))

    if large:
        grid = {"rows": 3, "columns": 3, "width_mm": 435, "height_mm": 293,
                "row_weights": [1., 1.08, .92], "column_weights": [1.05, 1.1, .85]}
        panels = [figure("first-old-dsc", dsc_plot, 0, 0), figure("new-dsc", dsc_plot, 0, 1),
                  figure("same-old-dsc", dsc_plot, 0, 2), figure("selected-ftir", ftir_plot, 1, 0, column_span=2),
                  figure("selected-dma", dma_plot, 1, 2), media("kept-crop", selected_image, 2, 0),
                  media("kept-vector", selected_pdf, 2, 2)]
    else:
        grid = {"rows": 2, "columns": 2, "width_mm": 289, "height_mm": 192,
                "row_weights": [1., 1.2], "column_weights": [1., 1.3]}
        panels = [figure("first-old-dsc", dsc_plot, 0, 0), figure("new-dsc", dsc_plot, 1, 0),
                  figure("selected-ftir", ftir_plot, 0, 1), media("kept-crop", selected_image, 1, 1)]
    page("plate", [{"op": "create_page", "name": "Selected exact plate", **grid}, *panels,
                   {"op": "set_crop", "id": "kept-crop", "crop": [.125, .25, .875, 1.]},
                   {"op": "set_label", "id": "kept-crop", "label": ""}])
    for turn in range(page_count - 1):
        unused_fig = other_plot2 if large and turn % 2 else other_plot
        unused_image = extra_other_image if large and turn % 2 else other_image
        page(f"other-{turn}", [{"op": "create_page", "name": f"Unselected plate {turn}", "rows": 1, "columns": 2,
                                "width_mm": 235, "height_mm": 92},
                               figure("other-curve", unused_fig, 0, 0), media("other-media", unused_image, 0, 1)])
    head = cli("plot", "open", archive, "--figure", dsc_plot, "--direct")
    target, = (k for k, item in head["edit_targets"].items() if item["kind"] == "layer")
    replace = ("plot", "replace-series-source", archive, new_dsc, "--plot-id", dsc_plot, "--revision", 0,
               "--expected-generation", head["generation"], "--x-column", 0, "--y-column", 1,
               "--sheet", "DSC runs", "--layer-id", target, "--direct")
    approval = cli(*replace)["apply_request"]
    revised = cli(*replace, "--apply", "--plan-id", approval["plan_id"], "--source-sha256", approval["source_sha256"])
    assert revised["revision"] == 1
    ftir_head = cli("plot", "open", archive, "--figure", ftir_plot, "--direct")
    change_ftir = {"mode": "apply", "plot_id": ftir_plot, "base_revision": 0, "expected_project_id": project_id,
                   "expected_revision": ftir_head["revision_token"],
                   "idempotency_key": "old-title-regenerates-after-fork", "property": "axis.label",
                   "target_id": "axis:x", "value": "Later disputed spectra"}
    assert cli("plot", "intent", archive, "--request", wire("later-ftir", change_ftir), "--direct")["revision"] == 1
    assert page("plate", [{"op": "rebind_figure", "id": "new-dsc", "expected_plot_revision": 1}], previous=0)["revision"] == 1
    for item in files:
        item.unlink()
    archive = archive.rename(tmp / "Moved original article.sciplot")
    exact = cli("compose", "archive-inspect", archive, "--page", "plate")
    assert exact["source_validation"] == "stale" and exact["revision"] == 1
    return archive, exact, indexed_raw


def _signature(path):
    return file_sha256(path), path.stat().st_ino


def _changed_member(source: Path, destination: Path, name: str):
    """One deliberately damaged member on a generated disposable copy only."""
    from hashlib import sha256

    with ZipFile(source) as incoming, ZipFile(destination, "w") as outgoing:
        header = json.loads(incoming.read("bundle.json"))
        changed = incoming.read("store/" + name) + b" "
        header["members"][name].update(sha256=sha256(changed).hexdigest(), size=len(changed))
        for entry in incoming.infolist():
            data = json.dumps(header).encode() if entry.filename == "bundle.json" else (
                changed if entry.filename == "store/" + name else incoming.read(entry))
            outgoing.writestr(entry, data)


def _delivery(receipt):
    from hashlib import sha256
    from test_archive_historical_page_publication import _triplet

    rows, native = _triplet(receipt)
    dropped = {"project_id", "plot_id", "plot_revision", "page_id", "page_revision", "pdf_sha256"}
    with Image.open(receipt["tiff"]) as tif:
        pixels = sha256(tif.tobytes()).hexdigest()
    return [{k: v for k, v in row.items() if k not in dropped} for row in rows], native, pixels


@pytest.mark.comprehensive
@pytest.mark.parametrize("page_count", [2, 12])
def test_approved_selected_plate_forks_offline_with_exact_native_science(tmp_path, capfd, monkeypatch, page_count):
    def cli(*args, code=0):
        result = main([*map(str, args), "--json"])
        out = capfd.readouterr()
        assert result == code, out.out + out.err
        return json.loads(out.out)

    def wire(name, value):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    source, selected, authored = _build_selected_page(tmp_path, cli, page_count)
    source_fence = _signature(source)
    project, generation = selected["project_id"], selected["generation"]
    expected_page_revision = selected["revision"]
    asserted_assets = {"Cropped full image.png", "Selected vector asset.pdf"} & authored.keys()
    asserted_raw = {"Before.xlsx", "After.xlsx", "Selected FTIR.csv", "Selected DMA.csv"} & authored.keys()
    expected_media = {authored[k][0]: authored[k][1] for k in asserted_assets}
    expected_sources = {authored[k][0]: authored[k][1] for k in asserted_raw}
    dest = tmp_path / "Independent editable plate.sciplot"

    def publish(archive, output, rev, *, history=False, head=selected, code=0):
        choice = ["--source-policy", "exact_saved_bindings"] if history else []
        return cli("compose", "archive-export-source-data", archive, "--page", "plate",
                   "--project-id", head["project_id"], "--expected-generation", head["generation"],
                   "--expected-revision", rev, "--formats", "pdf,tiff_300,source_data", "--out", tmp_path / output,
                   *choice, code=code)

    assert len(cli("compose", "archive-list", source)["pages"]) == page_count
    assert publish(source, "Should not silently refresh", expected_page_revision, code=1)["reason_code"] == "assembly_archive_source_stale"
    original_render = _delivery(publish(source, "Native original plate", expected_page_revision, history=True))
    assert isinstance(original_render[2], str) and before_after_values(original_render[0]) == (.31, .76)

    selection = {"page": {"page_id": "plate", "expected_revision": expected_page_revision,
                          "source_policy": "exact_saved_bindings"}}
    payload = {"target": str(source), "output_file": str(dest), "expected_project_id": project,
               "expected_generation": generation, "selection": selection}

    def copy_archive(request, *, code=0):
        consent = [] if "approve_plan" not in request else ["--approve-plan", request["approve_plan"]]
        return cli("project", "save-as-file", request["target"], "--out", request["output_file"],
                   "--project-id", request["expected_project_id"], "--expected-generation", request["expected_generation"],
                   "--selection", wire("selected-closure", request["selection"]), *consent, code=code)

    def do_not_paint(*_args, **_kwargs):
        pytest.fail("A portable copy plan/refusal must not invoke a native renderer.")

    with monkeypatch.context() as checks:
        checks.setattr(PersistentWorker, "run", do_not_paint)
        current = {**selection["page"], "source_policy": "current"}
        assert copy_archive({**payload, "selection": {"page": current}}, code=1)["reason_code"]
        old_page = {**selection["page"], "expected_revision": 0}
        assert copy_archive({**payload, "selection": {"page": old_page}}, code=1)["reason_code"]
        plan = copy_archive(payload)
        assert plan["status"] == "needs_approval" and not dest.exists() and _signature(source) == source_fence
        assert {r["sha256"] for r in plan["complete_originals"]} == set(expected_sources)
        assert {r["sha256"] for r in plan["complete_assets"]} == set(expected_media)
        assert all(row["retained_as_whole_file"] for row in [*plan["complete_originals"], *plan["complete_assets"]])
        assert len(plan["figures"]) == (3 if page_count == 2 else 4)
        assert plan["page"]["page_id"] == "plate" and plan["page"]["revision"] == expected_page_revision
        crop = next(row for row in plan["complete_assets"] if row["media_type"] == "image/png")
        assert crop["selected_uses"] == [{"panel_id": "kept-crop", "crop": [.125, .25, .875, 1.]}]
        approved = plan["apply_request"]
        assert approved["selection"] == selection and approved["approve_plan"] == plan["plan_id"]
        assert copy_archive({**approved, "approve_plan": "e"*64}, code=1)["reason_code"]
        wrong_output = tmp_path / "Wrong reviewed destination.sciplot"
        assert copy_archive({**approved, "output_file": str(wrong_output)}, code=1)["reason_code"]
        assert not dest.exists() and not wrong_output.exists() and _signature(source) == source_fence

    if page_count == 2:
        import anyio
        from test_mcp_stdio import Client, _call, _parameters

        async def daily_approval():
            async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=75) as client:
                return await _call(client, "sciplot_project_file_save_as", approved)

        saved = anyio.run(daily_approval)
    else:
        saved = copy_archive(approved)
    assert saved["status"] == "saved" and saved["project_id"] != project and dest.is_file()
    assert saved["page"] == {"page_id": "plate", "name": "Selected exact plate", "revision": 0,
                             "original_revision": expected_page_revision}
    assert {row["sha256"] for row in saved["copied_assets"]} == set(expected_media)
    assert len({row["plot_id"] for row in saved["figures"]}) == len(plan["figures"])
    assert not saved["history_copied"] and _signature(source) == source_fence
    opened_dest = _signature(dest)
    assert copy_archive(approved, code=1)["reason_code"] == "project_file_destination_exists"
    assert _signature(dest) == opened_dest

    parked = source.rename(tmp_path / "Original temporarily parked.sciplot")
    copied = dest.rename(tmp_path / "Moved independently editable plate.sciplot")
    assert not source.exists() and not dest.exists()
    current = cli("compose", "archive-inspect", copied, "--page", "plate")
    assert current["source_validation"] == "current" and current["revision"] == 0
    assert current["layout"] == selected["layout"] and current["resolved_layout"] == selected["resolved_layout"]
    assert [row["page_id"] for row in cli("compose", "archive-list", copied)["pages"]] == ["plate"]
    original_documents = {row["id"]: row for row in selected["panels"]}
    cloned_bindings = {}
    for row in current["panels"]:
        earlier = original_documents[row["id"]]
        assert {k: v for k, v in row.items() if k != "source"} == {k: v for k, v in earlier.items() if k != "source"}
        old_binding, binding = earlier["source"]["binding"], row["source"]["binding"]
        if row["source"]["kind"] == "archive_asset":
            assert binding == old_binding
        else:
            cloned_bindings[row["id"]] = binding
            assert binding["project_id"] == saved["project_id"] and binding["plot_id"] != old_binding["plot_id"]
            assert binding["scientific_hash"] == old_binding["scientific_hash"]
            assert binding["presentation_hash"] == old_binding["presentation_hash"]
            assert binding["revision"] == 0
    assert cloned_bindings["first-old-dsc"]["plot_id"] != cloned_bindings["new-dsc"]["plot_id"]
    if page_count == 12:
        assert cloned_bindings["first-old-dsc"] == cloned_bindings["same-old-dsc"]

    # No origin archive or host raw files are present while reopening this copy.
    before_edit = _delivery(publish(copied, "Native independently editable plate", 0, head=current))
    assert before_edit == original_render
    with ZipFile(copied) as portable:
        bundled = json.loads(portable.read("bundle.json"))["members"]
        assert not {digest for name, (digest, _) in authored.items() if name not in asserted_assets | asserted_raw} & {
            row["sha256"] for row in bundled.values()}
    with project_file_read_session(copied) as copy:
        store = copy.store
        snapshot = store.observe_members(projection=False).selected
        table = {(source_id, version) for source_id, versions in snapshot["sources"].items() for version in versions}
        assert len(table) == len(expected_sources)
        assert {version for _, version in table} == set(expected_sources)
        for source_id, version in table:
            member = store.resolve_source(source_id, version).read_bytes()
            assert member == expected_sources[version]
            if version in {authored["Before.xlsx"][0], authored["After.xlsx"][0]}:
                wb = load_workbook(BytesIO(member), read_only=True)
                try:
                    hidden = wb["Another sheet"]
                    assert hidden.sheet_state == "hidden" and hidden["A1"].value.startswith("selected raw ")
                finally:
                    wb.close()
        assert {key for key in snapshot["files"] if "/assets/" in key} == {asset_member_name(sha) for sha in expected_media}
        for sha, data in expected_media.items():
            assert store.read_bytes(asset_member_name(sha)) == data
        revisions = [Path(key).name for key in snapshot["files"] if "/revisions/" in key]
        assert len(revisions) == len(saved["figures"]) and set(revisions) == {"00000000.json"}
        assert len(snapshot["commands"]) == 1 and not any("/transactions/" in key for key in snapshot["files"])

    chosen, independent = [cloned_bindings[k]["plot_id"] for k in ("new-dsc", "first-old-dsc")]
    untouched = cli("plot", "open", copied, "--figure", independent, "--direct")["revision_token"]
    axis_edit = {"mode": "apply", "plot_id": chosen, "base_revision": 0, "idempotency_key": "true-copied-edit",
                 "property": "axis.label", "target_id": "axis:x", "value": "Private clone temperature"}
    edit = cli("plot", "intent", copied, "--request", wire("independent axis title", axis_edit), "--direct")
    assert edit["revision"] == 1 and edit["scientific_hash"] == cloned_bindings["new-dsc"]["scientific_hash"]
    assert cli("plot", "open", copied, "--figure", independent, "--direct")["revision_token"] == untouched
    after = cli("compose", "archive-inspect", copied, "--page", "plate")
    assert after["revision"] == 0 and after["source_validation"] == "stale"
    assert _delivery(publish(copied, "Cloned saved baseline", 0, history=True, head=after)) == original_render

    if page_count == 2:
        operation = [{"op": "rebind_figure", "id": "new-dsc", "expected_plot_revision": 1}]
        cli("compose", "archive-apply", copied, "--page", "plate", "--expected-revision", 0,
            "--operations", "@" + str(wire("bind one cloned result", operation)))
        changed = cli("compose", "archive-inspect", copied, "--page", "plate")
        assert changed["revision"] == 1 and changed["source_validation"] == "current"
        refreshed = _delivery(publish(copied, "Only one independently edited panel", 1, head=changed))
        assert "Private clone temperature" in refreshed[1][1] and "Private clone temperature" not in original_render[1][1]
        assert refreshed[2] != original_render[2] and before_after_values(refreshed[0]) == (.31, .76)

        media_sha = authored["Cropped full image.png"][0]
        bad_asset = tmp_path / "Generated damaged asset.sciplot"
        bad_revision = tmp_path / "Generated damaged history.sciplot"
        with project_file_read_session(parked, logical=True) as old:
            files = old.store.observe_members(projection=False).selected["files"]
            media_blob = files[asset_member_name(media_sha)]["sha256"]
            plot_id = original_documents["first-old-dsc"]["source"]["binding"]["plot_id"]
        from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

        with project_file_figure(parked, plot_id, logical=True) as (old, owner, _):
            logical = owner.attachment.logical(owner.attachment.root / "revisions" / "00000000.json")
            history_blob = old.store.observe_members(projection=False).selected["files"][logical]["sha256"]
        for broken, sha in ((bad_asset, media_blob), (bad_revision, history_blob)):
            _changed_member(parked, broken, f"objects/{sha[:2]}/{sha}")
            refused = tmp_path / "Cannot disclose corrupted source.sciplot"
            broken_fence = _signature(broken)
            assert copy_archive({**payload, "target": str(broken), "output_file": str(refused)}, code=1)["reason_code"]
            assert _signature(broken) == broken_fence and not refused.exists()

    assert _signature(parked) == source_fence


def before_after_values(rows):
    return tuple(float(next(r["raw_value"] for r in rows if r["panel_id"] == panel and r["quantity"] == "y"))
                 for panel in ("first-old-dsc", "new-dsc"))
