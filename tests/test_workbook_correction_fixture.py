from statistics import stdev

import pytest
from openpyxl import load_workbook

from workbook_correction_fixture import write_workbook


@pytest.mark.parametrize("samples", [2, 8])
def test_correction_witnesses_keep_native_physical_rows(tmp_path, samples):
    books = [load_workbook(write_workbook(tmp_path/f"v{i}.xlsx", samples, corrected=i))
             for i in (0, 1)]
    before, after = books
    changes = {(s, c.coordinate) for s in before.sheetnames for row in before[s] for c in row
               if c.value != after[s][c.coordinate].value}
    assert changes == {("Runs","B3"), ("Runs","C3"), ("Repeat","B2"),
                       ("DMA","B4"), ("IR","B5"), ("Witness","B1")}
    values = [after["Repeat"][f"B{i}"].value for i in (2,3,4)]
    assert len(values) == 3 and sum(values)/3 == pytest.approx(46/3)
    assert stdev(values) == pytest.approx((52/3)**0.5)
    assert after["DMA"]["A4"].value - 273.15 == pytest.approx(2)
    assert after["DMA"]["B4"].value / 1000 == pytest.approx(.9)
    if samples == 8:
        assert sum(1 for sheet in ("DMA","IR") for row in after[sheet] for cell in row
                   if isinstance(cell.value, (int, float))) > 4000
    for book in books:
        book.close()
