"""Worksheet-level original/replacement changes, keyed by physical Excel cell."""
from io import BytesIO
from itertools import zip_longest

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


def workbook_delta(original: bytes, replacement: bytes) -> dict[str, dict[str, tuple[object, object]]]:
    books = []
    try:
        for data in (original, replacement):
            books.append(load_workbook(BytesIO(data), read_only=True, data_only=False))
        before, after = books
        if before.sheetnames != after.sheetnames:
            raise ValueError("Workbook sheet names or order changed; rebind explicitly.")
        result = {}
        for name in before.sheetnames:
            changes = {}
            sheets = before[name], after[name]
            for row, pair in enumerate(zip_longest(*(s.iter_rows() for s in sheets), fillvalue=()), 1):
                for col, (a, b) in enumerate(zip_longest(*pair), 1):
                    av, bv = getattr(a, "value", None), getattr(b, "value", None)
                    if av != bv or (av is not None and bv is not None and a.data_type != b.data_type):
                        changes[f"{get_column_letter(col)}{row}"] = (av, bv)
            result[name] = changes
        return result
    finally:
        for book in books:
            book.close()
