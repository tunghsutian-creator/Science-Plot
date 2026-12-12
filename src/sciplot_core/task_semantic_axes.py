"""Explicit ordinary axis transforms using the existing central domain policy."""
import math
from copy import deepcopy
from typing import Any, NoReturn

from sciplot_core.plot_grammar.domain_values import nonnegative_minimum, numeric_axis
from sciplot_core.task_errors import TaskControlError


def _error(code: str, message: str, **facts: Any) -> NoReturn:
    error = TaskControlError(code, message)
    error.issues = [{"path": "/intent", "constraint": code, **facts}]
    error.repair = {"action": "revise_intent", "message": "Preserve all original observations. Correct the requested axis or exact column binding in this same draft; no nonpositive or missing point is removed to satisfy a log axis."}
    raise error


def frequency_coordinate(role: str, coordinate: dict[str, Any], unit: str) -> dict[str, Any]:
    """Resolve registered frequency defaults once, respecting explicit axes."""
    from sciplot_core.materials_rules.unit_formatting import format_unit_label
    from sciplot_core.policy.axis_defaults import RHEOLOGY_FREQUENCY_X_LABEL
    from sciplot_core.source_tables.text_normalization import normalize_label

    quantity = coordinate["quantity"]
    if role == "x" and quantity == "angular_frequency":
        label = RHEOLOGY_FREQUENCY_X_LABEL if unit == "rad/s" else "f (Hz)" if unit == "Hz" else f"Angular Frequency ({format_unit_label(unit)})"
    else:
        from sciplot_core.policy.curve_titles import RHEOLOGY_SYMBOLS

        label = RHEOLOGY_SYMBOLS.get(quantity) or normalize_label(quantity.replace("_", " "))
        if unit and unit != "1":
            label += " (" + format_unit_label(unit) + ")"
    return {**coordinate, "scale": coordinate.get("scale", "linear" if quantity in {"loss_factor", "temperature"} else "log"),
            "direction": coordinate.get("direction", "ascending"), "label": label}


def resolve_coordinate(rule_id: str, role: str, coordinate: dict[str, Any], unit: str) -> dict[str, Any]:
    """Apply the selected experiment's axis policy only to its own quantities."""
    from sciplot_core.materials_rules.catalog import get_rule

    resolved = {**deepcopy(coordinate), "unit": unit}
    scale, direction = "linear", "ascending"
    if rule_id != "ordinary_xy" and role in {"x", "y"}:
        rule = get_rule(rule_id)
        if rule.scientific_source_adapter == "rheology_frequency":
            return frequency_coordinate(role, resolved, unit)
        axis = rule.x_axis if role == "x" else rule.y_axis
        if axis.matches_quantity(coordinate["quantity"]):
            scale = axis.scale
            direction = "descending" if axis.reverse else "ascending"
            from sciplot_core.policy.curve_titles import plain_axis_title

            if role == "x" and coordinate["quantity"] == "angular_frequency":
                resolved["label"] = frequency_coordinate(role, resolved, unit)["label"]
            elif unit == axis.canonical_unit or (
                role == "y" and (rule_id.startswith("dma_") or rule_id.startswith("rheology_"))
            ):
                resolved["label"] = plain_axis_title(rule_id, role, axis.canonical_label, axis.display_label, unit)
    resolved.setdefault("scale", scale)
    resolved.setdefault("direction", direction)
    return resolved


def ordinary_axis(role: str, coordinate: dict[str, Any], unit: str, values: list[float], *,
                  relative_constant_span: bool = False) -> tuple[list[float], list[float], str, str]:
    label_unit = "°C" if unit == "C" and coordinate["quantity"] == "temperature" else unit
    label = coordinate.get("label") or coordinate["quantity"].replace("_", " ").title() + (f" ({label_unit})" if unit else "")
    transform = coordinate.get("scale", "linear")
    finite = [value for value in values if math.isfinite(value)]
    if not finite:
        _error("semantic_empty_coordinate", "The selected coordinate has no finite observations.")
    if transform == "log" and any(not math.isfinite(value) or value <= 0 for value in values):
        _error("semantic_log_domain", "Logarithmic axes require every original mapped observation to be positive and finite; no point is dropped or shifted.", role=role)
    try:
        domain, ticks = numeric_axis(finite, quantity=coordinate["quantity"], transform=transform,
            dimension="x" if role == "x" else "y", minimum=coordinate.get("minimum"), maximum=coordinate.get("maximum"),
            relative_constant_span=relative_constant_span)
    except (ValueError, OverflowError) as exc:
        _error("semantic_log_domain" if transform == "log" else "semantic_invalid_domain", str(exc), role=role)
    return domain, ticks, label, transform


def axis_spec(role: str, coordinate: dict[str, Any], side: str, unit: str, values: list[float],
              raw_plan: dict[str, Any], *, relative_constant_span: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    effective = coordinate
    automatic_zero = raw_plan.get("rule_id") == "xrd_pattern" and "minimum" not in coordinate
    if automatic_zero:
        minimum = nonnegative_minimum(values)
        if minimum is not None:
            effective = {**coordinate, "minimum": minimum}
    domain, ticks, label, scale_transform = ordinary_axis(role, effective, unit, values, relative_constant_span=relative_constant_span)
    scale = {"id": "scale:" + role, "dimension": "x" if role == "x" else "y", "transform": scale_transform,
                   "domain": domain, "unit": unit, "quantity": coordinate["quantity"], "direction": coordinate.get("direction", "ascending"),
                   "domain_rule": {name: ({"mode": "fixed", "value": coordinate[name]} if name in coordinate
                                         else {"mode": "auto_zero_if_nonnegative" if name == "minimum" and automatic_zero else "auto"})
                                   for name in ("minimum", "maximum")} | ({"empty_log_ticks": coordinate["empty_log_ticks"]}
                                                                              if "empty_log_ticks" in coordinate else {}),
                   **({"quantity_members": deepcopy(coordinate["quantity_members"])} if "quantity_members" in coordinate else {})}
    label = raw_plan.get("axis_labels", {}).get(role, label)
    qualitative_y = role == "y" and raw_plan.get("show_y_ticks") is False
    axis = {"id": "axis:" + role, "scale_id": "scale:" + role, "side": side,
                 "label": label, "visible": True, "label_visible": True,
                 "ticks": [] if qualitative_y else ticks, "ticks_mode": "fixed" if qualitative_y else "automatic",
                 "style": {"minor_ticks_visible": False} if qualitative_y else {}}
    return scale, axis
