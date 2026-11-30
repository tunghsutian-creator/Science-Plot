"""Read and normalize rheology sweep comparison samples."""

from __future__ import annotations

from pathlib import Path
from dataclasses import replace
import math
from typing import Any
import pandas as pd
from sciplot_core.foundation.source_locations import literal_source_path, resolve_source_path
from sciplot_core.foundation.text_values import (
    clean_text as _clean_text,
    token as _token,
)
from sciplot_core.semantic_sources.rheology_result_sections import _frequency_result_sections
from sciplot_core.semantic_sources.rheology_units import _unit_conversion as _unit_conversion
from sciplot_core.materials_rules.unit_formatting import format_unit_label
from sciplot_core.semantic_sources.rheology_frequency_metrics import (
    complete_sweep_metrics,
)


from sciplot_core.semantic_sources.models import (
    RheologySweepSample,
    _RHEOLOGY_FREQUENCY_OUTPUT_METRICS,
    _RHEOLOGY_SWEEP_METRICS,
)
from sciplot_core.semantic_sources.numeric_separators import (
    selected_columns_use_decimal_comma,
)
from sciplot_core.semantic_sources.rheology_sweep_columns import FREQUENCY_X_ALIASES, TEMPERATURE_X_ALIASES

from sciplot_core.semantic_sources.table_scanning import (
    _sample_from_interval_metadata,
    _rheology_test_sections,
    _find_column,
    _float,
    _read_raw_table_normalized,
    rheology_instrument_regions,
)

from sciplot_core.semantic_sources.series_labels import (
    _source_display_sample,
)

from sciplot_core.semantic_sources.rheology_ordering import (
    _sweep_sample_order_key,
)

from sciplot_core.semantic_sources.rheology_sweep_columns import (
    _find_rheology_sweep_headers as _find_rheology_sweep_headers,
    _rheology_sweep_units as _rheology_sweep_units,
    _sweep_metric_column as _sweep_metric_column,
    _sweep_source_unit as _sweep_source_unit,
)


def _sweep_source_files(source: Path) -> list[Path]:
    actual = resolve_source_path(source)
    if not actual.is_dir():
        return [source]
    suffixes = {".csv", ".tsv", ".txt", ".xlsx", ".xls"}
    candidates = sorted(
        (
            Path(literal_source_path(child))
            for child in actual.iterdir()
            if child.is_file() and child.suffix.lower() in suffixes
        ),
        key=lambda path: path.name.casefold(),
    )
    instrument_exports = [
        candidate
        for candidate in candidates
        if candidate.suffix.lower() in {".csv", ".tsv", ".txt"}
    ]
    # Instrument folders often retain an Origin/Excel workbook derived from
    # the same raw exports.  Prefer the original text exports as the sole
    # evidence surface so a saved analysis workbook cannot become a duplicate
    # sample during direct CLI preparation.
    return instrument_exports or candidates


def selected_rheology_sweep_source_files(source: Path) -> tuple[Path, ...]:
    """Return the exact ordered files selected by the sweep parser.

    Workflow task-source attestations need to fingerprint the same evidence
    surface as semantic preparation.  Keeping this projection beside the
    parser prevents adapters from independently rediscovering files or
    accidentally including a derived workbook alongside raw text exports.
    """

    return tuple(path.expanduser().resolve() for path in _sweep_source_files(source))


def _read_rheology_sweep_interval(
    source: Path,
    raw: pd.DataFrame,
    *,
    header_index: int,
    header_region: dict[str, Any] | None,
    row_indexes: list[int],
    x_aliases: tuple[str, ...],
    default_x_unit: str,
    explicit_units: bool,
    metrics: tuple[tuple[str, str, tuple[str, ...], str], ...],
    tts_point_column: int | None,
) -> tuple[list[dict[str, float]], list[int], dict[str, Any], dict[str, dict[str, Any]]]:
    headers = [_clean_text(value) for value in raw.iloc[header_index].tolist()]
    x_index = _find_column(headers, x_aliases)
    metric_indexes: dict[str, int] = {}
    for key, _label, aliases, _default_unit in metrics:
        try:
            metric_index = _sweep_metric_column(headers, key, aliases)
        except LookupError:
            continue
        metric_indexes[key] = metric_index
    if not metric_indexes:
        raise ValueError(f"Could not find a requested rheology response in {source}.")
    if header_region is None:
        units = _rheology_sweep_units(raw, header_index=header_index, columns=(x_index, *metric_indexes.values()))
    elif "unit_row" in header_region:
        units = [_clean_text(value) for value in raw.loc[header_region["unit_row"]].tolist()]
    else:
        units = []
    source_x_unit, x_unit_authority = _sweep_source_unit(
        headers, units, x_index, default_x_unit, explicit=explicit_units,
    )
    x_unit, x_factor, x_method = _unit_conversion(source_x_unit, default_x_unit)
    if x_method == "source_unit_preserved":
        raise ValueError(
            f"Unsupported rheology x unit `{source_x_unit}` in {source}; "
            f"expected a validated conversion to `{format_unit_label(default_x_unit)}`."
        )
    metric_factors: dict[str, float] = {}
    metric_conversions: dict[str, dict[str, Any]] = {}
    for key, _label, _aliases, default_unit in metrics:
        selected_metric_index = metric_indexes.get(key)
        if selected_metric_index is None:
            continue
        source_unit, unit_authority = _sweep_source_unit(
            headers, units, selected_metric_index, default_unit, explicit=explicit_units,
        )
        output_unit, factor, method = _unit_conversion(source_unit, default_unit)
        if method == "source_unit_preserved":
            raise ValueError(
                f"Unsupported rheology unit `{source_unit}` for metric `{key}` "
                f"in {source}; expected a validated conversion to "
                f"`{format_unit_label(default_unit)}`."
            )
        metric_factors[key] = factor
        metric_conversions[key] = {
            "source_unit": source_unit,
            "output_unit": output_unit,
            "factor": factor,
            "method": method,
            'source_header': headers[selected_metric_index],
            'source_column': selected_metric_index,
            'source_unit_authority': unit_authority,
        }
    decimal_comma = selected_columns_use_decimal_comma(
        raw.iloc[row_indexes], start_row=0, columns=(x_index, *metric_indexes.values()),
    )
    rows: list[dict[str, float]] = []
    source_rows: list[int] = []
    for row_index in row_indexes:
        source_row = int(raw.index[row_index])
        if tts_point_column is not None:
            point_no = _float(raw.iat[row_index, tts_point_column])
            if point_no is None or not math.isfinite(point_no):
                raise ValueError(
                    f"Missing or invalid TTS Point No. at original row {source_row + 1} "
                    f"in {source}. No points were dropped."
                )
        x_value = _float(raw.iat[row_index, x_index], decimal_comma=decimal_comma)
        if x_value is None and tts_point_column is None:
            continue
        row = {} if x_value is None else {"x": x_value * x_factor}
        for key, metric_index in metric_indexes.items():
            y_value = _float(
                raw.iat[row_index, metric_index], decimal_comma=decimal_comma
            )
            if y_value is not None:
                row[key] = y_value * metric_factors.get(key, 1.0)
        if tts_point_column is not None and not all(
            key in row and math.isfinite(row[key]) and row[key] > 0
            for key in ("x", "storage_modulus", "loss_modulus")
        ):
            raise ValueError(
                f"TTS requires finite positive frequency/G'/G''; original row "
                f"{source_row + 1} in {source} is invalid. No points were dropped."
            )
        if x_value is not None and any(key in row for key in metric_indexes):
            rows.append(row)
            source_rows.append(source_row)
    return rows, source_rows, {
        "source_unit": source_x_unit,
        "output_unit": x_unit,
        "factor": x_factor,
        "method": x_method,
        "source_header": headers[x_index],
        "source_column": x_index,
        "source_unit_authority": x_unit_authority,
    }, metric_conversions


def _sweep_conversion_summary(
    records: list[tuple[int, dict[str, Any]]],
) -> dict[str, Any]:
    first = records[0][1]
    if all(item == first for _, item in records):
        return first
    return {
        "output_unit": first["output_unit"],
        "method": "per_interval",
        "intervals": [{"header_row": header, **item} for header, item in records],
    }


def _read_rheology_sweep_sample(
    source: Path,
    *,
    x_aliases: tuple[str, ...],
    x_label: str,
    default_x_unit: str,
    interval_selection: str = "all_numeric_rows",
    metrics: tuple[
        tuple[str, str, tuple[str, ...], str], ...
    ] = _RHEOLOGY_SWEEP_METRICS,
    raw: pd.DataFrame | None = None,
    sample: str | None = None,
    source_regions: list[dict[str, Any]] | None = None,
    tts_point_column: int | None = None,
) -> RheologySweepSample:
    raw = _read_raw_table_normalized(source) if raw is None else raw.copy()
    if source_regions is None:
        source_regions = rheology_instrument_regions(raw)
    if source_regions is None:
        raw = raw.dropna(axis=1, how="all")
    header_indexes: list[int] = []
    if source_regions:
        for region in source_regions:
            position = raw.index.get_loc(region["header_row"])
            if not isinstance(position, int):
                raise ValueError("A rheology interval header must identify one original row.")
            header_indexes.append(position)
    else:
        header_indexes = _find_rheology_sweep_headers(raw, x_aliases=x_aliases, metrics=metrics)
    select_last_interval = interval_selection == "last_numeric_interval"
    selected_regions = source_regions[-1:] if select_last_interval and source_regions else source_regions
    intervals: list[tuple[int, dict[str, Any] | None, list[int]]]
    if selected_regions:
        # Each instrument interval declares its own physical columns and units.
        # Never apply the first header's bindings to a later interval's records.
        intervals = [
            (header_index, region, list(range(
                int(raw.index.searchsorted(region["data_start_row"])),
                int(raw.index.searchsorted(region["data_end_row"])),
            )))
            for header_index, region in zip(
                header_indexes[-1:] if select_last_interval else header_indexes, selected_regions, strict=True,
            )
        ]
    else:
        header_index = header_indexes[-1] if select_last_interval else header_indexes[0]
        intervals = [(header_index, None, list(range(header_index + 1, len(raw))))]

    rows: list[dict[str, float]] = []
    source_rows: list[int] = []
    x_records: list[tuple[int, dict[str, Any]]] = []
    metric_records: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for header_index, interval_region, row_indexes in intervals:
        points, observed_rows, x, responses = _read_rheology_sweep_interval(
            source, raw, header_index=header_index, header_region=interval_region, row_indexes=row_indexes,
            x_aliases=x_aliases, default_x_unit=default_x_unit, explicit_units=_token(x_label) == "angularfrequency",
            metrics=metrics, tts_point_column=tts_point_column,
        )
        rows.extend(points)
        source_rows.extend(observed_rows)
        header_row = int(raw.index[header_index])
        x_records.append((header_row, x))
        for key, conversion in responses.items():
            metric_records.setdefault(key, []).append((header_row, conversion))

    if not rows:
        raise ValueError(f"No numeric rheology sweep points found in {source}.")
    x_conversion = _sweep_conversion_summary(x_records)
    x_unit = x_conversion["output_unit"]
    source_x_units = {record["source_unit"] for _, record in x_records}
    metric_conversions = {key: _sweep_conversion_summary(records) for key, records in metric_records.items()}
    metric_units = {key: conversion["output_unit"] for key, conversion in metric_conversions.items()}
    complete_sweep_metrics(rows, metric_units, metric_conversions, x_label=x_label, x_unit=x_unit)
    header_region = selected_regions[0] if selected_regions and len(selected_regions) == 1 else None
    return RheologySweepSample(
        sample=sample
        or _sample_from_interval_metadata(raw, _source_display_sample(source)),
        source=source,
        x_label=x_label,
        x_unit=x_unit,
        metric_units=metric_units,
        rows=tuple(rows),
        source_rows=tuple(source_rows),
        interval_count=len(header_indexes),
        selected_interval_index=(len(header_indexes) if select_last_interval else 1),
        interval_selection_policy=(
            "last_numeric_interval"
            if select_last_interval and len(header_indexes) > 1
            else "all_numeric_rows" if len(intervals) > 1 else "single_interval"
        ),
        source_x_unit=source_x_units.pop() if len(source_x_units) == 1 else "",
        x_conversion=x_conversion,
        metric_conversions=metric_conversions,
        original_group_region=(header_region["header_row"], header_region["data_start_row"], header_region["data_end_row"])
            if header_region is not None else None,
    )


def _read_rheology_sweep_comparison_samples(
    source: Path,
    *,
    x_aliases: tuple[str, ...],
    x_label: str,
    default_x_unit: str,
    interval_selection: str = "all_numeric_rows",
    metrics: tuple[
        tuple[str, str, tuple[str, ...], str], ...
    ] = _RHEOLOGY_SWEEP_METRICS,
    strict_scope: bool = True,
) -> list[RheologySweepSample]:
    samples: list[RheologySweepSample] = []
    candidates = _sweep_source_files(source)
    errors: list[str] = []
    for candidate in candidates:
        try:
            raw = _read_raw_table_normalized(candidate)
            source_regions = rheology_instrument_regions(raw)
            if source_regions is None:
                raw = raw.dropna(axis=1, how="all")
            for sample, block in _rheology_test_sections(
                raw,
                fallback=_source_display_sample(candidate),
            ):
                sections = (_frequency_result_sections(block, sample, source_regions=source_regions)
                            if x_label == "Angular Frequency" else [(sample, block, None)])
                for label, section, evidence in sections:
                    regions = ([region for region in source_regions if region["header_row"] in section.index]
                               if source_regions is not None else None)
                    parsed = _read_rheology_sweep_sample(
                        candidate,
                        x_aliases=x_aliases,
                        x_label=x_label,
                        default_x_unit=default_x_unit,
                        interval_selection=interval_selection,
                        metrics=metrics,
                        raw=section,
                        sample=label,
                        source_regions=regions,
                    )
                    if evidence is not None:
                        parsed = replace(parsed, interval_count=evidence["interval_count"],
                            selected_interval_index=evidence["interval_index"],
                            interval_selection_policy="explicit_result_temperature", source_interval=evidence)
                    samples.append(parsed)
        except (OSError, ValueError) as exc:
            errors.append(f"{candidate.name}: {exc}")
    if errors and strict_scope:
        detail = "; ".join(errors[:3])
        raise ValueError(
            "Rheology sweep preparation rejected one or more in-scope source "
            f"files; silent partial datasets are not allowed ({detail})."
        )
    if not samples and strict_scope:
        raise ValueError(f"No rheology sweep exports found under {source}.")
    # Explicit result conditions already have an authoritative acquisition
    # order. Sorting by measured modulus must not reorder those conditions.
    if any(sample.source_interval is not None for sample in samples):
        return samples
    return sorted(samples, key=_sweep_sample_order_key)


def _read_rheology_frequency_comparison_samples(
    source: Path,
    *,
    strict_scope: bool = True,
) -> list[RheologySweepSample]:
    return _read_rheology_sweep_comparison_samples(
        source,
        x_aliases=FREQUENCY_X_ALIASES,
        x_label="Angular Frequency",
        default_x_unit="rad/s",
        metrics=_RHEOLOGY_FREQUENCY_OUTPUT_METRICS,
        strict_scope=strict_scope,
    )


def _read_rheology_temperature_comparison_samples(
    source: Path,
    *,
    strict_scope: bool = True,
) -> list[RheologySweepSample]:
    return _read_rheology_sweep_comparison_samples(
        source,
        x_aliases=TEMPERATURE_X_ALIASES,
        x_label="Temperature",
        default_x_unit="°C",
        interval_selection="last_numeric_interval",
        strict_scope=strict_scope,
    )
