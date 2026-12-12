"""Shared validation for persisted plot requests and confirmation inputs.

This module is renderer-facing domain code.  It is not a Web workbench or a
second plotting frontend.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from sciplot_core.contract import load_plot_contract
from sciplot_core.delivery.contracts import DEFAULT_EXPORT_FORMATS_POLICY, normalize_export_formats
from sciplot_core.policy import (
    RENDER_OPTION_KEYS,
    UNIFIED_HARD_OPTION_KEYS,
    normalize_categorical_summary,
    normalize_raw_point_jitter_fraction,
)
from sciplot_core.split import normalize_split_policy
from sciplot_core.style_contract import (
    VEUSZ_IMPLEMENTED_TEMPLATE_IDS,
    validate_veusz_template_id,
)
from sciplot_core.study_model import sync_study_model_samples

# A source-sign declaration is explicit and outside the shared certified
# rendering-options vocabulary. Ordinary ready-rule contracts never infer it.
_DSC_POLARITY = "dsc_source_endotherm"
_DSC_ARROW_PLACEMENT = "dsc_arrow_placement"
_DSC_CURVE_TEMPLATES = {"curve", "stacked_curve"}
_RENDER_PARAMETER_NAMES = RENDER_OPTION_KEYS | {_DSC_POLARITY, _DSC_ARROW_PLACEMENT}
_TEMPLATE_GLOBAL_OPTION_KEYS = frozenset(
    {
        "fit_options",
        "custom_theme_id",
        "custom_theme_draft",
        "visual_theme_id",
        "x_minor_tick_count",
        "y_minor_tick_count",
        "x_minor_ticks",
        "y_minor_ticks",
        "show_y_ticks",
    }
)


def _validate_legacy_hard_style_options(options: Mapping[str, Any]) -> None:
    for key in sorted(UNIFIED_HARD_OPTION_KEYS.intersection(options)):
        value = options[key]
        if isinstance(value, bool):
            raise ValueError(f"`{key}` must be a finite positive number.")
        try:
            numeric = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"`{key}` must be a finite positive number.") from exc
        if not math.isfinite(numeric) or numeric <= 0.0:
            raise ValueError(f"`{key}` must be a finite positive number.")


def normalize_exports(exports: object) -> list[str]:
    return list(
        normalize_export_formats(
            exports,
            default=DEFAULT_EXPORT_FORMATS_POLICY,
        )
    )


def _selected_series_labels(*values: object) -> list[str]:
    labels: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, list | tuple):
            continue
        for item in value:
            label = str(item).strip()
            if not label:
                continue
            key = label.casefold()
            if key in seen:
                continue
            labels.append(label)
            seen.add(key)
    return labels


def _validate_template_render_option_keys(
    keys: set[str], *, template: str | None
) -> None:
    if not template:
        return
    contract = load_plot_contract()
    resolved_template = validate_veusz_template_id(template)
    if resolved_template not in contract.templates:
        raise RuntimeError(
            f"Veusz template `{resolved_template}` is missing from the renderer contract."
        )
    spec = contract.templates[resolved_template]
    family_options = {_DSC_POLARITY, _DSC_ARROW_PLACEMENT} if resolved_template in _DSC_CURVE_TEMPLATES else set()
    unsupported = sorted(
        key
        for key in keys
        if key not in spec.editable_options
        and key not in UNIFIED_HARD_OPTION_KEYS
        and key not in _TEMPLATE_GLOBAL_OPTION_KEYS
        and key not in family_options
    )
    if unsupported:
        allowed = ", ".join(spec.editable_options)
        raise ValueError(
            f"Template `{resolved_template}` does not support option(s): {', '.join(unsupported)}. "
            f"Supported editable options: {allowed}."
        )


def normalize_render_options(
    render_options: object,
    *,
    template: str | None = None,
) -> dict[str, Any]:
    if not isinstance(render_options, Mapping):
        _validate_template_render_option_keys(set(), template=template)
        return {}
    selected: dict[str, Any] = {
        str(key): value
        for key, value in render_options.items()
        if value not in (None, "")
    }

    # Keep old request files readable, but do not let legacy typography/stroke
    # options survive as effective settings.  The renderer owns one hard
    # project-wide style now.
    _validate_legacy_hard_style_options(selected)
    selected = {
        key: value
        for key, value in selected.items()
        if key not in UNIFIED_HARD_OPTION_KEYS
    }

    unknown = sorted(key for key in selected if key not in _RENDER_PARAMETER_NAMES)
    if unknown:
        known = ", ".join(sorted(_RENDER_PARAMETER_NAMES))
        raise ValueError(
            f"Unsupported render option(s): {', '.join(unknown)}. Supported options: {known}."
        )

    size = selected.get("size")
    contract = load_plot_contract()
    size_names = tuple(contract.size_presets.keys())
    if size is not None and str(size) not in size_names:
        allowed = ", ".join(size_names)
        raise ValueError(f"Unsupported figure size `{size}`. Allowed sizes: {allowed}.")

    polarity = selected.get(_DSC_POLARITY)
    if polarity is not None and polarity not in ("up", "down"):
        raise ValueError("`dsc_source_endotherm` must be 'up' or 'down' as declared by the source.")
    arrow = selected.get(_DSC_ARROW_PLACEMENT)
    if arrow is not None and (arrow not in ("title_text", "gutter", "margin", "axis_title") or polarity is None):
        raise ValueError("DSC arrow placement needs declared source polarity and must be title_text, gutter, margin or axis_title.")
    if polarity is not None and arrow is None:
        selected[_DSC_ARROW_PLACEMENT] = "title_text"
    if "summary_statistic" in selected:
        selected["summary_statistic"] = normalize_categorical_summary(
            selected["summary_statistic"]
        )
    if "raw_point_jitter_fraction" in selected:
        selected["raw_point_jitter_fraction"] = normalize_raw_point_jitter_fraction(
            selected["raw_point_jitter_fraction"]
        )

    _validate_template_render_option_keys(set(selected), template=template)
    return selected


def project_semantic_render_options(
    render_options: object,
    *,
    template: str,
) -> dict[str, Any]:
    """Project renderer-owned rule defaults onto the editable request surface."""

    if not isinstance(render_options, Mapping):
        return normalize_render_options({}, template=template)
    contract = load_plot_contract()
    resolved_template = validate_veusz_template_id(template)
    if resolved_template not in contract.templates:
        raise RuntimeError(
            f"Veusz template `{resolved_template}` is missing from the renderer contract."
        )
    editable = set(contract.templates[resolved_template].editable_options)
    editable.update(_TEMPLATE_GLOBAL_OPTION_KEYS)
    projected = {
        str(key): value
        for key, value in render_options.items()
        if str(key) in editable
    }
    return normalize_render_options(projected, template=resolved_template)


def normalize_clear_render_options(
    clear_render_options: object,
    *,
    template: str | None = None,
) -> list[str]:
    if not isinstance(clear_render_options, list | tuple | set):
        return []
    selected: list[str] = []
    seen: set[str] = set()
    for item in clear_render_options:
        key = str(item).strip()
        if not key or key in seen:
            continue
        selected.append(key)
        seen.add(key)

    unknown = sorted(key for key in selected if key not in _RENDER_PARAMETER_NAMES)
    if unknown:
        known = ", ".join(sorted(_RENDER_PARAMETER_NAMES))
        raise ValueError(
            f"Unsupported render option clear(s): {', '.join(unknown)}. Supported options: {known}."
        )
    _validate_template_render_option_keys(set(selected), template=template)
    return selected


def apply_request_patch(
    request: Mapping[str, Any],
    *,
    exports: object = None,
    render_options: object = None,
    clear_render_options: object = None,
    split_policy: object = None,
    series_order: object = None,
    template: str | None = None,
    review_note: str | None = None,
) -> dict[str, Any]:
    patched = dict(request)
    effective_template = (
        template
        if template is not None
        else (
            str(patched["template"])
            if patched.get("template") not in (None, "")
            else None
        )
    )
    selected_exports = normalize_exports(
        exports if exports is not None else patched.get("exports")
    )
    current_render_options = (
        patched.get("render_options")
        if isinstance(patched.get("render_options"), dict)
        else {}
    )
    explicit_key_payload = patched.get("explicit_render_option_keys")
    explicit_keys = (
        {str(key) for key in explicit_key_payload if str(key) in current_render_options}
        if isinstance(explicit_key_payload, list | tuple | set)
        else set(current_render_options)
    )
    clear_keys = set(
        normalize_clear_render_options(
            clear_render_options,
            template=effective_template,
        )
    )
    explicit_keys -= clear_keys
    current_render_options = {
        key: value
        for key, value in current_render_options.items()
        if key not in clear_keys
    }
    normalized_patch = normalize_render_options(
        render_options,
        template=effective_template,
    )
    selected_series = _selected_series_labels(series_order)
    explicit_order = _selected_series_labels(normalized_patch.get("series_order"))
    explicit_include = _selected_series_labels(normalized_patch.get("series_include"))
    if not selected_series:
        selected_series = explicit_order or explicit_include
    if selected_series:
        normalized_patch["series_order"] = selected_series
        if explicit_include:
            normalized_patch["series_include"] = explicit_include
        else:
            normalized_patch["series_include"] = selected_series
    explicit_keys.update(normalized_patch)

    merged_render_options = {**current_render_options, **normalized_patch}
    merged_render_options = normalize_render_options(
        merged_render_options,
        template=effective_template,
    )

    patched["exports"] = selected_exports
    if selected_series:
        patched["series_order"] = selected_series
        synced_study_model = sync_study_model_samples(
            patched.get("study_model")
            if isinstance(patched.get("study_model"), dict)
            else None,
            sample_order=selected_series,
        )
        if isinstance(synced_study_model, dict):
            patched["study_model"] = synced_study_model
    if merged_render_options:
        patched["render_options"] = merged_render_options
        patched["explicit_render_option_keys"] = sorted(
            key for key in explicit_keys if key in merged_render_options
        )
    else:
        patched.pop("render_options", None)
        patched["explicit_render_option_keys"] = []
    if split_policy is not None:
        normalized_split_policy = normalize_split_policy(split_policy)
        if normalized_split_policy is not None:
            patched["split_policy"] = normalized_split_policy

    note = (review_note or "").strip()
    if note:
        notes = (
            patched.get("review_notes")
            if isinstance(patched.get("review_notes"), list)
            else []
        )
        patched["review_notes"] = [*notes, f"GUI refine: {note}"]
    return patched


__all__ = [
    "VEUSZ_IMPLEMENTED_TEMPLATE_IDS",
    "apply_request_patch",
    "normalize_clear_render_options",
    "normalize_exports",
    "normalize_render_options",
]
