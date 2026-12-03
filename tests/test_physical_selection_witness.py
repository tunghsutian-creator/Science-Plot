import csv

import pytest

from sciplot_core.data_mapping.table_choice import select_table, source_table_snapshot
from sciplot_core.source_inspection.physical_selection import (
    PhysicalSelectionError, condition_witness, selection_witness, validate_disjoint_runs,
)


@pytest.mark.parametrize("size", [2, 8])
def test_exact_mass_alternatives_are_physical_not_inferred(tmp_path, size):
    source = tmp_path / "copy without identity in file name.csv"
    n = 19 if size == 2 else 281
    with source.open("w", newline="") as stream:
        csv.writer(stream).writerows([
            ("Time", "Mass", "Mass"), ("s", "%", "%"), ("step", "step", "step"),
            *((i - (i == 9), None if i == 6 else 55 - i / 8, 4901 + i) for i in range(n)),
        ])
    region = {"sheet": None, "header_rows": [0], "unit_row": 1, "sample_row": 2,
              "data_start_row": 3, "data_end_row": n + 3}
    table = select_table(source_table_snapshot(source, rule_id="ordinary_xy"), region)
    witness = selection_witness(table, roles={"x": 0, "y": 1},
                                conditions={"pressure_mbar": 50}, baseline_conditions={"pressure_mbar": 50})
    assert witness["region"] == region
    assert witness["source"]["sha256"] == table["file_sha256"]
    assert witness["condition"]["status"] == "match"
    assert witness["condition"]["authority"] == {"pressure_mbar": "declared"}
    y = witness["roles"]["y"]
    decoy, = witness["alternatives"]["y"]
    assert (y["header"], y["observed_unit"]) == (decoy["header"], decoy["observed_unit"]) == ("Mass", "%")
    assert (y["column_index"], decoy["column_index"]) == (1, 2)
    assert y["measured_rows"][0] == {"row": 3, "value": "55.0"}
    assert decoy["measured_rows"][0] == {"row": 3, "value": "4901"}
    assert y["non_numeric_rows"] == [9] and y["finite_rows"] == n-1
    assert decoy["non_numeric_rows"] == [] and decoy["finite_rows"] == n


def test_physical_regions_across_one_workbook_require_distinct_independence(tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "ordinary instrument.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Repeated conditions"
    for row in [
        ("Time", "Mass", "Mass"), ("s", "%", "%"), (0, 51, 4701), (1, 50, 4702),
        ("Time", "Mass", "Mass"), ("s", "%", "%"), (0, 53, 5501), (1, 52, 5502),
    ]:
        sheet.append(row)
    book.save(path)
    book.close()
    snapshot = source_table_snapshot(path, rule_id="ordinary_xy")

    def run(start):
        selected = select_table(snapshot, {"sheet": sheet.title, "header_rows": [start],
                                             "unit_row": start+1, "data_start_row": start+2,
                                             "data_end_row": start+4})
        return selection_witness(selected, roles={"x": 0, "y": 1})

    first, later = run(0), run(4)
    validate_disjoint_runs([("Specimen record 1", first), ("Specimen record 2", later)])
    with pytest.raises(PhysicalSelectionError, match="exactly once") as duplicate:
        validate_disjoint_runs([("same explicit id", first), ("same explicit id", later)])
    assert duplicate.value.reason_code == "independent_batch_identity_required"
    with pytest.raises(PhysicalSelectionError) as overlap:
        validate_disjoint_runs([("distinct id 1", first), ("distinct id 2", first)])
    assert overlap.value.reason_code == "independent_batch_regions_overlap"


def test_claimed_condition_cannot_override_observed_or_baseline():
    assert condition_witness()["status"] == "unconfirmed"
    equal = condition_witness([{"gauge_mm": 17}], baseline_conditions={"gauge_mm": 17})
    assert equal["status"] == "match"
    assert equal["authority"] == {"gauge_mm": "observed"}
    with pytest.raises(PhysicalSelectionError) as diff:
        condition_witness([{"gauge_mm": 21}], baseline_conditions={"gauge_mm": 17})
    assert diff.value.reason_code == "measurement_condition_changed"
    with pytest.raises(PhysicalSelectionError) as lie:
        condition_witness([{"gauge_mm": 21}], conditions={"gauge_mm": 17})
    assert lie.value.reason_code == "measurement_condition_conflict"


def test_unit_conversion_evidence_requires_actual_digest_region_column(tmp_path):
    source = tmp_path / "calibrated.csv"
    source.write_text("Temperature,Storage Modulus\nK,kPa\n273.15,2000\n274.15,2100\n")
    region = {"sheet": None, "header_rows": [0], "unit_row": 1, "data_start_row": 2,
              "data_end_row": 4}
    selected = select_table(source_table_snapshot(source, rule_id="ordinary_xy"), region)
    x = {"factor": 1, "offset": -273.15, "from_unit": "K", "to_unit": "°C"}
    y = {"factor": .001, "offset": 0, "from_unit": "kPa", "to_unit": "MPa"}
    context = {"source_sha256": selected["file_sha256"], "table_id": "table:0", "block_id": "block:0",
               "table_selection": region, "coordinates": {
        "x": {"column_index": 0, "header": "Temperature", "observed_unit": "K", "unit_relation": x},
        "y": {"column_index": 1, "header": "Storage Modulus", "observed_unit": "kPa", "unit_relation": y},
    }}
    got = selection_witness(selected, roles={"x": 0, "y": 1}, contexts=[context])
    assert got["roles"]["x"]["unit_relation"] == x and got["roles"]["y"]["unit_relation"] == y
    assert got["block_id"] == "block:0"
    invalid = selection_witness(selected, roles={"x": 0, "y": 1}, contexts=[{**context, "source_sha256": "0"*64}])
    assert "unit_relation" not in invalid["roles"]["x"]


def test_existing_archive_ambiguity_explains_only_actual_eligible_columns(tmp_path):
    from sciplot_core.task_errors import TaskControlError
    from sciplot_core.task_semantic_plan import prepare_plan

    src = tmp_path / "observed.csv"
    src.write_text("Time,Mass,Mass,Private memo\ns,%,%,\nstep,step,step,step\n0,55,4901,UNSELECTED\n"
                   "1,53,4902,UNSELECTED\n2,52,4903,UNSELECTED\n")
    with pytest.raises(TaskControlError) as error:
        prepare_plan([src], {"x": {"quantity": "time"}, "y": {"quantity": "mass"}})
    assert error.value.reason_code == "semantic_coordinate_mapping_required"
    choice = error.value.issues[0]["source_blocks"][0]["physical_choices"]
    assert choice["index_basis"] == "zero_based_end_exclusive"
    assert choice["region"]["data_start_row"] == 3
    assert [column["column_index"] for column in choice["columns"]] == [1, 2]
    assert [column["measured_rows"][0] for column in choice["columns"]] == [
        {"row": 3, "value": "55"}, {"row": 3, "value": "4901"},
    ]
    assert "UNSELECTED" not in str(choice)


@pytest.mark.parametrize("scale", [2, 8])
def test_same_witness_keeps_actual_replicate_and_scalar_roles_distinct(tmp_path, scale):
    from test_reviewed_paper_intake_native import measured_fixture

    fixture = measured_fixture(tmp_path, scale)
    book = fixture["originals"][-1]
    snapshot = source_table_snapshot(book)
    grouped = fixture["categorical"]
    replicate = selection_witness(select_table(snapshot, grouped["table_selection"]), roles={
        "sample": grouped["sample_column"], "condition": grouped["condition_column"],
        "replicate_value": grouped["value_columns"][0]["column_index"],
    })
    scalar = fixture["heatmap"]
    grid = selection_witness(select_table(snapshot, scalar["table_selection"]), roles=scalar["column_indices"])
    assert replicate["source"] == grid["source"]
    assert replicate["region"]["sheet"] == "Strength observations"
    assert grid["region"]["sheet"] == "Selected field "
    assert replicate["roles"]["replicate_value"]["non_numeric_count"] == scale * 2
    assert replicate["roles"]["replicate_value"]["finite_rows"] == scale * 2 * (fixture["n"] - 1)
    assert grid["roles"]["z"]["non_numeric_count"] == 1
    assert grid["roles"]["z"]["finite_rows"] == len(fixture["field"]) - 1
    assert grid["roles"]["z"]["observed_unit"] == "Pa"
    assert "OMIT" not in str(replicate) + str(grid)
