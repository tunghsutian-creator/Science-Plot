"""Synthetic FTIR physical-row proofs through the registered parser and Managed binding."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from sciplot_core.data_mapping import raw_tables
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.source_tables.read_session import table_read_session
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_ftir_stack import prepare_ftir_stack_plan
from sciplot_core.task_semantic_figure import build_request


def _fixture(path: Path, count: int, points: int, mode: str) -> list[list[object]]:
    header, unit = ("Absorbance", "a.u.") if mode == "absorbance" else ("Transmittance", "%")
    samples = ["E00", "E0", *(f"Series {i}" for i in range(2, count))]
    rows = [[cell for _ in samples for cell in ("Wavenumber", header)],
            [cell for _ in samples for cell in ("cm^-1", unit)],
            [label for label in samples for _ in range(2)]]
    for row in range(points):
        values = []
        for i in range(count):
            x = 430.25 + ((row + 1) % points) * 6.25 + i * 2.0
            y = ((row % 9) - 3) * 0.25 + i + (75.0 if mode == "transmittance" else 0.0)
            values.extend(("", "") if i == 0 and row == points // 2 else (x, y))
        rows.append(values)
    _write(path, rows)
    return rows


def _write(path: Path, rows: list[list[object]]) -> None:
    with path.open("w", newline="") as stream:
        csv.writer(stream, delimiter="\t" if path.suffix == ".tsv" else ",").writerows(rows)


def _intent(mode: str = "transmittance", *blocks: int) -> dict:
    return {"rule_id": "ftir_spectrum", "x": {"quantity": "wavenumber"}, "y": {"quantity": mode},
            **({"selection": {"blocks": [{"source_id": "source:0", "table_id": "table:0", "block_id": f"block:{i}"}
                                         for i in blocks]}} if blocks else {})}


@pytest.mark.parametrize(("suffix", "mode", "count", "points", "selection"),
    [(".csv", "transmittance", 2, 31, ()), (".tsv", "absorbance", 8, 601, (7, 0, 2))])
def test_one_ftir_stack_table_parse_preserves_exact_measured_rows_and_selected_order(
    tmp_path, monkeypatch, suffix, mode, count, points, selection,
):
    path = tmp_path / ("original" + suffix)
    _fixture(path, count, points, mode)
    digest = file_sha256(path)
    private_copy = path.rename(tmp_path / ("bound" + suffix))
    load = raw_tables._read_original_cells
    reads = []

    def read(*args, **kwargs):
        reads.append(args[1])
        return load(*args, **kwargs)

    monkeypatch.setattr(raw_tables, "_read_original_cells", read)
    intent = _intent(mode, *selection)
    with table_read_session():
        plan = prepare_ftir_stack_plan(path, intent, read_path=private_copy)
        stack = plan["ftir_stack"]
        managed = build_request({"request": {"intent": intent}, "semantic_plan": plan,
            "plan_confirmation": {"mode": "verified_raw_curve", **stack},
            "task_dir": str(tmp_path), "intent_revision": 1}, read_path=private_copy)

    assert reads == [private_copy]
    assert file_sha256(private_copy) == digest and not path.exists()
    selected = stack["selected"]
    expected_indices = sorted(selection or tuple(range(count)))
    assert [row["block_id"] for row in selected] == [f"block:{i}" for i in expected_indices]
    assert [row["point_count"] for row in selected] == [points] * len(expected_indices)
    assert [row["finite_point_count"] for row in selected] == [points - int(i == 0) for i in expected_indices]
    assert selected[0]["missing_row_indices"] == [3 + points // 2]
    assert selected[0]["sample"] == "E00"
    assert [row["x_column_index"] for row in selected] == [2 * i for i in expected_indices]
    assert [row["y_column_index"] for row in selected] == [2 * i + 1 for i in expected_indices]
    assert {row["x_unit"] for row in selected} == {"cm^-1"}
    assert {row["y_unit"] for row in selected} == {"%" if mode == "transmittance" else "a.u."}
    assert all(row["table_selection"] == {"sheet": None, "header_rows": [0], "unit_row": 1, "sample_row": 2,
                                         "data_start_row": 3, "data_end_row": 3 + points} for row in selected)
    assert stack["source_sha256"] == digest and stack["response_mode"] == mode
    assert plan["resolved_axes"]["x"]["direction"] == "descending"
    assert [source["path"] for source in managed["data_binding"]["data_sources"]] == [str(path)] * len(selected)
    assert [slot["sample"] for slot in managed["data_binding"]["slots"].values()] == [row["sample"] for row in selected]
    spec = managed["template_definition"]["figure_spec"]
    assert spec["views"][0]["display_stack"] == "spectral_stack_v1"
    assert not spec["guides"][0]["visible"]
    assert [mark["type"] for layer in spec["views"][0]["layers"] for mark in layer["marks"]] == ["line"] * len(selected)


@pytest.mark.parametrize("defect", ["mixed", "wrong-unit", "unknown-response", "duplicate-sample",
                                     "paired-gap-missing-one", "measurement-table-disconnected", "too-few"])
def test_ftir_stack_refuses_hiding_invalid_physical_science(tmp_path, defect):
    path = tmp_path / "measured.csv"
    rows = _fixture(path, 3, 31, "transmittance")
    if defect == "mixed":
        rows[0][3], rows[1][3] = "Absorbance", "a.u."
    elif defect == "wrong-unit":
        rows[1][2] = "m^-1"
    elif defect == "unknown-response":
        rows[0][3] = "Spectral response"
    elif defect == "duplicate-sample":
        rows[2][2:4] = rows[2][:2]
    elif defect == "paired-gap-missing-one":
        rows[4][1] = ""
    elif defect == "measurement-table-disconnected":
        rows[4] = [""] * 6
    elif defect == "too-few":
        rows = [row[:2] for row in rows if row[:2] != ["", ""]]
    _write(path, rows)
    snapshot = path.read_bytes()
    with pytest.raises(TaskControlError) as exc:
        prepare_ftir_stack_plan(path)
    assert exc.value.reason_code == "ftir_stack_source_contract_invalid"
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == snapshot


@pytest.mark.parametrize(("intent", "reason"), [
    (_intent("absorbance"), "ftir_stack_source_contract_invalid"),
    ({**_intent(), "y": {"quantity": "transmittance", "unit": "a.u."}}, "ftir_stack_source_contract_invalid"),
    ({**_intent(), "x": {"quantity": "wavenumber", "direction": "ascending"}}, "ftir_stack_source_contract_invalid"),
    (_intent("transmittance", 0), "ftir_stack_source_contract_invalid"),
    (_intent("transmittance", 0, 2, 9), "semantic_source_selection_unmatched"),
    ({**_intent(), "x": {"quantity": "wavenumber", "column_id": "column:1"}}, "semantic_coordinate_mapping_required"),
])
def test_ftir_stack_does_not_replace_an_explicit_source_or_quantity_request(tmp_path, intent, reason):
    path = tmp_path / "measured.csv"
    _fixture(path, 3, 31, "transmittance")
    with pytest.raises(TaskControlError) as exc:
        prepare_ftir_stack_plan(path, intent)
    assert exc.value.reason_code == reason
    assert list(tmp_path.iterdir()) == [path]
