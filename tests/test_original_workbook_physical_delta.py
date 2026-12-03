from io import BytesIO

from openpyxl import Workbook
import pytest

from sciplot_core.project_lifecycle.project_file_source_delta import workbook_delta


def _book(rows, sheet="Data"):
    book = Workbook()
    tab = book.active
    tab.title = sheet
    for row in rows:
        tab.append(row)
    book.create_sheet("Capture").append(["private"])
    data = BytesIO()
    book.save(data)
    return data.getvalue()


def test_changed_cells_keep_exact_physical_sheet_addresses_and_input_types():
    before = _book([["ID", "Y"], ["01", 0], [True, 4]])
    after = _book([["ID", "Y"], [1, None], [1, 4]])
    assert workbook_delta(before, after) == {
        "Data": {"A2": ("01", 1), "B2": (0, None), "A3": (True, 1)}, "Capture": {}}
    assert workbook_delta(before, before) == {"Data": {}, "Capture": {}}


def test_unplotted_sheet_changes_do_not_rewrite_existing_sheet_coordinates():
    changed = workbook_delta(_book([[1]]), _book([[1]], "Other"))
    assert "Data" not in changed  # coordinator rejects if a plotted input needs it
    assert changed == {"Other": {"A1": (None, 1)}, "Capture": {}}



def test_bound_worksheet_requires_original_dimensions():
    with pytest.raises(ValueError, match="Data.*dimensions"):
        workbook_delta(_book([[1]]), _book([[1], [2]]), bound_sheets={"Data"})
    with pytest.raises(ValueError, match="Data.*absent"):
        workbook_delta(_book([[1]]), _book([[1]], "Other"), bound_sheets={"Data"})
