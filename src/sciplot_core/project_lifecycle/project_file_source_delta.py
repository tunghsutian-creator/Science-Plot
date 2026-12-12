"""Worksheet-level original/replacement changes, keyed by physical Excel cell."""
from collections.abc import Collection, Iterable, Iterator, Sequence
from io import BytesIO
from itertools import zip_longest
from typing import Protocol

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


def workbook_delta(original: bytes, replacement: bytes, *, bound_sheets: Collection[str] = ()
                   ) -> dict[str, dict[str, tuple[object, object]]]:
    books = []
    try:
        for data in (original, replacement):
            books.append(load_workbook(BytesIO(data), read_only=True, data_only=False))
        before, after = books
        for name in bound_sheets:
            if name not in before.sheetnames or name not in after.sheetnames:
                raise ValueError(f"The bound worksheet {name!r} is absent; rebind explicitly.")
            shapes = [(book[name].max_row, book[name].max_column) for book in (before, after)]
            if shapes[0] != shapes[1]:
                raise ValueError(f"The bound worksheet {name!r} changed its physical dimensions; rebind explicitly.")
        result = {}
        # Existing exact bindings determine whether a missing tab is a blocker.
        # A newly captured, unplotted tab is allowed, but nothing exposes its values.
        for name in after.sheetnames:
            before_rows = before[name].iter_rows() if name in before.sheetnames else ()
            result[name] = {f"{get_column_letter(col)}{row}": values
                            for row, col, values in _changed_cells(before_rows, after[name].iter_rows())}
        return result
    finally:
        for book in books:
            book.close()


class _MeasuredCell(Protocol):
    @property
    def value(self) -> object: ...

    @property
    def data_type(self) -> str: ...


def _changed_cells(before: Iterable[Sequence[_MeasuredCell]], after: Iterable[Sequence[_MeasuredCell]],
                   ) -> Iterator[tuple[int, int, tuple[object, object]]]:
    for row, (left, right) in enumerate(zip_longest(before, after, fillvalue=()), 1):
        for col, (a, b) in enumerate(zip_longest(left, right), 1):
            av, bv = (a.value if a is not None else None), (b.value if b is not None else None)
            if av != bv or (a is not None and b is not None and av is not None and bv is not None
                            and a.data_type != b.data_type):
                yield row, col, (av, bv)


def same_measured_worksheet(original: bytes, original_sheet: str, incoming: bytes, incoming_sheet: str) -> bool:
    """Compare literal physical sheet cells, independent of container and selected ranges."""
    before = load_workbook(BytesIO(original), read_only=True, data_only=False)
    try:
        after = load_workbook(BytesIO(incoming), read_only=True, data_only=False)
        try:
            if original_sheet not in before.sheetnames or incoming_sheet not in after.sheetnames:
                raise ValueError("An exact bound worksheet is missing.")
            return next(_changed_cells(before[original_sheet].iter_rows(), after[incoming_sheet].iter_rows()), None) is None
        finally:
            after.close()
    finally:
        before.close()
