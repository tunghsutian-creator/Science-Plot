"""Pure reproducible observed-peak evidence over audited series values."""

from __future__ import annotations

from typing import Any

from sciplot_core.plot_ir.observed_extrema import METHOD, PeakInputError, observed_extrema, peak_bounds
from sciplot_core.studio_core.annotation_schema import AnnotationOperationError
from sciplot_core.studio_core.annotation_axes import axis_unit, require_scope
from sciplot_core.studio_core.document_edit_state import value_digest
from sciplot_core.studio_core.series_presentation import selected_series_order


def peak_candidates_for_spec(
    spec: dict[str, Any], *, object_path: str, window: dict[str, Any], polarity: str,
) -> list[dict[str, Any]]:
    require_scope(spec)
    try:
        bounds = peak_bounds(window, polarity)
    except PeakInputError as exc:
        raise AnnotationOperationError(exc.reason, str(exc)) from exc
    if window["unit"] != axis_unit(spec, "x"):
        raise AnnotationOperationError("unit_mismatch", "Use the exact inspected x-axis unit.")
    matches = [item for item in spec["series"]
               if object_path == f"/page1/graph1/{item['name']}"]
    if len(matches) != 1 or matches[0].get("presentation_kind") != "curve":
        raise AnnotationOperationError("ambiguous_anchor", "Select one uniquely bound ordinary curve.")
    item = matches[0]
    if item["label"] not in selected_series_order(spec):
        raise AnnotationOperationError("anchor_not_visible", "The selected source series is excluded from this figure.")
    x, y = item["x_values"], item["y_values"]
    signature = value_digest({key: item[key] for key in
                              ("name", "label", "x_name", "y_name", "x_values", "y_values", "source_artifacts")})
    candidates = []
    try:
        for i in observed_extrema(x, y, bounds, polarity):
            if any(not min(spec["axes"][axis]["min"], spec["axes"][axis]["max"]) <= value <=
                   max(spec["axes"][axis]["min"], spec["axes"][axis]["max"])
                   for axis, value in (("x", x[i]), ("y", y[i]))):
                continue
            candidate = {
                "kind": "sciplot_observed_peak", "version": 1,
                "object_path": object_path, "sample": item["label"],
                "series_signature": signature, "window": window, "polarity": polarity,
                "method": METHOD, "point_index": i,
                "x": float(x[i]), "y": float(y[i]),
                "x_unit": axis_unit(spec, "x"), "y_unit": axis_unit(spec, "y"),
            }
            candidate["candidate_id"] = value_digest(candidate)
            candidates.append(candidate)
    except PeakInputError as exc:
        raise AnnotationOperationError(exc.reason, str(exc)) from exc
    return candidates


def validate_peak_candidate(spec: dict[str, Any], candidate: Any) -> dict[str, Any]:
    if not isinstance(candidate, dict):
        raise AnnotationOperationError("invalid_peak_candidate", "Use a candidate returned by peak inspection.")
    try:
        candidates = peak_candidates_for_spec(
            spec, object_path=candidate["object_path"], window=candidate["window"],
            polarity=candidate["polarity"],
        )
    except KeyError as exc:
        raise AnnotationOperationError("invalid_peak_candidate", "Peak evidence is incomplete.") from exc
    evidence = {k: v for k, v in candidate.items() if k not in {"document_sha256", "figure_id"}}
    if evidence not in candidates:
        raise AnnotationOperationError("anchor_missing", "Observed peak evidence no longer matches this exact source series.")
    return evidence

