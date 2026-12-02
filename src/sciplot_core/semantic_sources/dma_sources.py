"""Read and unit-normalize DMA temperature sweep series."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import pandas as pd

from sciplot_core.dma_temperature_contract import (
    DMA_TEMPERATURE_CANONICAL_MODULUS_UNIT,
    DMA_TEMPERATURE_CANONICAL_TEMPERATURE_UNIT,
    DMA_TEMPERATURE_CANONICAL_TO_DISPLAY_FACTOR,
    DMA_TEMPERATURE_DISPLAY_MODULUS_UNIT,
    DMA_TEMPERATURE_MODULUS_TO_PA,
)
from sciplot_core.foundation.text_values import (
    clean_text as _clean_text,
)

from sciplot_core.source_tables import (
    read_raw_table,
)

from sciplot_core.semantic_sources.dma_observations import (
    collect_dma_rows,
    dma_temperature_display_rows as dma_temperature_display_rows,
    dma_temperature_physical_role as dma_temperature_physical_role,
    dma_temperature_unit_declaration,
    locate_dma_pairs,
    project_dma_rows,
    require_dma_temperature_measured_pair as require_dma_temperature_measured_pair,
    storage_modulus_sample_header,
)
from sciplot_core.semantic_sources.paired_curve_table_metadata import looks_like_unit
from sciplot_core.semantic_sources.models import (
    CurveSeriesPayload,
)

from sciplot_core.semantic_sources.table_scanning import (
    _float,
)

from sciplot_core.semantic_sources.rheology_sweep_sources import (
    _sweep_source_files,
)


def _dma_modulus_unit(
    value: object,
    exact: bool = False,
) -> tuple[str, float] | None:
    for candidate in _dma_unit_candidates(value, exact=exact):
        unit = candidate.strip(" []()")
        if unit in DMA_TEMPERATURE_MODULUS_TO_PA:
            return unit, DMA_TEMPERATURE_MODULUS_TO_PA[unit]
    return None


_DMA_CANONICAL_MODULUS_UNIT = DMA_TEMPERATURE_CANONICAL_MODULUS_UNIT


_DMA_DISPLAY_MODULUS_UNIT = DMA_TEMPERATURE_DISPLAY_MODULUS_UNIT


_DMA_CANONICAL_TO_DISPLAY_FACTOR = DMA_TEMPERATURE_CANONICAL_TO_DISPLAY_FACTOR


_DMA_CANONICAL_TEMPERATURE_UNIT = DMA_TEMPERATURE_CANONICAL_TEMPERATURE_UNIT


def _dma_unit_candidates(value: object, *, exact: bool) -> tuple[str, ...]:
    text = _clean_text(value)
    if exact:
        return (text,)
    bracketed = tuple(
        _clean_text(candidate)
        for candidate in re.findall(r"[\[(]\s*([^\])]+?)\s*[\])]", text)
        if _clean_text(candidate)
    )
    # Unbracketed headers may end in a standalone unit (for example,
    # ``Temperature °C``).  Restrict that compatibility path to the complete
    # trailing token so rate labels such as ``K/min`` and ``MPa/min`` cannot
    # be mistaken for temperature or modulus units.
    trailing = text.rsplit(maxsplit=1)[-1] if text else ""
    if bracketed:
        return (*bracketed, trailing) if dma_temperature_unit_declaration(trailing) else bracketed
    return (trailing,)


def _dma_temperature_unit(
    value: object,
    exact: bool = False,
) -> tuple[str, float, float, str] | None:
    celsius_pattern = (
        r"^\s*[\[(]?\s*(?:(?:°|o)\s*|deg(?:ree)?s?\s*)?c"
        r"\s*[\])]?\s*$"
    )
    kelvin_pattern = r"^\s*[\[(]?\s*k\s*[\])]?\s*$"
    for raw_candidate in _dma_unit_candidates(value, exact=exact):
        candidate = (
            raw_candidate.replace("℃", "°C")
            .replace("º", "°")
            .replace("˚", "°")
            .replace("K", "K")
        )
        folded = candidate.casefold().strip(" []()")
        if folded == "celsius" or re.fullmatch(
            celsius_pattern,
            candidate,
            flags=re.IGNORECASE,
        ):
            return "°C", 1.0, 0.0, "identity_celsius"
        if folded == "kelvin" or re.fullmatch(
            kelvin_pattern,
            candidate,
            flags=re.IGNORECASE,
        ):
            return "K", 1.0, -273.15, "kelvin_to_celsius"
    return None


def _dma_explicit_unknown_unit(value: object, *, quantity: str) -> str | None:
    text = _clean_text(value)
    candidates = re.findall(r"[\[(]\s*([^\])]+?)\s*[\])]", text)
    for candidate in candidates:
        cleaned = _clean_text(candidate)
        if quantity == "temperature" and cleaned.casefold() in {"actual", "measured"}:
            continue
        if cleaned and _float(cleaned) is None:
            return cleaned
    return None


_DmaUnit = TypeVar("_DmaUnit")


def _dma_unit_evidence(
    raw: pd.DataFrame,
    *,
    source: Path,
    header_index: int,
    column: int,
    peer_column: int,
    match: Callable[[object, bool], _DmaUnit | None],
    quantity: str,
    expected: str,
) -> tuple[_DmaUnit, str, int, str]:
    header = _clean_text(raw.iat[header_index, column])
    header_units = _dma_unit_candidates(header, exact=False)
    if quantity == "temperature":
        unsupported = next((candidate for candidate in header_units if dma_temperature_unit_declaration(candidate)
                            and match(candidate, True) is None), None)
        if unsupported is not None:
            raise ValueError(f"Unsupported DMA {quantity} unit `{unsupported}` in {source}; expected {expected}.")
    same_header = [matched for candidate in header_units if (matched := match(candidate, True)) is not None]
    if same_header and any(unit != same_header[0] for unit in same_header[1:]):
        raise ValueError(f"Conflicting DMA {quantity} units in {source}, column {column + 1}: {header!r}.")
    detected = same_header[0] if same_header else None
    method = "detected_from_header"
    evidence_row, evidence_text = header_index, header
    if detected is None:
        unknown = _dma_explicit_unknown_unit(header, quantity=quantity)
        if unknown is not None:
            raise ValueError(
                f"Unsupported DMA {quantity} unit `{unknown}` in {source}; "
                f"expected {expected}."
            )
    for index in range(header_index + 1, min(raw.shape[0], header_index + 4)):
        text = _clean_text(raw.iat[index, column])
        if _float(text) is not None:
            break
        peer = _clean_text(raw.iat[index, peer_column])
        if text and text == peer:
            # A repeated literal (sample row), not a temperature and pressure unit.
            continue
        adjacent = match(text, True)
        if adjacent is None:
            peer_is_unit = (_dma_modulus_unit(peer, True) if quantity == "temperature" else _dma_temperature_unit(peer, True))
            if text and (peer_is_unit or looks_like_unit(text) or re.search(r"[°℃K/]", text)):
                raise ValueError(f"Unsupported DMA {quantity} unit `{text}` in {source}, "
                                 f"row {index + 1}; expected {expected}.")
            continue
        if detected is not None and detected != adjacent:
            raise ValueError(
                f"Conflicting DMA {quantity} units in {source}, column {column + 1}: "
                f"row {evidence_row + 1} {evidence_text!r} and row {index + 1} {text!r}."
            )
        if detected is None:
            detected = adjacent
            method = "detected_from_adjacent_unit_row"
            evidence_row, evidence_text = index, text
    if detected is None:
        raise ValueError(
            f"Missing DMA {quantity} unit in {source}; expected {expected} "
            "in the header or an adjacent unit row."
        )
    return detected, method, evidence_row, evidence_text


def _dma_temperature_sample_label(
    raw: pd.DataFrame,
    *,
    header_index: int,
    x_index: int,
    y_index: int,
    y_header: str,
    fallback: str,
) -> str:
    label = storage_modulus_sample_header(y_header)
    label = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", label)
    label = re.sub(r"\b[GMk]?Pa\b", "", label, flags=re.IGNORECASE)
    label = _clean_text(label).strip(" _-:;,/")
    if label:
        return label
    for row_index in range(header_index + 1, min(raw.shape[0], header_index + 4)):
        value = _clean_text(raw.iat[row_index, y_index])
        if (
            not value
            or _float(value) is not None
            or _dma_modulus_unit(value, exact=True) is not None
        ):
            continue
        if value == _clean_text(raw.iat[row_index, x_index]):
            return value
    return fallback


def _read_dma_temperature_series(source: Path, *, raw: pd.DataFrame | None = None) -> list[CurveSeriesPayload]:
    if raw is None:
        raw = read_raw_table(source, preserve_na_tokens=True)
    header_index, pairs = locate_dma_pairs(raw, source)
    series_list: list[CurveSeriesPayload] = []
    for x_index, y_index in pairs:
        x_header = _clean_text(raw.iat[header_index, x_index])
        y_header = _clean_text(raw.iat[header_index, y_index])
        (
            x_unit_match, x_unit_detection, x_unit_detection_row_index,
            x_unit_detection_value,
        ) = _dma_unit_evidence(
            raw, source=source, header_index=header_index, column=x_index, peer_column=y_index,
            match=_dma_temperature_unit, quantity="temperature", expected="°C/C or K",
        )
        (
            source_x_unit,
            x_factor_to_display,
            x_offset_to_display,
            x_conversion_method,
        ) = x_unit_match

        (
            y_unit_match, y_unit_detection, y_unit_detection_row_index,
            y_unit_detection_value,
        ) = _dma_unit_evidence(
            raw, source=source, header_index=header_index, column=y_index, peer_column=x_index,
            match=_dma_modulus_unit, quantity="storage-modulus",
            expected="Pa, mPa, kPa, MPa, or GPa",
        )
        source_unit, factor_to_pa = y_unit_match
        sample = _dma_temperature_sample_label(
            raw,
            header_index=header_index,
            x_index=x_index,
            y_index=y_index,
            y_header=y_header,
            fallback=source.stem,
        )
        factor_to_display = factor_to_pa * _DMA_CANONICAL_TO_DISPLAY_FACTOR
        measured, exclusions = collect_dma_rows(raw, source, header=header_index, x=x_index, y=y_index)
        ordered = project_dma_rows(measured, x_factor_to_display, x_offset_to_display, factor_to_display)
        points = tuple((x, y) for x, y in ordered if x is not None and y is not None)
        display_values = [y for _x, y in points]
        negative_display_values = [y for y in display_values if y < 0.0]
        positive_display_peak = max(
            (value for value in display_values if value > 0.0),
            default=0.0,
        )
        negative_to_positive_peak_fraction = (
            max(abs(value) for value in negative_display_values) / positive_display_peak
            if negative_display_values and positive_display_peak > 0.0
            else None
        )
        series_list.append(
            CurveSeriesPayload(
                sample=sample,
                x_label="Temperature",
                x_unit="°C",
                y_label="Storage modulus, E′",
                y_unit=_DMA_DISPLAY_MODULUS_UNIT,
                points=points,
                dma_temperature_measurement=measured,
                diagnostics={
                    "source_file": str(source),
                    "source_header_row_index": header_index,
                    "source_x_column_index": x_index,
                    "source_y_column_index": y_index,
                    "source_x_header": x_header,
                    "source_y_header": y_header,
                    "source_x_unit": source_x_unit,
                    "source_x_unit_detection": x_unit_detection,
                    "source_x_unit_detection_row_index": x_unit_detection_row_index,
                    "source_x_unit_detection_value": x_unit_detection_value,
                    "canonical_x_unit": (_DMA_CANONICAL_TEMPERATURE_UNIT),
                    "display_x_unit": _DMA_CANONICAL_TEMPERATURE_UNIT,
                    "source_x_to_display_factor": x_factor_to_display,
                    "source_x_to_display_offset": x_offset_to_display,
                    "x_conversion_method": x_conversion_method,
                    "x_conversion_path": (
                        f"{source_x_unit} -> {_DMA_CANONICAL_TEMPERATURE_UNIT} display"
                    ),
                    "source_y_unit": source_unit,
                    "source_y_unit_detection": y_unit_detection,
                    "source_y_unit_detection_row_index": y_unit_detection_row_index,
                    "source_y_unit_detection_value": y_unit_detection_value,
                    "canonical_y_unit": _DMA_CANONICAL_MODULUS_UNIT,
                    "display_y_unit": _DMA_DISPLAY_MODULUS_UNIT,
                    "source_to_canonical_factor": factor_to_pa,
                    "canonical_to_display_factor": (_DMA_CANONICAL_TO_DISPLAY_FACTOR),
                    "source_to_display_factor": factor_to_display,
                    "conversion_path": (
                        f"{source_unit} -> "
                        f"{_DMA_CANONICAL_MODULUS_UNIT} canonical -> "
                        f"{_DMA_DISPLAY_MODULUS_UNIT} display"
                    ),
                    # Retain the legacy key for readers of existing ledgers.
                    "conversion_factor_to_Pa": factor_to_pa,
                    "source_point_count": len(points),
                    "display_point_count": len(points),
                    "candidate_row_count": raw.shape[0] - header_index - 1,
                    "retained_point_count": len(points),
                    **exclusions,
                    "source_sample_position": measured.sample_position,
                    "source_data_start_row_index": measured.start_row_index,
                    "source_data_end_row_index": measured.end_row_index,
                    "display_minimum": min(display_values),
                    "display_maximum": max(display_values),
                    "negative_display_point_count": len(negative_display_values),
                    "minimum_negative_display_value": (
                        min(negative_display_values)
                        if negative_display_values
                        else None
                    ),
                    "maximum_negative_to_positive_peak_fraction": (
                        negative_to_positive_peak_fraction
                    ),
                    "default_y_min_clipped_point_count": len(negative_display_values),
                    "negative_value_policy": (
                        "Preserve finite negative acquisition values in the "
                        "processed table; the registered y_min=0 display "
                        "bound may affect them, so this parser records the "
                        "potential count while spec.axis_data_visibility "
                        "records final clipping."
                    ),
                },
            )
        )
    if not series_list:
        raise ValueError(f"No numeric DMA temperature curves found in {source}.")
    return series_list


def _read_dma_temperature_series_list(source: Path) -> list[CurveSeriesPayload]:
    series_list: list[CurveSeriesPayload] = []
    errors: list[str] = []
    for path in _sweep_source_files(source):
        try:
            series_list.extend(_read_dma_temperature_series(path))
        except ValueError as exc:
            errors.append(f"{path.name}: {exc}")
    if errors:
        raise ValueError(
            "DMA temperature preparation rejected one or more in-scope "
            "source files; silent partial datasets are not allowed "
            f"({'; '.join(errors)})."
        )
    if not series_list:
        raise ValueError(f"No DMA temperature-sweep tables found under {source}.")
    return series_list
