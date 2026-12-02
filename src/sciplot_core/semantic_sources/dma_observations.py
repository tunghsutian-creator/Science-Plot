"""Physical DMA thermal pair roles and ordered source observations, not plot choices."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from typing import TYPE_CHECKING

import pandas as pd

from sciplot_core.foundation.text_values import clean_text, token
from .numeric_separators import parse_numeric_cell

if TYPE_CHECKING:
    from .models import CurveSeriesPayload


_STORAGE_MODULUS = re.compile(r"\bstorage[\s_-]*modulus\b|(?<!\w)e['′’](?!\w)", re.IGNORECASE)
_UNSUPPORTED_RESPONSE = re.compile(r"\bloss[\s_-]*modulus\b|(?<!\w)e(?:['′]{2}|″)(?!\w)"
                                   r"|\bstorage[\s_-]*modulus[\s_-]+(?:rate|derivative)\b", re.IGNORECASE)
_TEMPERATURE = {"temperature", "temp", "measuredtemperature", "actualtemperature", "sampletemperature",
                "specimentemperature", "temperaturemeasured", "temperatureactual", "温度", "实测温度", "试样温度"}
_GROUP = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")
_TEMPERATURE_DECLARATION = re.compile(
    r"(?:[°º˚]\s*[a-z]|℃|K|[kcf]|(?:o|deg(?:ree)?s?)\s*c|kelvin|celsius|fahrenheit)"
    r"(?:\s*/\s*(?:s|min|h))?", re.IGNORECASE,
)
_MISSING = {"", "na", "n/a"}


@dataclass(frozen=True)
class DMATemperatureRow:
    row_index: int
    temperature: float | None
    storage_modulus: float | None


@dataclass(frozen=True)
class DMATemperatureMeasurement:
    sample_position: str
    start_row_index: int
    end_row_index: int
    rows: tuple[DMATemperatureRow, ...]


def dma_temperature_unit_declaration(text: str) -> bool:
    return _TEMPERATURE_DECLARATION.fullmatch(text) is not None


def _temperature_quantity(header: str) -> str:
    def strip_declaration(match: re.Match[str]) -> str:
        text = next(value for value in match.groups() if value is not None).strip()
        return "" if dma_temperature_unit_declaration(text) else " " + text + " "

    ordinary = _GROUP.sub(strip_declaration, header).rstrip()
    pieces = ordinary.rsplit(maxsplit=1)
    if len(pieces) == 2 and dma_temperature_unit_declaration(pieces[1]):
        ordinary = pieces[0]
    return token(ordinary)


def dma_temperature_physical_role(header: str) -> str | None:
    """Recognize measured quantity independent of any recorded or declared unit."""
    if _temperature_quantity(header) in _TEMPERATURE:
        return "temperature"
    if _STORAGE_MODULUS.search(header) and not _UNSUPPORTED_RESPONSE.search(header):
        return "storage_modulus"
    return None


def require_dma_temperature_measured_pair(x_header: str, y_header: str) -> None:
    if (dma_temperature_physical_role(x_header) != "temperature"
            or dma_temperature_physical_role(y_header) != "storage_modulus"):
        raise ValueError(
            "DMA E′ needs measured absolute Temperature and Storage Modulus. "
            f"Observed {x_header!r} / {y_header!r}; rates, programmed temperatures "
            "and ambiguous coordinate names are not measured temperature."
        )


def locate_dma_pairs(raw: pd.DataFrame, source: Path) -> tuple[int, list[tuple[int, int]]]:
    """Resolve precisely one original repeated adjacent-pair header row."""
    candidates = []
    for index, cells in enumerate(raw.itertuples(index=False, name=None)):
        headers = [clean_text(value) for value in cells]
        responses = [y for y, header in enumerate(headers) if _STORAGE_MODULUS.search(header)]
        pairs = [(y - 1, y) for y in responses if y > 0
                 and (dma_temperature_physical_role(headers[y - 1]) == "temperature"
                      or "temperature" in token(headers[y - 1]) or "温度" in headers[y - 1])]
        if pairs:
            candidates.append((index, pairs, headers, len(responses)))
    if len(candidates) != 1:
        detail = "Multiple competing DMA header rows" if candidates else "Could not find temperature/storage-modulus pairs"
        raise ValueError(f"{detail} in {source}; select one exact original DMA table.")
    index, pairs, headers, responses = candidates[0]
    if len(pairs) != responses:
        raise ValueError(f"Unmatched storage-modulus columns in {source}; choose one exact measured pair per sample.")
    for x, y in pairs:
        require_dma_temperature_measured_pair(headers[x], headers[y])
    return index, pairs


def storage_modulus_sample_header(header: str) -> str:
    return _STORAGE_MODULUS.sub("", header)


def collect_dma_rows(raw: pd.DataFrame, source: Path, *, header: int, x: int,
                     y: int) -> tuple[DMATemperatureMeasurement, dict[str, int]]:
    """Project exact original positions; count padding independently of gaps."""
    candidates = []
    finite, nonfinite, partial, empty = 0, 0, 0, 0
    first = last = None
    for index, (x_cell, y_cell) in enumerate(raw.iloc[header + 1:, [x, y]].itertuples(index=False, name=None), header + 1):
        cells = clean_text(x_cell), clean_text(y_cell)
        x_value, y_value = parse_numeric_cell(x_cell), parse_numeric_cell(y_cell)
        if not any(cells):
            empty += 1
        elif any(value is not None and not math.isfinite(value) for value in (x_value, y_value)):
            nonfinite += 1
        elif x_value is None or y_value is None:
            partial += 1
        else:
            finite += 1
        if x_value is not None or y_value is not None or any(cell.casefold() in _MISSING - {""} for cell in cells):
            first, last = (index if first is None else first), index + 1
        candidates.append((DMATemperatureRow(index, x_value, y_value), cells))
    if nonfinite:
        raise ValueError(f"DMA temperature pair at columns {x + 1}/{y + 1} in {source} contains nonfinite values.")
    if not finite or first is None or last is None:
        raise ValueError(f"No finite DMA temperature pair at columns {x + 1}/{y + 1} in {source}.")
    selected = []
    for row, cells in candidates[first - header - 1:last - header - 1]:
        if any(value is None and cell.casefold() not in _MISSING
               for value, cell in zip((row.temperature, row.storage_modulus), cells, strict=True)):
            raise ValueError(f"Unrecognized DMA measurement cell in {source}, physical row {row.row_index + 1}.")
        selected.append(row)
    measurement = DMATemperatureMeasurement(f"dma-temperature:{header}:{x}:{y}", first, last, tuple(selected))
    return measurement, {
        "excluded_empty_pair_count": empty,
        "excluded_partial_or_nonnumeric_pair_count": partial,
        "excluded_nonfinite_pair_count": nonfinite,
        "occupied_row_count": len(selected),
        "missing_coordinate_row_count": len(selected) - finite,
        "trailing_padding_row_count": sum(not any(cells) for _, cells in candidates[last - header - 1:]),
    }


def dma_temperature_display_rows(series: CurveSeriesPayload) -> tuple[tuple[float | None, float | None], ...]:
    """Legacy named recipe float convention on exact ordered positions, including gaps."""
    facts, measurement = series.diagnostics, series.dma_temperature_measurement
    if facts is None or measurement is None:
        raise ValueError("DMA display needs the original physical pair and its exact units.")
    return project_dma_rows(measurement, float(facts["source_x_to_display_factor"]),
                            float(facts["source_x_to_display_offset"]), float(facts["source_to_display_factor"]))


def project_dma_rows(measurement: DMATemperatureMeasurement, x_factor: float, x_offset: float,
                     y_factor: float) -> tuple[tuple[float | None, float | None], ...]:
    return tuple((None if row.temperature is None else row.temperature * x_factor + x_offset,
                  None if row.storage_modulus is None else row.storage_modulus * y_factor)
                 for row in measurement.rows)
