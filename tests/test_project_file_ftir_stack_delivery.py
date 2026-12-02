"""One authentic FTIR stack's measured, mapped and displayed coordinates agree offline."""
from contextlib import closing
import csv
import json
import math
from pathlib import Path
import shutil

from PIL import Image
import pymupdf
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.plot_backends.managed_audit import native_state
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_grammar import ir as grammar_ir
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_curve_trace import read_curve_trace
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.veusz_worker.document_edit import loaded_native_document


def _source(table, curves, length):
    with table.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Wavenumber", "Transmittance"] * curves)
        writer.writerow(["cm^-1", "%"] * curves)
        writer.writerow([f"E{i}" for i in range(curves) for _ in (0, 1)])
        for j in range(length):
            writer.writerow([value for i in range(curves) for value in (
                (None, None) if i == 0 and j == length // 2 else (
                    400 + j * 3000 / (length - 1) + i / 4,
                    62 + 2 * i + 15 * abs((j / length - .48) * 2) - 6 * ((j % (7 + i)) / (7 + i))))])


def _rows(path):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _comparable(row, *, figure=True):
    fields = {"page_id", "page_revision", "panel_id", "panel_label", "pdf_sha256"}
    if not figure:
        fields.update({"source_id", "presentation_hash"})
    return {key: value for key, value in row.items() if key not in fields}


@pytest.mark.comprehensive
@pytest.mark.parametrize("count,length", [(2, 31), (8, 601)])
def test_exact_moved_ftir_stack_trace_and_native_publication_share_every_observation(tmp_path, capfd, monkeypatch, count, length):
    def cli(*args, code=0):
        status = main([*map(str, args), "--json"])
        payload = json.loads(capfd.readouterr().out)
        assert status == code, payload
        return payload

    def json_file(name, value):
        filename = tmp_path / (name + ".json")
        filename.write_text(json.dumps(value), encoding="utf-8")
        return filename

    def expect_no_geometry(*args, **kwargs):
        pytest.fail("Reading a saved stack must use retained coordinates, not recompute display geometry.")

    raw = tmp_path / "Measured FTIR.csv"
    _source(raw, count, length)
    raw_sha = file_sha256(raw)
    original, intake = tmp_path / "Original.scala.sciplot", tmp_path / "Intake"
    review = cli("task", "create", raw, "--rule", "ftir_spectrum", "--curve-display", "stacked_offset",
                 "--project-file", original, "--task-dir", intake, "--full")
    assert review["status"] == "needs_input" and not original.exists()
    assert review["question"]["field"] == "semantic_plan"
    saved = cli("task", "resume", intake, "--response", json_file("approval", {
        "expected_question_id": review["question"]["question_id"], "confirm_plan": True,
    }), "--full")["result"]

    moved = original.rename(tmp_path / "Offline measured stack.sciplot")
    raw.unlink()
    before = file_sha256(moved), moved.stat().st_ino
    summary = cli("plot", "open", moved, "--figure", saved["plot_id"], "--direct")
    targets = summary["curve_trace_targets"]
    assert [item["sample"] for item in targets.values()] == [f"E{i}" for i in range(count)]
    assert all(item["display_stack"] == "spectral_stack_v1" for item in targets.values())
    initial, = [layer for layer, item in targets.items() if item["sample"] == "E0"]
    token = json_file("initial", summary["revision_token"])
    plot, project = summary["plot_id"], summary["project_id"]

    def trace(layer, pin=token, code=0):
        around = length // 2
        return cli("plot", "open", moved, "--figure", plot, "--scope", "curve_trace", "--target-id", layer,
                   "--point-start", around - 1, "--point-end", around + 2,
                   "--project-id", project, "--revision-token", pin, "--direct", code=code)

    events = []
    live = PersistentWorker.run

    def native(worker, command, **kwargs):
        events.append(command[3])
        return live(worker, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", native)
    with monkeypatch.context() as proof:
        proof.setattr(grammar_ir, "resolve_display_curves", expect_no_geometry)
        observed = trace(initial)
        assert trace(initial, json_file("forged", {**summary["revision_token"], "presentation_hash": "0" * 64}),
                     code=1)["reason_code"] == "project_file_revision_conflict"
        assert observed["point_count"] == length
        assert observed["first"]["mapped"] == {"x": 400., "y": 76.4}
        assert observed["first"]["displayed"]["x"] == 400.
        assert observed["first"]["displayed"]["y"] != 76.4
        assert observed["display_stack"] == {
            "mark_id": initial + ":line", "policy": "spectral_stack_v1", "units": {"x": "cm^-1", "y": "%"},
        }
        assert observed["points"][1]["displayed"] == {"x": None, "y": None}
        assert observed["points"][1]["original"]["y"] == {"row_index": length // 2 + 3, "value": None}
        assert {observed["coordinates"][dimension]["original"]["sha256"] for dimension in ("x", "y")} == {raw_sha}
        assert not events

    formats = ["pdf", "tiff_300", "editable_vsz", "plotted_csv", "source_data"]
    folder = tmp_path / "Selected paper"
    plan = {"version": 1, "title": "One exact spectral stack", "project_file": str(moved),
            "expected_project_id": project, "out": str(folder), "items": [{"plot_id": plot, "label": "FTIR",
                "expected_revision": summary["revision_token"], "formats": formats}]}
    ready = cli("task", "paper", "start", "--request", json_file("paper", plan), "--paper-dir", tmp_path / "Paper")
    assert ready["ready_to_use"], ready
    assert [event for event in events if event in {"compile-plot-ir", "inspect-plot-ir", "export-document"}] == [
        "compile-plot-ir", "export-document"]
    item, = ready["result"]["items"]
    files = {entry["format"]: Path(entry["path"]) for entry in item["exports"]}
    assert item["managed_project_included"] is False and set(files) == set(formats)
    assert len(list(folder.iterdir())) == count + 4 and (file_sha256(moved), moved.stat().st_ino) == before
    assert all(file_sha256(Path(entry["path"])) == entry["sha256"] for entry in item["exports"])
    source_rows = _rows(files["source_data"])
    assert item["data_rows"] == len(source_rows) == 2 * count * length
    assert {row["pdf_sha256"] for row in source_rows} == {file_sha256(files["pdf"])}
    assert {row["source_sha256"] for row in source_rows} == {raw_sha}
    assert {row["display_policy"] for row in source_rows} == {"spectral_stack_v1"}
    assert {row["plot_id"] for row in source_rows} == {plot}
    assert {row["presentation_hash"] for row in source_rows} == {summary["presentation_hash"]}
    assert all(row["source_id"] for row in source_rows) and str(raw) not in files["source_data"].read_text()
    assert len([row for row in source_rows if row["plotted_value"] == ""]) == 2
    assert [row["plotted_value"] for row in source_rows if row["layer_id"] == initial and row["point_index"] == "0"] == [
        str(observed["first"]["displayed"][axis]) for axis in ("x", "y")]

    with pymupdf.open(files["pdf"]) as pdf, Image.open(files["tiff_300"]) as tiff:
        page, = pdf
        assert page.get_drawings() and not page.get_images()
        assert "Wavenumber" in page.get_text() and tiff.info["dpi"] == (300., 300.)
        assert [pixels * 72 / 300 for pixels in tiff.size] == pytest.approx((page.rect.width, page.rect.height), abs=1)
    sent = folder.rename(tmp_path / "Sent safely")
    with loaded_native_document(sent / files["editable_vsz"].name) as native_vsz:
        geometry = []
        for widget in native_state(native_vsz)["widgets"].values():
            if widget["type"] != "xy":
                continue
            x, y = (widget["settings"].get(key) for key in ("xData", "yData"))
            if not isinstance(y, str) or "display_" not in y:
                continue
            assert native_vsz.data[x].linked is None and native_vsz.data[y].linked is None
            geometry.append([[None if math.isnan(v) else float(v) for v in native_vsz.data[axis].data] for axis in (x, y)])
        assert len(geometry) == count
        for i, curves in enumerate(sorted(geometry, key=lambda curves: curves[0][0])):
            for axis, displayed in zip(("x", "y"), curves, strict=True):
                from_csv = [float(row["plotted_value"]) if row["plotted_value"] else None for row in source_rows
                            if row["sample"] == f"E{i}" and row["quantity"] == axis]
                assert displayed == from_csv

    if count == 2:
        # Same approved plot in a separately sized real saved page: plotted geometry
        # reflows, but exact original/mapped/display values and row provenance do not.
        page_archive = tmp_path / "Paper assembly.sciplot"
        shutil.copyfile(moved, page_archive)
        operations = [
            {"op": "create_page", "name": "Stack proof", "rows": 1, "columns": 1, "width_mm": 132, "height_mm": 120},
            {"op": "add_figure", "id": "stack", "plot_id": plot, "row": 0, "column": 0},
        ]
        cli("compose", "archive-apply", page_archive, "--page", "stack", "--operations", json.dumps(operations))
        assembled = cli("compose", "archive-export-source-data", page_archive, "--page", "stack", "--expected-revision", 0,
                        "--out", tmp_path / "Assembly output")
        assert [_comparable(row, figure=False) for row in _rows(assembled["source_data"])] == [
            _comparable(row, figure=False) for row in source_rows]

        with project_file_figure(moved, plot, logical=True) as (session, owner, document):
            ir_path = Path(owner.load_revision(owner.attachment.root, 0)["binding"]["ir_path"])
            ir_path.write_bytes(ir_path.read_bytes() + b" ")
            with pytest.raises(EngineError) as corrupt:
                read_curve_trace(session, owner, document, {"target": initial})
            assert corrupt.value.reason_code == "project_file_ftir_stack_trace_unavailable"
        assert (file_sha256(moved), moved.stat().st_ino) == before

        with closing(PlotService()) as service:
            changed = service.intent(moved, {"mode": "apply", "plot_id": plot, "base_revision": 0,
                "expected_project_id": project, "expected_revision": summary["revision_token"],
                "property": "axis.label", "target_id": "axis:x", "value": "Measured wavenumber",
                "idempotency_key": "once-presentation-only"})
        assert changed["saved"] and changed["revision"] == 1
        after = file_sha256(moved), moved.stat().st_ino
        old = trace(initial)
        assert old["revision"] == 0 and old["current_revision"]["revision"] == 1 and old["points"] == observed["points"]
        args = ["plot", "export", moved, "--plot-id", plot, "--revision", 0, "--project-id", project, "--revision-token", token,
                "--source-data", "--tiff", "--direct"]
        stale_folder = tmp_path / "Refuse stale current"
        assert cli(*args, "--output-dir", stale_folder, code=1)["reason_code"] == "figure_handoff_revision_conflict"
        assert not stale_folder.exists()
        historical = cli(*args, "--saved-revision", "--output-dir", tmp_path / "Historical selected")
        historic_source, = [entry for entry in historical["exports"] if entry["format"] == "source_data"]
        historic_pdf, = [entry for entry in historical["exports"] if entry["format"] == "pdf"]
        rows = _rows(historic_source["path"])
        assert {row["pdf_sha256"] for row in rows} == {file_sha256(Path(historic_pdf["path"]))}
        assert [_comparable(row) for row in rows] == [_comparable(row) for row in source_rows]
        assert (file_sha256(moved), moved.stat().st_ino) == after
