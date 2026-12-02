"""Public XLSX authoring keeps original physical XYZ and copies only selected data outward."""

import csv
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_bound_heatmap_archive import _write_request
from test_task_ordinary_categorical_native import _cli


def _original(root, w, h, *, variant):
    from openpyxl import Workbook

    source = root / f"Measured map {variant}.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Exact Measurements "
    sheet.append(("X position", "Unselected note", "Y height", "Z response"))
    sheet.append(("mm", "", "mm", "Pa"))
    points = []
    for y in reversed(range(h)):
        for x in reversed(range(w)):
            if (x, y) == (w - 1, h - 1):  # no original row
                continue
            value = (y * w + x) * 0.0625 + variant
            if (x, y) == (1, 1):
                value = None
            elif (x, y) == (0, 0):
                value = 0.0
            elif (x, y) == (1, 0):
                value = -0.0
            notes = "=1+1" if (x, y) == (0, 0) else "Unselected note"
            sheet.append((x, notes, y, value))
            points.append((x, y, value))
    hidden = book.create_sheet("Hidden metadata")
    hidden.sheet_state = "veryHidden"
    hidden.append(("SYNTHETIC_NOT_A_MEASUREMENT", "#DIV/0!", "=1+1"))
    book.save(source)
    return source, points, {"table_selection": {
        "sheet": sheet.title, "header_rows": [0], "unit_row": 1, "data_start_row": 2,
        "data_end_row": 2 + len(points),
    }, "column_indices": {"x": 0, "y": 2, "z": 3},
        "grid": {"x_values": list(range(w)), "y_values": list(range(h))}}


@pytest.mark.comprehensive
@pytest.mark.parametrize("shape", [(4, 3), (41, 31)], ids=["small", "scale"])
def test_bound_heatmap_original_workbook_cli_create_append_and_native_reopen(tmp_path, shape):
    import pymupdf

    root = tmp_path.resolve()
    target = root / "Selected fields.sciplot"
    w, h = shape
    originals = [_original(root, w, h, variant=variant) for variant in (0, 1)]
    base = {"version": 1, "action": "create"}
    source, _, heatmap = originals[0]
    new = {**base, "source": str(source), "heatmap": heatmap, "project_file": str(target)}
    missing_sheet = new | {"heatmap": heatmap | {
        "table_selection": heatmap["table_selection"] | {"sheet": "Exact Measurements"},
    }}
    rejected = _cli("task", "start", "--request", _write_request(root, missing_sheet), "--task-dir", root / "bad",
                    success=False)
    refusal = rejected.get("blocker", rejected)
    assert refusal["reason_code"] == "heatmap_binding_invalid" and not target.exists(), rejected

    created = _cli("task", "start", "--request", _write_request(root, new), "--task-dir", root / "first")
    source, points, heatmap = originals[1]
    appended = _cli("task", "start", "--request", _write_request(root, {**base,
        "source": str(source), "heatmap": heatmap, "append_to": str(target),
        "expected_generation": created["result"]["generation"],
    }), "--task-dir", root / "second")
    assert created["status"] == appended["status"] == "complete"
    first, second = created["result"], appended["result"]
    assert first["plot_id"] != second["plot_id"] and first["scientific_hash"] != second["scientific_hash"]
    with ZipFile(target) as sealed:
        for original, _, _ in originals:
            # The project keeps the full original, not an alleged lossy CSV rewrite.
            workbook = original.read_bytes()
            assert any(sealed.read(name) == workbook for name in sealed.namelist()
                       if sealed.getinfo(name).file_size == len(workbook))
    source_sha = file_sha256(source)
    for original, _, _ in originals:
        original.rename(root / f"offline {original.name}")
    moved = target.rename(root / "Portable fields.sciplot")
    before = file_sha256(moved)
    plot = second["plot_id"]
    opened = _cli("plot", "open", moved, "--figure", plot, "--direct")
    assert opened["revision_token"] == second["revision_token"]
    revision = root / "pin.json"
    revision.write_text(json.dumps(second["revision_token"]))
    export = ["plot", "export", moved, "--plot-id", plot, "--revision", 0, "--revision-token", revision, "--direct"]
    pdf = _cli(*export, "--output-dir", root / "pdf")
    with pymupdf.open(pdf["exports"][0]["path"]) as document:
        page = document[0]
        assert document.page_count == 1 and page.get_image_info()
        text = page.get_text()
        assert all(label in text for label in ("X position", "Y height", "Z response"))
        assert "SYNTHETIC" not in text and "Unselected" not in text
    data = _cli(*export, "--plotted-csv", "--output-dir", root / "plotted")
    [record] = data["exports"]
    [provenance] = record["provenance"]["sources"]
    assert provenance["sha256"] == source_sha and provenance["table_selection"] == heatmap["table_selection"]
    assert provenance["row_count"] == len(points)
    with ZipFile(moved) as sealed:
        exact_irs = [json.loads(sealed.read(name)) for name in sealed.namelist()
                     if name.startswith("store/semantic-derived/") and "/state/ir/" in name and name.endswith(".json")]
    [exact_ir] = [candidate for candidate in exact_irs if candidate["scientific_hash"] == second["scientific_hash"]]
    [row_binding] = exact_ir["datasets"][record["dataset_id"]]["provenance"]["sources"]
    assert row_binding["sha256"] == source_sha and row_binding["rows"] == list(range(2, 2 + len(points)))
    assert data["scientific_hash"] == pdf["scientific_hash"] == second["scientific_hash"]
    with Path(record["path"]).open(newline="") as handle:
        rows = [(float(row["X position"]), float(row["Y height"]), row["Z response"]) for row in csv.DictReader(handle)]
    assert rows == [(x, y, "" if z is None else str(z)) for x, y, z in points]
    assert file_sha256(moved) == before
