"""Strict raw XYZ grid binding never turns a missing cell into an observation."""
from pathlib import Path

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_transforms import validate_dataset
from sciplot_core.plot_engine.bound_heatmap_source import load_heatmap_source
from sciplot_core.source_tables.heatmap_tables import project_heatmap_grid


_ROWS = ["0,,20,ignore,2", "10,,10,ignore,0", ",,30,ignore,1", "-4,,10,ignore,2", "7,,30,ignore,0"]


def _source(tmp_path: Path, rows: list[str]) -> tuple[Path, dict]:
    path = tmp_path / "map.csv"
    path.write_text("A synthetic original\nResponse,,Vertical,Notes,Horizontal\nmV,,mm,,s\n" + "\n".join(rows) + "\n")
    return path, {"source_id": "raw:heatmap", "sha256": file_sha256(path),
                  "table_selection": {"sheet": None, "header_rows": [1], "unit_row": 2, "data_start_row": 3,
                                      "data_end_row": 3 + len(rows)},
                  "column_indices": {"x": 4, "y": 2, "z": 0},
                  "x_values": [2., 0., 1.], "y_values": [20., 30., 10.]}


def _bind(path, *, x_values, y_values, **source):
    dataset = load_heatmap_source(path, **source)
    columns = {role: column["values"] for role, column in dataset["columns"].items()}
    rows = dataset["provenance"]["sources"][0]["rows"]
    return {**project_heatmap_grid(x_values, y_values, columns, original_rows=rows), "source_dataset": dataset}


@pytest.mark.focused
def test_bound_heatmap_uses_physical_rows_for_unsorted_zero_missing_and_explicit_null(tmp_path):
    path, binding = _source(tmp_path, _ROWS)
    original = path.read_bytes()
    field = _bind(path, **binding)
    assert field["x_values"] == [0., 1., 2.] and field["y_values"] == [10., 20., 30.]
    assert field["grid_shape"] == [3, 3] and (field["z_data_min"], field["z_data_max"]) == (-4., 10.)
    assert field["z_values"] == [[10., None, -4.], [None, None, 0.], [7., None, None]]
    assert field["source_rows"] == [[4, None, 6], [None, None, 3], [7, 5, None]]
    assert validate_dataset(field["source_dataset"]) == {
        "id": "raw:heatmap", "columns": {
            "x": {"label": "Horizontal", "unit": "s", "values": [2., 0., 1., 2., 0.]},
            "y": {"label": "Vertical", "unit": "mm", "values": [20., 10., 30., 10., 30.]},
            "z": {"label": "Response", "unit": "mV", "values": [0., 10., None, -4., 7.]}},
        "provenance": {"sources": [{
            "source_id": "raw:heatmap", "sha256": binding["sha256"], "table_selection": binding["table_selection"],
            "column_indices": {"x": 4, "y": 2, "z": 0}, "rows": [3, 4, 5, 6, 7],
        }], "transforms": []}}
    raw_columns = {name: column["values"] for name, column in field["source_dataset"]["columns"].items()}
    assert project_heatmap_grid(binding["x_values"], binding["y_values"], raw_columns) == {
        key: value for key, value in field.items() if key not in {"source_dataset", "source_rows"}}
    assert path.read_bytes() == original


@pytest.mark.focused
@pytest.mark.parametrize(("rows", "override", "message"), [
    (_ROWS + [",,30,ignore,1"], {}, r"Duplicate X/Y pair at original rows 5 and 8"),
    (["NaN,,20,ignore,2", *_ROWS[1:]], {}, r"finite Z value at original row 3, column 0"),
    (["oops,,20,ignore,2", *_ROWS[1:]], {}, r"finite Z value at original row 3, column 0"),
    (["inf,,20,ignore,2", *_ROWS[1:]], {}, r"finite Z value at original row 3, column 0"),
    (["0,,20,ignore,", *_ROWS[1:]], {}, r"finite X value at original row 3, column 4"),
    (["0,,20,ignore,3", *_ROWS[1:]], {}, r"Original row 3 does not match the declared X/Y centers"),
    (_ROWS, {"x_values": [0, 1, 3]}, r"declared X centers must have a regular spacing"),
    (_ROWS, {"x_values": [0, 1, 2, 3]}, r"No original row records X center 3"),
    (_ROWS, {"y_values": [10, 20, 30, 40]}, r"No original row records Y center 40"),
    (_ROWS[:2] + _ROWS[3:], {}, r"No original row records X center 1"),
    (_ROWS, {"column_indices": {"x": 4, "y": 4, "z": 0}}, r"three different zero-based original columns"),
])
def test_bound_heatmap_refuses_ambiguous_bad_or_wholly_missing_positions(tmp_path, rows, override, message):
    path, binding = _source(tmp_path, rows)
    with pytest.raises(ValueError, match=message):
        _bind(path, **(binding | override))


@pytest.mark.focused
def test_bound_heatmap_refuses_changed_original_bytes(tmp_path):
    path, binding = _source(tmp_path, _ROWS)
    path.write_bytes(path.read_bytes().replace(b"10,,10", b"12,,10"))
    with pytest.raises(ValueError, match=r"Original table changed"):
        _bind(path, **binding)


def _workbook(tmp_path, *, replace=None, cached_formula=False):
    from datetime import date
    import re
    from zipfile import ZIP_DEFLATED, ZipFile

    from openpyxl import Workbook

    path = tmp_path / "map.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Measured Field "
    for row in [
        ("Response", "Ignore", "Height", "Position"), ("Pa", None, "mm", "mm"),
        (-0.0, "=7+7", 1, 1), (0.0, "ignore", 0, 2), (None, None, 0, 0), (1.5, None, 1, 0),
    ]:
        sheet.append(row)
    hidden = workbook.create_sheet("Unselected")
    hidden.sheet_state = "veryHidden"
    hidden.append(("private sentinel", date(2026, 1, 1), "#DIV/0!", "=7-8"))
    if replace is not None:
        sheet["A3"] = replace
    workbook.save(path)
    if cached_formula:
        with ZipFile(path, "r") as stored:
            parts = {name: stored.read(name) for name in stored.namelist()}
        part = "xl/worksheets/sheet1.xml"
        parts[part], found = re.subn(rb"<f>3[+]4</f><v(?:></v>|\s*/>)", b"<f>3+4</f><v>7</v>", parts[part])
        assert found == 1
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as stored:
            for name, payload in parts.items():
                stored.writestr(name, payload)
    return path, {"source_id": "raw:heatmap", "sha256": file_sha256(path),
                  "table_selection": {"sheet": sheet.title, "header_rows": [0], "unit_row": 1,
                                      "data_start_row": 2, "data_end_row": 6},
                  "column_indices": {"x": 3, "y": 2, "z": 0},
                  "x_values": [0., 1., 2.], "y_values": [0., 1.]}


@pytest.mark.focused
def test_bound_heatmap_strict_workbook_preserves_typed_physical_xyz_and_observed_blanks(tmp_path, monkeypatch):
    from sciplot_core.source_tables import raw_readers
    from sciplot_core.source_tables.read_session import table_read_session

    path, binding = _workbook(tmp_path)
    original = path.read_bytes()
    exact = raw_readers._project_xlsx_stream
    streams = []

    def traced(reader, target, *args):
        streams.append(target)
        return exact(reader, target, *args)

    monkeypatch.setattr(raw_readers, "_project_xlsx_stream", traced)
    with table_read_session():
        field = _bind(path, **binding)
        assert _bind(path, **binding) == field
        assert streams == ["xl/worksheets/sheet1.xml"]
        stale = original + b"different"
        path.write_bytes(stale)
        with pytest.raises(ValueError, match="Original table changed"):
            _bind(path, **binding)
        assert path.read_bytes() == stale
    source = field["source_dataset"]
    assert field["source_rows"] == [[4, None, 3], [5, 2, None]]
    assert field["z_values"] == [[None, None, 0.0], [1.5, -0.0, None]]
    assert [value.hex() for value in source["columns"]["z"]["values"][:2]] == [
        (-0.0).hex(), (0.0).hex(),
    ]
    assert source["columns"]["z"] == {"label": "Response", "unit": "Pa", "values": [-0.0, 0.0, None, 1.5]}
    assert source["provenance"]["sources"] == [{
        "source_id": "raw:heatmap", "sha256": binding["sha256"],
        "table_selection": binding["table_selection"], "column_indices": {"x": 3, "y": 2, "z": 0},
        "rows": [2, 3, 4, 5],
    }]


@pytest.mark.focused
@pytest.mark.parametrize(("kind", "value", "cached"), [
    ("formula", "=3+4", False), ("cached formula", "=3+4", True), ("error", "#DIV/0!", False),
    ("boolean", True, False), ("date", "DATE", False), ("numeric text", "1.5", False),
], ids=["formula", "cached-formula", "error", "boolean", "date", "numeric-text"])
def test_bound_heatmap_refuses_nonmeasured_workbook_cells(tmp_path, kind, value, cached):
    from datetime import date

    path, binding = _workbook(tmp_path, replace=date(2026, 1, 1) if kind == "date" else value, cached_formula=cached)
    if cached:
        from openpyxl import load_workbook

        loaded = load_workbook(path, data_only=True)
        try:
            assert loaded[binding["table_selection"]["sheet"]]["A3"].value == 7
        finally:
            loaded.close()
    pattern = "XLSX formulas and errors" if "formula" in kind or kind == "error" else "literal numeric or blank XLSX cell"
    with pytest.raises(ValueError, match=pattern) as error:
        _bind(path, **binding)
    assert "original row 2, column 0" in str(error.value)


@pytest.mark.focused
def test_bound_heatmap_selects_one_literal_sheet_without_fallback(tmp_path):
    path, binding = _workbook(tmp_path)
    original = binding["table_selection"]
    for missing in (None, "", "Measured Field", "measured field "):
        with pytest.raises(ValueError, match="exact original (XLSX )?worksheet"):
            _bind(path, **(binding | {"table_selection": original | {"sheet": missing}}))
    path, binding = _source(tmp_path, _ROWS)
    with pytest.raises(ValueError, match="select sheet=null"):
        _bind(path, **(binding | {"table_selection": binding["table_selection"] | {"sheet": "Measured Field "}}))


@pytest.mark.focused
def test_bound_heatmap_rejects_a_header_row_also_declared_as_units(tmp_path):
    path, binding = _source(tmp_path, _ROWS)
    binding["table_selection"]["unit_row"] = binding["table_selection"]["header_rows"][0]
    with pytest.raises(ValueError, match=r"distinct original unit row"):
        _bind(path, **binding)
