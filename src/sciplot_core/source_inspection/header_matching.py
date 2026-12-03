"""Find semantic header roles in loosely structured source tables."""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from sciplot_core.semantic_sources.paired_curve_table_metadata import header_quantity_text
from sciplot_core.source_tables import (
    canonicalize_token,
    normalize_label,
    normalize_unit,
)
from sciplot_core.source_tables.parsing import normalize_cell as cell_text


def cell_token(value: Any) -> str:
    return canonicalize_token(cell_text(value))


def looks_numeric(value: Any) -> bool:
    text = cell_text(value)
    if not text:
        return False
    try:
        float(text)
    except ValueError:
        return False
    return True


def token_matches(token: str, accepted: set[str]) -> bool:
    if not token:
        return False
    return token in accepted or any(part and part in token for part in accepted)


def header_row_with(
    raw: pd.DataFrame,
    required: tuple[set[str], ...],
    *,
    limit: int = 12,
) -> int | None:
    for row_index in range(min(limit, raw.shape[0])):
        tokens = [cell_token(value) for value in raw.iloc[row_index].tolist()]
        if all(
            any(token_matches(token, accepted) for token in tokens)
            for accepted in required
        ):
            return row_index
    return None


def columns_matching(
    raw: pd.DataFrame,
    header_row: int,
    accepted: set[str],
) -> list[int]:
    return [
        column
        for column, value in enumerate(raw.iloc[header_row].tolist())
        if token_matches(cell_token(value), accepted)
    ]


def label_and_unit(raw_label: object) -> tuple[str, str]:
    label = cell_text(raw_label)
    unit = ""
    match = re.search(
        r"^(?P<label>.+?)\s*[\(\[](?P<unit>.+?)[\)\]]\s*$",
        label,
    )
    if match is not None:
        label = match.group("label")
        unit = match.group("unit")
    elif "_" in label:
        left, right = label.split("_", 1)
        if left and right:
            label = left
            unit = right
    return normalize_label(label, unit=unit), normalize_unit(unit)


def dedupe_labels(labels: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for label in labels:
        cleaned = normalize_label(label) or label
        token = canonicalize_token(cleaned)
        if cleaned and token not in seen:
            seen.add(token)
            result.append(cleaned)
    return tuple(result)


__all__ = [
    "cell_text",
    "cell_token",
    "columns_matching",
    "dedupe_labels",
    "header_row_with",
    "label_and_unit",
    "looks_numeric",
    "token_matches",
]


_QUANTITIES = {
    'time': {'time', 't', '时间'},
    'temperature': {'temperature', 'temp', 'ts', 'tr', '温度'},
    'charge': {'charge', 'electric charge', 'electrical charge', '电荷'},
    'derivative_mass': {'derivative mass', 'dtg'},
    'mass': {'mass', 'weight', '质量', '重量'},
    'wavelength': {'wavelength', '波长'},
    'wavenumber': {'wavenumber', 'wave number', '波数'},
    'absorbance': {'absorbance', '吸光度'},
    'transmittance': {'transmittance', '透过率'},
    'heat_flow': {'heat flow', 'heatflow', '热流'},
    'angular_frequency': {'angular frequency', 'angularfrequency', 'frequency', 'omega', 'ω'},
    'storage_modulus': {'storage modulus', 'storagemodulus', "g'", 'g′'},
    'loss_modulus': {'loss modulus', 'lossmodulus', 'g"', 'g″'},
    'loss_factor': {'loss factor', 'lossfactor', 'tan delta', 'tan δ'},
    'complex_viscosity': {'complex viscosity', 'complexviscosity', '|η*|', '|eta*|'},
    'imaginary_complex_viscosity': {'im(complex viscosity)', 'imaginary complex viscosity'},
    'real_complex_viscosity': {'re(complex viscosity)', 'real complex viscosity'},
}


def quantity(header: str) -> str | None:
    # A component's parentheses are part of its quantity, not a unit suffix.
    from sciplot_core.semantic_sources.rheology_frequency_metrics import is_rheology_component_header, is_rheology_magnitude_header

    token = header_quantity_text(header).replace('_', ' ').strip().casefold()
    if is_rheology_component_header(header):
        return next((name for name, aliases in _QUANTITIES.items() if token in aliases), 'rheology_component')
    if is_rheology_magnitude_header(header, metric='complex_viscosity'):
        return 'complex_viscosity'
    return next((name for name, aliases in _QUANTITIES.items() if token in aliases), None)


def shared_response_headers(headers: list[str]) -> tuple[int, dict[int, tuple[str, str]]] | None:
    """One literal X and distinct, named measured series of the same quantity."""
    present = {index: header_quantity_text(header).strip() for index, header in enumerate(headers) if header}
    independent = {"temperature", "time", "angular_frequency", "wavelength", "wavenumber"}
    axes = [index for index, header in present.items() if quantity(header) in independent]
    if len(axes) != 1 or len(present) < 3:
        return None
    x, = axes
    responses = {}
    for index, header in present.items():
        if index == x:
            continue
        stem, space, label = header.rpartition(" ")
        observed = {"crystallinity": "crystallinity", "结晶度": "crystallinity"}.get(stem.casefold()) or quantity(stem)
        if (not space or not label or observed is None or observed in independent
                or looks_numeric(label)):
            return None
        responses[index] = (observed, label)
    if len({item[0] for item in responses.values()}) != 1 or len({item[1] for item in responses.values()}) != len(responses):
        return None
    return x, responses


def shared_response_stripe(frame: pd.DataFrame, row: int, x: int,
                            responses: dict[int, tuple[str, str]]) -> dict[str, Any] | None:
    """Corroborate each literal Y name independently, not by row shape."""
    if cell_text(frame.iat[row, x]).casefold() not in {"", "run"}:
        return None
    if any(cell_text(frame.iat[row, index]) != label for index, (_, label) in responses.items()):
        return None
    return {"row_index": row, "x_column_id": f"column:{x}", "response_quantity": next(iter(responses.values()))[0],
            "labels": {f"column:{index}": label for index, (_, label) in responses.items()}}


def empty_shared_spacers(frame: pd.DataFrame, columns: set[int], start: int, end: int) -> bool:
    """Only a physically empty intervening column can be a layout spacer."""
    return all(not cell_text(value) for column in range(min(columns), max(columns) + 1) if column not in columns
               for value in frame.iloc[start:end, column])


def verified_shared_response_axis(frame: pd.DataFrame, selection: dict[str, Any]) -> str | None:
    """Recheck the structural X cell from the exact original selected table."""
    rows = selection["header_rows"]
    sample = selection.get("sample_row")
    if len(rows) != 1 or sample is None or max(sample, selection.get("unit_row", sample)) + 1 != selection["data_start_row"]:
        return None
    headers = [cell_text(value) for value in frame.iloc[rows[0]]]
    shared = shared_response_headers(headers)
    if shared is None or not empty_shared_spacers(frame, {shared[0], *shared[1]}, rows[0], selection["data_end_row"]):
        return None
    stripe = shared_response_stripe(frame, sample, *shared)
    return stripe["x_column_id"] if stripe else None
