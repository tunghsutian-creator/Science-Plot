"""Bind declared categorical coordinates to the existing Studio series kinds."""

from __future__ import annotations

from sciplot_core.studio_render.source_artifacts import literal_source_artifact

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

import pandas as pd

from sciplot_core.source_tables.parsing import coerce_frame_numeric_series
from sciplot_core.studio_render.categorical_groups import grouped_series_from_index
from sciplot_core.studio_render.categorical_values import _clean_studio_cell
from sciplot_core.studio_render.models import (
    CATEGORICAL_POINT_LINE_KIND, DEFAULT_PALETTE, StudioPreparationBlocked,
    StudioSeries, StudioSourceFrame,
)


BoundCategoricalTable = tuple[StudioSourceFrame, list[StudioSeries], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class ReplicateRows:
    """Operation-local ordered cell index for the one bound replicate value column."""

    observations: tuple[tuple[int, float], ...]
    excluded: tuple[int, ...]


def read_bound_replicates(source: Path, binding: dict[str, Any], *, missing_values: str) -> BoundCategoricalTable:
    from sciplot_core.studio_render.categorical_bindings import read_categorical_frame

    frame = read_categorical_frame(source, binding)
    series, info = bound_categorical_series([frame], missing_values=missing_values)
    return frame, series, info


class CategoricalMissingValues(StudioPreparationBlocked):
    def __init__(self, missing_cells: list[dict[str, Any]]) -> None:
        super().__init__("categorical_missing_values_confirmation_required", "Selected original values contain missing cells. Explicitly choose missing_values='exclude'; blanks are never zero-filled.")
        self.missing_cells = missing_cells


def _ordered(actual: list[str], selected: Any, *, name: str) -> list[str]:
    if selected is None:
        return actual
    if set(selected) != set(actual):
        raise StudioPreparationBlocked("invalid_categorical_order", f"{name} must order every selected original identity exactly once; use include_categories to exclude samples explicitly. Observed: {actual}.")
    return list(selected)


def bound_categorical_series(frames: list[StudioSourceFrame], *,
                             missing_values: str | None = None, allow_given_gaps: bool = False) -> tuple[list[StudioSeries], dict[str, Any]]:
    if len(frames) != 1:
        raise StudioPreparationBlocked("categorical_source_ambiguous", "An explicit categorical binding selects one original file and table.")
    source = frames[0]
    frame = source.frame
    binding = frame.attrs["categorical_binding"]
    sample_column = binding["sample_column"]
    condition_column = binding.get("condition_column")
    fields = binding["value_columns"]
    value_facts = frame.attrs["categorical_value_facts"]
    numeric = {field["column_index"]: coerce_frame_numeric_series(frame.iloc[:, field["column_index"]], frame) for field in fields}
    given = binding["mode"] == "given_values"
    records: list[tuple[str, str, int, float, int]] = []
    missing: list[dict[str, Any]] = []
    replicate_rows: dict[tuple[str, str], list[tuple[int, float]]] = {}
    excluded_rows: dict[tuple[str, str], list[int]] = {}
    selected_samples: dict[str, None] = {}
    selected_conditions: dict[str, None] = {}
    all_samples: dict[str, None] = {}
    include = set(binding["include_categories"]) if "include_categories" in binding else None
    legacy_identity = "source_identity_version" not in binding
    for row in frame.index:
        sample = _clean_studio_cell(frame.at[row, sample_column])
        if sample:
            if legacy_identity and " || " in sample:
                raise StudioPreparationBlocked("invalid_categorical_identity", "Original sample and condition IDs cannot contain the reserved factor separator ' || '.")
            all_samples[sample] = None
            if include is not None and sample not in include:
                continue
        condition = (_clean_studio_cell(frame.at[row, condition_column])
                     if condition_column is not None else "")
        values = [_clean_studio_cell(frame.at[row, field["column_index"]]) for field in fields]
        if not sample and not condition and not any(values):
            continue
        if not sample or (condition_column is not None and not condition):
            raise StudioPreparationBlocked("incomplete_categorical_identity", f"Original row {row} needs a sample and, when selected, condition identity.")
        if legacy_identity and " || " in condition:
            raise StudioPreparationBlocked("invalid_categorical_identity", "Original sample and condition IDs cannot contain the reserved factor separator ' || '.")
        selected_samples[sample] = selected_conditions[condition] = None
        key = (sample, condition)
        for value_index, field in enumerate(fields):
            column = field["column_index"]
            number: Any = numeric[column].at[row]
            if pd.isna(number):
                if values[value_index]:
                    raise StudioPreparationBlocked("invalid_categorical_value", f"Original row {row}, column {column} contains nonnumeric text: {values[value_index]!r}.")
                if given:
                    missing.append({"sample": sample, "condition": condition, "row_index": int(row), "column_index": column})
                else:
                    excluded_rows.setdefault(key, []).append(int(row))
                continue
            if not math.isfinite(float(number)):
                raise StudioPreparationBlocked("invalid_categorical_value", f"Original row {row}, column {column} is not finite.")
            if given:
                records.append((sample, condition, value_index, float(number), int(row)))
            else:
                replicate_rows.setdefault(key, []).append((int(row), float(number)))
    if include is not None and not include <= all_samples.keys():
        raise StudioPreparationBlocked("unknown_categorical_selection", f"include_categories contains unknown original sample IDs; observed {list(all_samples)}.")
    if not selected_samples or not (records or replicate_rows):
        raise StudioPreparationBlocked("empty_categorical_data", "No measured values remain in the explicitly selected category region.")
    samples = _ordered(list(selected_samples), binding.get("category_order"), name="category_order")
    conditions = _ordered(list(selected_conditions), binding.get("condition_order"), name="condition_order")
    aliases = binding.get("category_aliases", {})
    if not set(aliases) <= set(samples) or len(set(aliases.get(sample, sample) for sample in samples)) != len(samples):
        raise StudioPreparationBlocked("invalid_categorical_aliases", "Display aliases must address included original sample IDs and remain unique.")
    if given:
        if missing and not (allow_given_gaps and missing_values == "exclude"):
            raise StudioPreparationBlocked("incomplete_categorical_given_values", "Given-value point-lines require one provided value for every selected sample/condition/column. Select an explicit complete region; missing values are not invented or interpolated.")
        series = _given_series(records, source=source, samples=samples, conditions=conditions,
                               fields=fields, value_facts=value_facts, aliases=aliases, missing=missing)
        kind = CATEGORICAL_POINT_LINE_KIND
        count = len(records)
        witness: dict[str, list[dict[str, Any]] | dict[tuple[str, str], ReplicateRows]] = {
            "categorical_missing_cells": missing,
            "categorical_source_rows": [{"sample": sample, "condition": condition,
                "column_index": fields[column]["column_index"], "row_index": row}
                for sample, condition, column, _, row in records]}
    else:
        if excluded_rows and missing_values != "exclude":
            column = fields[0]["column_index"]
            raise CategoricalMissingValues(sorted(
                ({"sample": sample, "condition": condition, "row_index": row, "column_index": column}
                 for (sample, condition), indices in excluded_rows.items() for row in indices),
                key=lambda cell: cell["row_index"]))
        keys = [(sample, condition) for sample in samples for condition in conditions]
        insufficient = [f"{sample} / {condition}" for sample, condition in keys
                        if len(replicate_rows.get((sample, condition), ())) < 2]
        if insufficient:
            raise StudioPreparationBlocked("categorical_sample_sd_requires_replicates", "Sample SD requires at least two valid original replicates in every selected group: " + ", ".join(insufficient))
        groups = {key: ReplicateRows(tuple(replicate_rows[key]), tuple(excluded_rows.get(key, ()))) for key in keys}
        series_values = {key: tuple(value for _, value in group.observations) for key, group in groups.items()}
        artifact = (literal_source_artifact(source.path, source.sha256),)
        if condition_column is not None:
            series, _ = grouped_series_from_index(samples, conditions, series_values,
                dict.fromkeys(keys, artifact), value_label=value_facts[0]["output_header"], allow_single_condition=True)
            kind = "categorical_grouped_replicates"
        else:
            series = [StudioSeries(sample, f"category_x_{index}", f"category_y_{index}",
                      (float(index),) * len(values), values,
                      DEFAULT_PALETTE[(index - 1) % len(DEFAULT_PALETTE)],
                      presentation_kind="categorical_replicates", category_position=float(index),
                      source_artifacts=artifact)
                      for index, ((sample, _), values) in enumerate(series_values.items(), start=1)]
            kind = "categorical_replicates"
        count = sum(len(group.observations) for group in groups.values())
        witness = {"replicate_group_rows": groups}
    value_label = (value_facts[0]["output_header"] if len({fact["header"] for fact in value_facts}) == 1
                   else f"Value ({value_facts[0]['unit']})")
    info: dict[str, Any] = {"x_label": "Sample", "y_label": value_label,
        "presentation_kind": kind, "category_labels": [aliases.get(sample, sample) for sample in samples],
        "category_positions": [float(index) for index in range(1, len(samples) + 1)],
        "condition_labels": conditions if condition_column is not None else [],
        "raw_replicate_count": count, "source_category_ids": samples, **witness}
    if binding.get("source_identity_version") == 1:
        from sciplot_core.studio_render.categorical_source_identity import bind_categorical_identities

        series, info["source_bindings"] = bind_categorical_identities(series, source=source,
            samples=samples, conditions=conditions, binding=binding)
    return series, info


def _given_series(records: list[tuple[str, str, int, float, int]], *, source: StudioSourceFrame,
                  samples: list[str], conditions: list[str], fields: list[dict[str, Any]],
                  value_facts: list[dict[str, Any]], aliases: dict[str, str],
                  missing: list[dict[str, Any]]) -> list[StudioSeries]:
    grouped: dict[tuple[str, str, int], list[float]] = {}
    for sample, condition, column, value, _ in records:
        grouped.setdefault((sample, condition, column), []).append(value)
    indices = {field["column_index"]: index for index, field in enumerate(fields)}
    for cell in missing:
        key = (cell["sample"], cell["condition"], indices[cell["column_index"]])
        grouped.setdefault(key, []).append(float("nan"))
    expected = {(sample, condition, column) for sample in samples for condition in conditions for column in range(len(fields))}
    if set(grouped) != expected or any(len(values) != 1 for values in grouped.values()):
        raise StudioPreparationBlocked("categorical_given_values_ambiguous", "Given-value mode requires exactly one original value per sample/condition/selected column; choose repeat statistics explicitly for repeated measurements.")
    result: list[StudioSeries] = []
    for condition in conditions:
        for column, field in enumerate(fields):
            value_label = field.get("label", value_facts[column]["header"])
            label = condition if len(fields) == 1 and condition else (f"{value_label} ({condition})" if condition else value_label)
            index = len(result) + 1
            result.append(StudioSeries(label, f"category_x_{index}", f"category_y_{index}",
                tuple(float(index) for index in range(1, len(samples) + 1)),
                tuple(grouped[(sample, condition, column)][0] for sample in samples),
                DEFAULT_PALETTE[(index - 1) % len(DEFAULT_PALETTE)],
                presentation_kind=CATEGORICAL_POINT_LINE_KIND,
                component_labels=tuple(aliases.get(sample, sample) for sample in samples),
                source_artifacts=(literal_source_artifact(source.path, source.sha256),)))
    return result


def categorical_style_request(request: dict[str, Any], *, series: list[StudioSeries],
                              axis_info: dict[str, Any]) -> dict[str, Any]:
    """Expand declared condition styles over existing grouped series identities."""
    styles = request["categorical_binding"].get("series_styles", [])
    if axis_info.get("source_bindings"):
        from sciplot_core.mapping_contract.categorical_identity import freeze_categorical_styles
        from sciplot_core.studio_render.categorical_source_identity import categorical_style_candidates

        candidates = categorical_style_candidates(series, axis_info["source_bindings"])
        frozen = freeze_categorical_styles(request["categorical_binding"], candidates=candidates, allow_labels=False)
        return {**request, "render_options": {**request.get("render_options", {}), "series_styles": frozen.get("series_styles", [])}}
    labels = {item.label for item in series}
    grouped = axis_info["presentation_kind"] == "categorical_grouped_replicates"
    expanded: list[dict[str, Any]] = []
    seen: set[str] = set()
    for style in styles:
        target = style["label"]
        targets = ([item.label for item in series if item.label.partition(" || ")[2] == target]
                   if grouped and target in axis_info["condition_labels"] else [target])
        if not targets or any(label not in labels for label in targets):
            raise StudioPreparationBlocked("unknown_categorical_style", f"Style label {target!r} does not identify a plotted series or grouped condition.")
        if seen.intersection(targets):
            raise StudioPreparationBlocked("duplicate_categorical_style", "A series cannot receive conflicting duplicate style declarations.")
        seen.update(targets)
        expanded.extend({**style, "label": label} for label in targets)
    return {**request, "render_options": {**request.get("render_options", {}), "series_styles": expanded}}
