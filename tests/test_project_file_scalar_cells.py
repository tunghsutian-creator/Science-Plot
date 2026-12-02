"""Read physical scalar XYZ cells from the exact offline standalone archive."""

import copy
import json
from math import copysign
from zipfile import ZipFile

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.task_saved_work import MAX_RECORD_BYTES
from sciplot_core.task_saved_work_portable import project_file_continuation_evidence
from test_bound_heatmap_archive import _write_request
from test_task_ordinary_categorical_native import _cli


def _create(root, nx, ny):
    source = root / "original selected field.csv"
    data = [(x, y, str(10 * y + x - 6)) for y in range(ny) for x in range(nx)
            if (x, y) != (nx - 1, ny - 1)]
    sentinels = {(0, 0): "0.0", (1, 0): "-0.0", (1, 1): ""}
    records = [(x, y, sentinels.get((x, y), z)) for x, y, z in reversed(data)]
    source.write_text("Point X,ignore,Point Y,Pressure\nmm,-,mm,Pa\n"
                      + "".join(f"{x},NEVER DISCLOSE THIS COLUMN,{y},{z}\n" for x, y, z in records))
    target = root / "Scalar field.sciplot"
    table = {"sheet": None, "header_rows": [0], "unit_row": 1, "data_start_row": 2,
             "data_end_row": len(records) + 2}
    request = {"version": 1, "action": "create", "source": str(source), "project_file": str(target),
               "heatmap": {"table_selection": table, "column_indices": {"x": 0, "y": 2, "z": 3},
                           "grid": {"x_values": list(range(nx)), "y_values": list(range(ny))},
                           "color_range": [-2, 3]}}
    result = _cli("task", "start", "--request", _write_request(root, request), "--task-dir", root / "task")
    assert result["status"] == "complete", result
    return source, target, table, result["result"], {(x, y): index for index, (x, y, _) in enumerate(records, 2)}


def _area(r0, r1, c0, c1):
    return {"row_start": r0, "row_end": r1, "column_start": c0, "column_end": c1}


def _selector(result, window=None):
    selected = {"scope": "scalar_cells", "target": "mark:scalar", "expected_project_id": result["project_id"],
                "expected_revision": result["revision_token"]}
    if window is not None:
        selected["cell_window"] = window
    return selected


@pytest.mark.comprehensive
@pytest.mark.parametrize("shape", [(4, 3), (41, 31)], ids=["small", "scale"])
def test_exact_scalar_cells_stay_physical_offline_and_do_not_write(tmp_path, monkeypatch, shape):
    nx, ny = shape
    source, target, table, created, original_rows = _create(tmp_path, nx, ny)
    original_sha = file_sha256(source)
    source.rename(tmp_path / "Detached raw.csv")
    target = target.rename(tmp_path / "Relocated archive.sciplot")
    sha = file_sha256(target)
    before = target.stat()
    service = PlotService()
    plot = created["plot_id"]

    def unexpected(*_args, **_kwargs):
        pytest.fail("Exact read must neither parse the original table nor dispatch native rendering.")

    monkeypatch.setattr("sciplot_core.source_tables.heatmap_tables.load_heatmap_table", unexpected)
    monkeypatch.setattr("sciplot_core.native_process.session.PersistentWorker._start", unexpected)

    def read(query):
        return service.open(target, plot, description=query)

    discovery = service.open(target, plot, description={"scope": "summary"})["scalar_cell_report"]
    assert discovery["selector"] == {key: value for key, value in _selector(created).items() if key != "target"}
    assert discovery["targets"]["mark:scalar"]["grid_shape"] == [ny, nx]
    assert discovery["targets"]["mark:scalar"]["z_unit"] == "Pa"
    candidate, continued = project_file_continuation_evidence(
        target, source, None, max_manifest_bytes=MAX_RECORD_BYTES, offline=True)
    assert candidate["source_status"] == "recorded_offline"
    assert continued["scalar_cell_report"] == discovery
    summary = read(_selector(created))
    assert "cells" not in summary and summary["grid_shape"] == [ny, nx] and summary["read_only"]
    assert summary["color_range"] == [-2, 3] and summary["z_unit"] == "Pa"
    assert summary["source"].items() >= {"sha256": original_sha, "file_name": source.name,
                                         "sheet": None, "table_selection": table}.items()
    assert summary["source"]["source_id"] != summary["source"]["source_alias"] == "raw:scalar"
    assert [(summary["columns"][axis]["column_index"], summary["columns"][axis]["unit"]) for axis in "xyz"] == [
        (0, "mm"), (2, "mm"), (3, "Pa")]
    assert summary["observation_revision"] == summary["current_revision"] == created["revision_token"]

    early = read(_selector(created, _area(0, 2, 0, 3)))["cells"]
    plus, minus, clipped, _, blank, upper = early
    assert copysign(1, plus["raw"]["z"]) == 1 and copysign(1, plus["display"]["z"]) == 1
    assert copysign(1, minus["raw"]["z"]) == -1 and copysign(1, minus["display"]["z"]) == -1
    assert clipped["raw"]["z"] == -4 and clipped["display"]["z"] == -2
    assert upper["raw"]["z"] == 6 and upper["display"]["z"] == 3
    assert blank == {"row_index": 1, "column_index": 1, "x": 1, "y": 1,
                     "source_row_index": original_rows[(1, 1)], "status": "blank_z",
                     "raw": {"x": 1, "y": 1, "z": None}, "display": {"x": 1, "y": 1, "z": None}}
    assert [(cell["column_index"], cell["row_index"], cell["source_row_index"]) for cell in early] == [
        (x, y, original_rows[(x, y)]) for y in range(2) for x in range(3)]
    assert read(_selector(created, _area(ny-1, ny, nx-1, nx)))["cells"] == [
        {"row_index": ny-1, "column_index": nx-1, "x": nx-1, "y": ny-1, "source_row_index": None,
         "status": "unobserved", "raw": None, "display": {"x": nx-1, "y": ny-1, "z": None}}]
    for malformed in (_area(False, 1, 0, 1), _area(0, 11, 0, 10)):
        with pytest.raises(EngineError) as exc:
            read(_selector(created, malformed))
        assert exc.value.reason_code == "invalid_description_selector"
    with pytest.raises(EngineError) as exc:
        read(_selector(created, _area(ny, ny+1, 0, 1)))
    assert exc.value.reason_code == "project_file_scalar_cells_range_invalid"
    with pytest.raises(EngineError) as exc:
        read({**_selector(created), "target": "mark:other"})
    assert exc.value.reason_code == "project_file_scalar_cells_unsupported"
    encoded = json.dumps(summary) + json.dumps(early)
    assert str(source.parent) not in encoded and "NEVER DISCLOSE THIS COLUMN" not in encoded
    assert file_sha256(target) == sha
    assert (target.stat().st_ino, target.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


@pytest.mark.comprehensive
def test_scalar_cells_can_observe_saved_revision_but_reject_forged_token(tmp_path):
    source, target, _, created, _ = _create(tmp_path, 4, 3)
    source.unlink()
    service, plot = PlotService(), created["plot_id"]
    plan = service.intent(target, {"mode": "plan", "plot_id": plot, "base_revision": 0, "target_id": "axis:x",
                                   "idempotency_key": "edit-position-title", "property": "axis.label", "value": "New label"})
    assert not plan["saved"]
    saved = service.intent(target, plan["apply_request"])
    assert saved["saved"] and saved["revision"] == 1
    target = target.rename(tmp_path / "Moved edited scalar.sciplot")
    sha = file_sha256(target)
    before = target.stat()
    picked = _selector(created, _area(0, 1, 1, 2))
    older = service.open(target, plot, description=picked)
    latest = service.open(target, plot, description={**picked, "expected_revision": saved["revision_token"]})
    assert older["observation_revision"] == created["revision_token"]
    assert older["current_revision"] == latest["observation_revision"] == saved["revision_token"]
    assert older["cells"] == latest["cells"]
    assert copysign(1, older["cells"][0]["raw"]["z"]) == -1
    assert older["source"] == latest["source"]
    historical_summary = service.open(target, plot, description={key: value for key, value in picked.items()
                                                                 if key not in {"target", "cell_window", "scope"}}
                                      | {"scope": "summary"})
    assert historical_summary["scalar_cell_report"]["selector"]["expected_revision"] == created["revision_token"]
    assert "edit_targets" not in historical_summary

    forged = copy.deepcopy(picked)
    forged["expected_revision"]["presentation_hash"] = "6"*64
    for selection in (forged, {**picked, "expected_project_id": "a"*32}):
        with pytest.raises(EngineError):
            service.open(target, plot, description=selection)
    assert file_sha256(target) == sha and target.stat().st_ino == before.st_ino

    original_sha = older["source"]["sha256"]
    corrupted_members = {
        "source": lambda name: name.startswith("store/objects/") and name.endswith("/" + original_sha),
        "plotir": lambda name: name.startswith("store/semantic-derived/") and "/state/ir/" in name,
    }
    for reason, select in corrupted_members.items():
        invalid = target.with_name(f"Tampered {reason}.sciplot")
        with ZipFile(target) as exact, ZipFile(invalid, "x") as corrupt:
            member = next(item for item in exact.namelist() if select(item))
            for entry in exact.infolist():
                data = exact.read(entry)
                if entry.filename == member:
                    data = bytes([data[0] ^ 1]) + data[1:]
                corrupt.writestr(entry, data)
        unchanged = file_sha256(invalid)
        with pytest.raises(EngineError) as exc:
            service.open(invalid, plot, description=picked)
        assert exc.value.reason_code == "project_file_invalid"
        assert file_sha256(invalid) == unchanged
