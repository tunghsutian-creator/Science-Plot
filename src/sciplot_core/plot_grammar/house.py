"""Resolve the current pinned style and record each visual channel."""

from copy import deepcopy
import math
from typing import Any

from sciplot_core.rendering_contract import (
    contract_value,
    require_binding,
    resolved_style_provenance,
)
from sciplot_core.rendering_contract.projection import validate_polygon_opacity
from sciplot_core.plot_document.errors import fail
from .styles import resolve_style


def series_layers(layers):
    """Evidence-only inputs keep their data but consume no display palette slot."""
    index = 0
    components = {}
    for layer in layers:
        if "palette_slot" in layer:
            yield layer["palette_slot"], layer
            continue
        if "condition_name" in layer:
            yield components.setdefault(layer["condition_name"], len(components)), layer
            continue
        if "stack_component" in layer:
            yield components.setdefault(layer["stack_component"], len(components)), layer
            continue
        yield index, layer
        if layer.get("visible", True):
            index += 1


class StyleResolver:
    def __init__(self, spec: dict[str, Any]) -> None:
        self.binding = spec.get("rendering_contract")
        self.trace: dict[str, Any] = {}
        self.snapshot = None
        if self.binding is not None:
            self.snapshot = require_binding(self.binding)
            self.trace["rendering:algorithm_binding"] = {
                "algorithm_id": self.snapshot["properties"]["axis.log_minor_algorithm"],
                "rendering_contract": self.binding,
                "source": "current house minor-tick contract",
            }

    def resolve(
        self,
        identity: str,
        kind: str,
        scopes: list[dict[str, Any]],
        override: dict[str, Any],
        *,
        index: int = 0,
        statistical: bool = False,
        scope_names: list[str] | None = None,
    ) -> dict[str, Any]:
        if self.binding is None:
            return resolve_style(kind, scopes, override, index=index)
        trace = {
            key: {**record, "source": "RenderingStyleContract"}
            for key, record in resolved_style_provenance(
                kind, series_index=index, binding=self.binding, statistical=statistical
            ).items()
        }
        result = {k: deepcopy(v["value"]) for k, v in trace.items()}
        names = scope_names or [
            "project theme",
            "figure override",
            "view override",
            "layer override",
        ]
        for number, scope in enumerate(scopes):
            for key, value in scope.get(kind, {}).items():
                result[key] = deepcopy(value)
                trace[key] = {"value": value, "source": names[number]}
        for key, value in override.items():
            result[key] = deepcopy(value)
            trace[key] = {"value": value, "source": "object override", "semantic_id": identity}
        if kind == "polygon":
            validate_polygon_opacity(result["fill_opacity"], self.binding)
        for key, value in result.items():
            if "color" in key:
                result[key] = value.lower()
                trace[key]["value"] = result[key]
        self.trace[identity] = trace
        return result


def resolved_layout_input(spec: dict[str, Any]) -> tuple[dict[str, Any], dict[str, float] | None]:
    if "rendering_contract" not in spec:
        return spec["layout"], None
    binding = spec["rendering_contract"]

    def value(key: str) -> Any:
        return contract_value(key, binding=binding)

    multi = spec["composition"]["kind"] != "single"
    if multi and "composition_policy" not in spec:
        fail(
            "figure_composition_policy_missing",
            "Multi-panel house figures require a separate composition policy.",
            "/composition_policy",
            "policy_identity",
        )
    width, height = float(value("canvas.width_mm")), float(value("canvas.height_mm"))
    gap_x = gap_y = 0.0
    if multi:
        require_binding(spec["composition_policy"])
        gap_x = float(contract_value("gap_x_mm", spec["composition_policy"]))
        gap_y = float(contract_value("gap_y_mm", spec["composition_policy"]))
    # Every supplied number is an explicit layout override. Omission uses the
    # pinned house panel, never an unrecorded beautification heuristic.
    rows, columns = spec["composition"]["rows"], spec["composition"]["columns"]
    defaults: dict[str, Any] = {
        "width_mm": columns * width + (columns - 1) * gap_x,
        "height_mm": rows * height + (rows - 1) * gap_y,
        "gap_x_mm": gap_x,
        "gap_y_mm": gap_y,
        "outer_margins_mm": {side: 0.0 for side in ("left", "right", "top", "bottom")},
        "panel_min_height_mm": height,
        "panel_label_height_mm": 0.0,
    }
    defaults.update(deepcopy(spec["layout"]))
    defaults.pop("resolved_margins_mm", None)
    margins = {
        side: float(value("frame." + side + "_mm")) for side in ("left", "right", "top", "bottom")
    }
    return defaults, margins


def axis_flow(
    axis: dict[str, Any],
    scale: dict[str, Any],
    resolver: StyleResolver,
    *,
    explicit_labels: bool = False,
    readable_log: bool = False,
) -> None:
    assert resolver.binding is not None
    major_ticks = tuple(axis["ticks"])
    from sciplot_core.rendering_contract.current_ticks import log_minor_ticks

    minors = log_minor_ticks(
        *scale["domain"],
        scale=scale["transform"],
        major_ticks=major_ticks,
        multipliers=tuple(contract_value("axis.log_minor_multipliers", resolver.binding)),
    )
    if "coupled_x" in axis and axis["coupled_x"]["transform"] != "affine":
        minors = []
    elif scale["transform"] == "linear" and (not explicit_labels or "coupled_x" in axis):
        minors = [(x + y) / 2 for x, y in zip(major_ticks, major_ticks[1:], strict=False)]
    if not major_ticks:
        minors = []
    elif scale["transform"] == "log":
        minors = [
            t
            for t in minors
            if 10.0 ** math.floor(math.log10(t)) >= major_ticks[0]
            and 10.0 ** (1 + math.floor(math.log10(t))) <= major_ticks[-1]
        ]
    if not minors:
        axis["style"]["minor_ticks_visible"] = False
    decades = scale["transform"] == "log" and all(
        value > 0 and math.isclose(math.log10(value), round(math.log10(value)), abs_tol=1e-10)
        for value in major_ticks
    )
    axis.update(
        text_layout="axis-metric-flow",
        tick_notation=axis["style"].get(
            "tick_notation",
            "power10"
            if decades
            or (
                scale["transform"] == "log"
                and not (readable_log and all(0.01 <= t <= 1000 for t in major_ticks))
                and all(
                    len(f"{t:.3g}") <= 6 and math.isclose(float(f"{t:.3g}"), t) for t in major_ticks
                )
            )
            else "general",
        ),
        minor_ticks=minors,
    )
    if explicit_labels:
        axis["tick_notation"] = "labels"
        resolver.trace[axis["id"] + ":tick_labels"] = {
            "value": axis["tick_labels"],
            "source": "object override",
        }
    if "label_runs" in axis:
        resolver.trace[axis["id"] + ":label_runs"] = {
            "value": axis["label_runs"],
            "source": "object override",
        }
    trace = resolver.trace[axis["id"]]["minor_tick_count"]
    if scale["transform"] == "log" and trace["source"] == "RenderingStyleContract":
        axis["style"]["minor_tick_count"] = int(
            contract_value("axis.log_minor_tick_count", resolver.binding)
        )
        trace.update(
            value=resolver.snapshot["properties"]["axis.log_minor_tick_count"],
            contract_property="axis.log_minor_tick_count",
        )
    resolver.trace[axis["id"] + ":tick_policy"] = {
        "tick_notation": axis["tick_notation"],
        "minor_ticks": axis["minor_ticks"],
        "source": resolver.trace[axis["id"]]
        .get("tick_notation", {})
        .get("source", "scale notation policy"),
        "algorithm_binding": resolver.trace["rendering:algorithm_binding"],
    }
