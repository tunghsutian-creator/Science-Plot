"""Explicit long-form heatmaps use the shared public single-file authority."""

import csv
import json
from pathlib import Path

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.task_contract import TaskControlError, task_request_schema, validate_task_request
from test_task_ordinary_categorical_native import _cli


_X = 1.00000000005
_ROWS = [
    f"7.000000000000001,unused,2,{_X},unused",
    f"0,unused,0,{_X},unused",
    ",unused,0,0,unused",
    "-0,unused,2,0,unused",
    "12,unused,0,2,unused",
]


def _fixture(root: Path, rows: list[str] = _ROWS) -> tuple[Path, dict]:
    source = root / "original field.csv"
    source.write_text("\n".join(["Signal,Unrelated,Height,Position,Ignore", "Pa,s,mm,mm,-", *rows]) + "\n")
    return source, {"version": 1, "action": "create", "source": str(source),
        "heatmap": {"table_selection": {"sheet": None, "header_rows": [0], "unit_row": 1,
                                        "data_start_row": 2, "data_end_row": len(rows) + 2},
                    "column_indices": {"x": 3, "y": 2, "z": 0},
                    "grid": {"x_values": [0, _X, 2], "y_values": [0, 2]}},
        "project_file": str(root / "Scalar field.sciplot")}


def _write_request(root: Path, request: dict) -> Path:
    path = root / "request.json"
    path.write_text(json.dumps(request))
    return path


@pytest.mark.focused
def test_heatmap_request_and_planner_keep_bound_originals_and_explicit_color_contract(tmp_path):
    from jsonschema import Draft202012Validator
    from sciplot_core.task_bound_heatmap import build_archive_request

    source, request = _fixture(tmp_path)
    validator = Draft202012Validator(task_request_schema())
    assert validator.is_valid(request)
    assert validate_task_request(request) == request
    for invalid in ({**request, "out": str(tmp_path / "delivery")},
                    {key: value for key, value in request.items() if key != "project_file"},
                    {**request, "append_to": request["project_file"], "expected_generation": "old"}):
        assert not validator.is_valid(invalid)
        with pytest.raises(TaskControlError, match="(unexpected|valid)"):
            validate_task_request(invalid)

    state = {"request": request, "source_hashes": {str(source): file_sha256(source)}, "task_dir": str(tmp_path / "task")}
    planned = build_archive_request(state)
    figure = planned["template_definition"]["figure_spec"]
    [layer] = figure["views"][0]["layers"]
    assert layer["mappings"] == {"x": "column:3", "y": "column:2", "z": "column:0"}
    assert layer["marks"][0]["color_range"] == [0, 12]
    assert layer["marks"][0]["grid"]["x_values"][1].hex() == _X.hex()
    assert [axis["unit"] for axis in figure["scales"]] == ["mm", "mm"]

    source, constant = _fixture(tmp_path, [f"7,unused,2,{_X},unused", f"7,unused,0,{_X},unused",
                                          ",unused,0,0,unused", "7,unused,2,0,unused", "7,unused,0,2,unused"])
    state.update(request=constant, source_hashes={str(source): file_sha256(source)})
    with pytest.raises(TaskControlError, match="constant Z"):
        build_archive_request(state)
    constant["heatmap"]["color_range"] = [6, 8]
    assert build_archive_request(state)["template_definition"]["figure_spec"]["views"][0]["layers"][0]["marks"][0]["color_range"] == [6, 8]


@pytest.mark.comprehensive
def test_bound_heatmap_cli_daily_mcp_reopen_and_exact_selected_pdf_csv(tmp_path):
    import anyio
    import pymupdf
    from mcp import Client
    from test_mcp_stdio import _parameters

    root = tmp_path.resolve()
    source, request = _fixture(root)
    target = Path(request["project_file"])
    raw = source.read_bytes()
    sha = file_sha256(source)
    created = _cli("task", "start", "--request", _write_request(root, request), "--task-dir", root / "cli")
    assert created["status"] == "complete" and not created["ready_to_use"]
    first = created["result"]
    archive_before_append = file_sha256(target)

    append = {**request, "heatmap": {**request["heatmap"], "color_range": [-1, 14]},
              "append_to": request["project_file"], "expected_generation": first["generation"]}
    append.pop("project_file")

    async def run():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=120) as client:
            stale = await client.call_tool("sciplot_task_start", {"task_dir": str(root / "stale"),
                "request": {**append, "expected_generation": "stale"}})
            assert stale.is_error and stale.structured_content["blocker"]["reason_code"] == "project_file_generation_conflict"
            assert file_sha256(target) == archive_before_append
            reply = await client.call_tool("sciplot_task_start", {"task_dir": str(root / "mcp"), "request": append})
            assert not reply.is_error, reply.content
            saved = reply.structured_content
            assert saved["status"] == "complete" and not saved["ready_to_use"]
            retry = await client.call_tool("sciplot_task_resume", {"task": str(root / "mcp"), "response": {"retry": True}})
            assert not retry.is_error and retry.structured_content["result"] == saved["result"]
            return saved["result"]

    second = anyio.run(run)
    assert second["plot_id"] != first["plot_id"]
    assert second["scientific_hash"] == first["scientific_hash"]
    assert second["presentation_hash"] != first["presentation_hash"]
    assert source.read_bytes() == raw
    source.unlink()
    moved = target.rename(root / "Relocated field.sciplot")
    before = file_sha256(moved)
    plot = second["plot_id"]

    opened = _cli("plot", "open", moved, "--figure", plot, "--direct")
    assert opened["revision_token"] == second["revision_token"]
    assert set(opened["edit_targets"]) == {"axis:x", "axis:y", "mark:scalar"}
    revision = root / "revision.json"
    revision.write_text(json.dumps(opened["revision_token"]))
    export = ["plot", "export", moved, "--plot-id", plot, "--revision", 0, "--revision-token", revision, "--direct"]
    pdf = _cli(*export, "--output-dir", root / "pdf")
    [pdf_item] = pdf["exports"]
    assert pdf_item["format"] == "pdf"
    with pymupdf.open(pdf_item["path"]) as document:
        assert document.page_count == 1
        text = document[0].get_text()
        for label in ("Position", "Height", "Signal"):
            assert label in text
    published = _cli(*export, "--plotted-csv", "--output-dir", root / "data")
    assert published["scientific_hash"] == pdf["scientific_hash"] == second["scientific_hash"]
    [record] = published["exports"]
    assert record["provenance"]["sources"][0]["sha256"] == sha
    assert record["provenance"]["sources"][0]["column_indices"] == {"column:0": 0, "column:2": 2, "column:3": 3}
    assert {column["label"]: column["unit"] for column in record["columns"]} == {
        "Position": "mm", "Height": "mm", "Signal": "Pa",
    }
    with Path(record["path"]).open(newline="") as handle:
        table = list(csv.DictReader(handle))
    assert [(float(row["Position"]), float(row["Height"]), row["Signal"]) for row in table] == [
        (_X, 2, "7.000000000000001"), (_X, 0, "0.0"), (0, 0, ""), (0, 2, "-0.0"), (2, 0, "12.0"),
    ]
    rejected = _cli(*export, "--editable-vsz", "--output-dir", root / "standalone", success=False)
    assert rejected["reason_code"] == "figure_handoff_vsz_unverified"
    assert not (root / "standalone").exists() and file_sha256(moved) == before

    intent = {"mode": "plan", "plot_id": plot, "base_revision": 0, "target_id": "axis:x",
              "idempotency_key": "position-label", "property": "axis.label", "value": "Spatial position (mm)"}
    args = ("plot", "intent", moved, "--direct", "--request")
    plan = _cli(*args, _write_request(root, intent))
    assert not plan["saved"] and file_sha256(moved) == before
    changed = _cli(*args, _write_request(root, plan["apply_request"]))
    assert changed["saved"] and changed["revision"] == 1 and changed["scientific_hash"] == second["scientific_hash"]
    stale_pdf = _cli(*export, "--output-dir", root / "stale-pdf", success=False)
    assert stale_pdf["reason_code"] == "figure_handoff_revision_conflict"
    assert not (root / "stale-pdf").exists()


@pytest.mark.comprehensive
def test_editor_reopens_scalar_centers_exactly_without_changing_archive(tmp_path):
    from PyQt6 import QtWidgets
    from sciplot_core.plot_backends.scalar_grid import grid_dataset_name
    from sciplot_core.plot_editor import PlotEditor

    source, request = _fixture(tmp_path)
    target = Path(request["project_file"])
    _cli("task", "start", "--request", _write_request(tmp_path, request), "--task-dir", tmp_path / "qt-task")
    source.unlink()
    sha = file_sha256(target)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(target, socket_path=None, timeout=90)
    try:
        assert window.viewer is not None, window.status.text()
        grid = window.viewer.document.data[grid_dataset_name("mark:scalar")]
        assert [float(value).hex() for value in grid.getPixelCentres()[0]] == [float(v).hex() for v in (0, _X, 2)]
        assert file_sha256(target) == sha
    finally:
        window.close()
        app.processEvents()
