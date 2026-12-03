"""Read byte-bound table candidates without choosing a scientific view or transform.

Candidates are observations, not a second persisted scientific plan. Existing
source bindings confirm them and retain original headers, units and row indices.
"""
from __future__ import annotations

import math
from itertools import chain
from pathlib import Path
from typing import Any

import pandas as pd

from sciplot_core.data_mapping.original_tables import (
    read_original_table, source_table_catalog, source_table_snapshot, table_position,
)
from sciplot_core.data_mapping.raw_tables import _original_text
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.semantic_sources.numeric_separators import (
    column_decimal_comma, numeric_cell_syntax, parse_numeric_cell,
)
from sciplot_core.semantic_sources.paired_curve_table_metadata import explicit_header_unit, header_quantity_text, looks_like_unit
from sciplot_core.source_inspection.header_matching import cell_text, quantity as _quantity
from sciplot_core.source_inspection.header_matching import empty_shared_spacers, shared_response_headers, shared_response_stripe
from sciplot_core.source_inspection.input_errors import SourceInputError, require_source_file
from sciplot_core.source_tables.read_session import with_table_reads


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None



def observed_finite_column(
    frame: pd.DataFrame, index: int, start: int, end: int, *, comma_numbers: bool = False,
    decimal_comma: bool | None = None,
) -> list[float | None]:
    """Read one original ordinary-XY column by the Managed decimal convention."""
    values = frame.iloc[start:end, index]
    if not comma_numbers or not any(isinstance(value, str) and "," in value for value in values):
        return [_finite(value) for value in values]
    if decimal_comma is None:
        decimal_comma, _ = column_decimal_comma(frame, rows=range(start, end), column=index)
    return [
        _finite(parse_numeric_cell(value, decimal_comma=decimal_comma))
        if isinstance(value, str) and "," in value and numeric_cell_syntax(value) == "numeric_candidate"
        else _finite(value)
        for value in values
    ]


def _unit(value: Any) -> str:
    text = cell_text(value)
    unwrapped = text.strip('[]')
    return text if text and _finite(text) is None and looks_like_unit(unwrapped) else ''


def _sample_row(frame: pd.DataFrame, row: int, headers: list[str], *, comma_numbers: bool) -> bool:
    values = [cell_text(frame.iat[row, index]) for index, header in enumerate(headers) if header]
    # Repeated literal sample cells distinguish this metadata row from a note.
    return bool(values) and all(
        value and _finite(value) is None
        and not (comma_numbers and "," in value and numeric_cell_syntax(value) == "numeric_candidate")
        for value in values
    ) and len(set(values)) < len(values)


def _header_candidate(frame: pd.DataFrame, *, gpc: bool = False,
                      comma_numbers: bool = False) -> tuple[int, int | None, int | None] | None:
    for row in range(min(32, len(frame))):
        headers = [cell_text(value) for value in frame.iloc[row]]
        if sum(bool(header) and _finite(header) is None for header in headers) < 2:
            continue
        inline = sum(bool(explicit_header_unit(header)) for header in headers)
        # The registered GPC distribution is dimensionless. Identify the
        # original partial unit row without filling its blank response cell.
        if (gpc and [header.casefold() for header in headers] == ['molar mass', 'dw/dlogm']
                and row + 1 < len(frame)
                and [cell_text(value) for value in frame.iloc[row + 1]] == ['g/mol', '']):
            return row, row + 1, None
        for offset in (1, 2):
            if row + offset >= len(frame):
                break
            middle = row + 1 if offset == 2 and any(cell_text(value) for value in frame.iloc[row + 1]) else None
            if middle is not None and not _sample_row(frame, middle, headers, comma_numbers=comma_numbers):
                continue
            adjacent = (sum(bool(_unit(value)) for value in frame.iloc[row + offset]) if row + offset < len(frame) else 0)
            if adjacent >= 2:
                return row, row + offset, middle
        if inline >= 2:
            return row, None, None
        # A named table can expose missing units for an explicit declaration;
        # unit absence is a scientific question, not a file-reading failure.
        if row + 1 < len(frame) and sum(
            _finite(value) is not None or (
                comma_numbers and "," in str(value) and numeric_cell_syntax(value) == "numeric_candidate"
            ) for value in frame.iloc[row + 1]
        ) >= 2:
            return row, None, None
    return None


def _column(frame: pd.DataFrame, index: int, header: int, unit_row: int | None, start: int, *,
            comma_numbers: bool = False) -> dict[str, Any]:
    label = cell_text(frame.iat[header, index])
    unit = cell_text(frame.iat[unit_row, index]) if unit_row is not None else explicit_header_unit(label)
    quantity = _quantity(label)
    separator_error = None
    try:
        values = observed_finite_column(frame, index, start, len(frame), comma_numbers=comma_numbers)
    except ValueError as exc:
        # Discovery does not choose a column. A valid neighboring channel
        # remains selectable, while this column makes no finite-value claim.
        values = []
        separator_error = str(exc)
    indices = [row for row, value in enumerate(values, start=start) if value is not None]
    return {'column_id': f'column:{index}', 'column_index': index, 'header': label, 'unit': unit,
            'quantity': quantity, 'quantity_candidates': [quantity] if quantity else [],
            'evidence': [{'row_index': row, 'column_index': index, 'text': _original_text(frame.iat[row, index])}
                         for row in [header, *([unit_row] if unit_row is not None else [])]],
            'numeric': {'point_count': len(indices), 'first_row': min(indices) if indices else None,
                        'data_end_row': max(indices) + 1 if indices else None,
                        **({'separator_error': separator_error} if separator_error else {})}}


def _segments(values: list[float | None], start: int) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    first: int | None = None
    previous: float | None = None
    for row, value in enumerate(chain(values, (None,)), start=start):
        if first is not None and (value is None or (previous is not None and value < previous)):
            segments.append({'data_start_row': first, 'data_end_row': row, 'point_count': row - first,
                             'time_start': values[first - start], 'time_end': previous})
            first = None
        if value is not None and first is None:
            first = row
        previous = value
    return segments


def acquisition_time_regions(frame: pd.DataFrame, time: int, start: int, end: int, *,
                             comma_numbers: bool = False, decimal_comma: bool | None = None) -> tuple[list[dict[str, Any]], list[dict[str, int]]]:
    """Partition the complete body only at adjacent measured time resets.

    Missing coordinates break a finite display run, not the measurement domain.
    A decrease across a gap only bounds an unresolved reset; it cannot locate
    which missing observation belongs to an acquisition stage.
    """
    boundaries = [start]
    unresolved = []
    previous: tuple[int, float] | None = None
    values = observed_finite_column(frame, time, start, end, comma_numbers=comma_numbers, decimal_comma=decimal_comma)
    for row, value in enumerate(values, start=start):
        if value is None:
            continue
        if previous is not None and value < previous[1]:
            if previous[0] == row - 1:
                boundaries.append(row)
            else:
                unresolved.append({'previous_time_row': previous[0], 'next_time_row': row})
        previous = row, value
    regions = [{'data_start_row': first, 'data_end_row': last, 'point_count': last - first,
                'time_start': values[first - start], 'time_end': values[last - 1 - start]}
               for first, last in zip(boundaries, [*boundaries[1:], end], strict=True)]
    return regions, unresolved


def _blocks(frame: pd.DataFrame, columns: list[dict[str, Any]], start: int, end: int,
            sample_row: int | None = None, *, comma_numbers: bool = False,
            shared_span: bool = False) -> list[dict[str, Any]]:
    groups: list[list[dict[str, Any]]] = []
    for column in columns:
        if not column['header']:
            continue
        previous = groups[-1][-1]['column_index'] if groups else -2
        changed_sample = (sample_row is not None and groups
                          and cell_text(frame.iat[sample_row, column['column_index']]) != cell_text(frame.iat[sample_row, previous]))
        if not groups or (not shared_span and column['column_index'] != previous + 1) or changed_sample:
            groups.append([])
        groups[-1].append(column)
    blocks = []
    for position, group in enumerate(groups):
        times = [column for column in group if column['quantity'] == 'time']
        temperatures = [column['column_id'] for column in group if column['quantity'] == 'temperature']
        responses = [column['column_id'] for column in group if column['quantity'] not in {'time', 'temperature'}
                     and column['unit']]
        time = times[0] if len(times) == 1 else None
        segments = []
        if time is not None and not time["numeric"].get("separator_error"):
            values = observed_finite_column(frame, time["column_index"], start, end, comma_numbers=comma_numbers)
            segments = _segments(values, start)
        block = {'block_id': f'block:{position}', 'order': position,
                       'column_indices': [column['column_index'] for column in group],
                       'data_start_row': start, 'data_end_row': end, 'point_count': end - start,
                       'time_column': time['column_id'] if time else None,
                       'time_columns': [column['column_id'] for column in times],
                       'temperature_columns': temperatures, 'response_columns': responses,
                       'segments': segments}
        if sample_row is not None:
            block['sample'] = cell_text(frame.iat[sample_row, group[0]['column_index']])
            block['label'] = block['sample']
        blocks.append(block)
    return blocks


def _candidate(frame: pd.DataFrame, sheet: str | None, position: int, *, source: Path, rule_id: str | None = None) -> dict[str, Any] | None:
    comma_numbers = rule_id in {None, "ordinary_xy"} and source.suffix.casefold() in {".csv", ".tsv"}
    header = _header_candidate(frame, gpc=rule_id == "gpc_sec_chromatogram", comma_numbers=comma_numbers)
    if header is None:
        return None
    header_row, unit_row, sample_row = header
    headers = [cell_text(value) for value in frame.iloc[header_row]]
    shared_headers = shared_response_headers(headers) if rule_id in {None, "ordinary_xy"} else None
    start = max(value for value in (header_row, unit_row, sample_row) if value is not None) + 1
    shared = None
    if shared_headers is not None and unit_row is not None:
        stripe_row = sample_row if sample_row is not None else start
        measured_start = max(stripe_row, unit_row) + 1
        if measured_start < len(frame):
            x, responses = shared_headers

            def starts_finite(index: int) -> bool:
                return observed_finite_column(frame, index, measured_start, measured_start + 1,
                                              comma_numbers=comma_numbers)[0] is not None

            if starts_finite(x) and all(not cell_text(frame.iat[measured_start, index]) or starts_finite(index)
                                       for index in responses):
                shared = shared_response_stripe(frame, stripe_row, x, responses)
        sample_row = stripe_row if shared is not None else None
        if shared is not None:
            start = measured_start
    # Legacy paired metadata remains distinct from a shared-X response stripe.
    if shared_headers is None and sample_row is None and start < len(frame) and _sample_row(
            frame, start, headers, comma_numbers=comma_numbers):
        sample_row = start
        start += 1
    if start >= len(frame):
        return None
    members = [index for index, value in enumerate(frame.iloc[header_row]) if cell_text(value)]
    records = [row for row in range(start, len(frame))
               if any(_original_text(frame.iat[row, column]).strip() for column in members)]
    if not records:
        return None
    start, end = records[0], records[-1] + 1
    gaps = set(range(start, end)) - set(records)
    if gaps:
        raise SourceInputError("semantic_table_region_ambiguous",
            "The original named table has disconnected record regions; empty rows cannot authorize a join or deletion.",
            repair={"action": "inspect_original_table", "source": str(source), "sheet": sheet,
                    "row_index": min(gaps), "message": "Preserve the original cells and confirm an exact original region before creation."})
    columns = [_column(frame.iloc[:end], index, header_row, unit_row, start, comma_numbers=comma_numbers)
               for index in range(frame.shape[1])]
    if shared is not None and shared_headers is not None:
        if not empty_shared_spacers(frame, {shared_headers[0], *shared_headers[1]}, header_row, end):
            raise SourceInputError("semantic_shared_axis_spacer_not_empty",
                                   "An untitled column between the named curves is not blank. Confirm its physical role before binding one shared axis.",
                                   repair={"action": "inspect_original_table", "source": str(source), "sheet": sheet})
        if any(not columns[index]["numeric"]["point_count"] for index in shared_headers[1]):
            raise SourceInputError("semantic_shared_response_empty",
                                   "A named response has no finite observations in the selected original range.",
                                   repair={"action": "inspect_original_table", "source": str(source), "sheet": sheet})
    blocks = _blocks(frame, columns, start, end, None if shared is not None else sample_row,
                     comma_numbers=comma_numbers, shared_span=shared is not None)
    if not blocks:
        return None
    selection = {'sheet': sheet, 'header_rows': [header_row], 'data_start_row': start, 'data_end_row': end}
    if unit_row is not None:
        selection['unit_row'] = unit_row
    if sample_row is not None:
        selection['sample_row'] = sample_row
    for block in blocks:
        block['columns'] = [column for column in columns if column['column_index'] in block['column_indices']]
        block['table_selection'] = dict(selection)
        block['source_interval'] = None
    ambiguities = []
    for block in blocks:
        if len(block['temperature_columns']) > 1:
            ambiguities.append({'code': 'temperature_role', 'block_id': block['block_id'],
                                'column_ids': block['temperature_columns'],
                                'message': 'Select the measured/program/reference temperature role from original headers; do not infer it by position.'})
        if len(block['time_columns']) > 1:
            ambiguities.append({'code': 'time_role', 'block_id': block['block_id'], 'column_ids': block['time_columns']})
        for identifier in block['response_columns']:
            column = next(item for item in columns if item['column_id'] == identifier)
            if column['quantity'] is None:
                ambiguities.append({'code': 'quantity_unconfirmed', 'block_id': block['block_id'],
                                    'column_ids': [identifier], 'header': column['header'], 'unit': column['unit'],
                                    'message': 'A unit alone does not identify a measured quantity; bind it to explicit scientific intent or source evidence.'})
    return {'candidate_id': f'table:{position}', 'sheet': sheet, 'table_selection': selection,
            'columns': columns, 'blocks': blocks, 'ambiguities': ambiguities,
            **({"shared_response_stripe": shared} if shared is not None else
               {'format': 'sample_column_blocks'} if sample_row is not None else {})}


def _bound_ftir_spectra(frame: pd.DataFrame, blocks: list[dict[str, Any]], response: str) -> None:
    """Use the observed frame to bound complete pairs without truncating data."""
    for block in blocks:
        coordinate_columns = [[column for column in block["columns"] if column["quantity"] == quantity]
                              for quantity in ("wavenumber", response)]
        if any(len(columns) != 1 for columns in coordinate_columns):
            continue
        x, y = (columns[0]["numeric"] for columns in coordinate_columns)
        start, table_end = block["data_start_row"], block["data_end_row"]
        end = x["data_end_row"]
        if not (end is not None and start + 2 <= end < table_end
                and x["first_row"] == y["first_row"] == start and y["data_end_row"] == end
                and x["point_count"] == y["point_count"] == end - start):
            continue
        # NaN, nonfinite placeholders and notes are not empty original cells.
        if any(_original_text(value) for row in frame.iloc[end:table_end, block["column_indices"]].itertuples(index=False, name=None)
               for value in row):
            continue
        block.update(data_end_row=end, point_count=end - start)
        block["table_selection"]["data_end_row"] = end


@with_table_reads
def inspect_semantic_tables(path: str | Path, *, rule_id: str | None = None,
                            sheets: list[str | None] | None = None,
                            ftir_response: str | None = None,
                            read_path: Path | None = None) -> dict[str, Any]:
    """Expose original columns and stage candidates for the existing task owner.

    Caller context can select an existing table grammar, not an X axis or a
    scientific identity. For ordinary delimited data, numeric comma tokens
    are not sample labels. Opted-in FTIR block selection bounds each complete
    spectrum in this same frame.
    """
    source = Path(path) if read_path is not None else Path(path).expanduser().resolve()
    actual = read_path if read_path is not None else source
    require_source_file(actual)
    digest = file_sha256(actual)
    # FTIR block selection binds one CSV or TSV; its single frame also owns
    # sample extents, so a separate preview snapshot is unnecessary.
    exact_ftir_table = ftir_response is not None and sheets is None and source.suffix.casefold() in {".csv", ".tsv"}
    snapshot = (source_table_catalog(source, expected_sha256=digest, read_path=read_path) if exact_ftir_table else
                source_table_snapshot(source, rule_id=rule_id, sheets=sheets, read_path=read_path))
    if snapshot is None:
        return {'kind': 'sciplot_semantic_table_evidence', 'version': 1, 'source': str(source),
                'sha256': digest, 'candidates': [], 'scientific_identity': {'confirmed': False, 'rule_candidates': []}}
    candidates = []
    for index, table in enumerate(snapshot['tables']):
        position = table_position(table, index)
        if not table.get('row_count', True):
            continue
        try:
            frame = read_original_table(source, table['sheet'], digest, read_path=read_path)
        except pd.errors.EmptyDataError:
            continue
        if rule_id == "dma_temperature_sweep":
            from sciplot_core.source_inspection.dma_temperature_evidence import dma_temperature_candidate

            candidate = dma_temperature_candidate(frame, source=source, sheet=table["sheet"],
                                                  position=position, read_column=_column)
        else:
            from sciplot_core.source_inspection.rheology_evidence import instrument_candidate

            candidate = instrument_candidate(frame, sheet=table['sheet'], position=position, source=source,
                column_reader=_column)
            if candidate is None:
                candidate = _candidate(frame, table['sheet'], position, source=source, rule_id=rule_id)
        if candidate is not None:
            if exact_ftir_table and ftir_response is not None and candidate.get('format') == 'sample_column_blocks':
                _bound_ftir_spectra(frame, candidate['blocks'], ftir_response)
            candidates.append(candidate)
    if file_sha256(actual) != digest:
        raise ValueError('Source bytes changed while gathering semantic evidence.')
    # Only explicit mass and temperature identities suggest a thermal mass view.
    # The caller still chooses experiment identity and view independently.
    rules = ['tga_curve'] if any({'mass', 'temperature'} <= {column['quantity'] for column in item['columns']}
                                for item in candidates) else []
    return {'kind': 'sciplot_semantic_table_evidence', 'version': 1, 'source': str(source), 'sha256': digest,
            'candidates': candidates, 'scientific_identity': {'confirmed': False, 'rule_candidates': rules,
                'requested_rule_id': rule_id, 'basis': 'literal original quantity headers; units do not prove identity'}}
