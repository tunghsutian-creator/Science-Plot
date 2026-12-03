"""Exact style capabilities of already represented source-bound line/point marks."""
from typing import Any, NamedTuple

from sciplot_core.plot_grammar.house import StyleResolver
from sciplot_core.plot_grammar.styles import POINT_MARKER_DENSITY as POINT_MARKER_DENSITY
from sciplot_core.plot_ir.figure_document import figure_spec


LINE_COLOR = "style.line.color"
LINE_WIDTH = "style.line.width_pt"
LINE_STYLE_PROPERTIES = (LINE_COLOR, LINE_WIDTH)
POINT_COLOR = "style.point.color"
POINT_MARKER = "style.point.marker"
POINT_MARKER_THIN_FACTOR = "style.point.marker_thin_factor"
POINT_MARKER_OPACITY = "style.point.marker_opacity"
POINT_STYLE_PROPERTIES = (POINT_COLOR, POINT_MARKER, POINT_MARKER_DENSITY, POINT_MARKER_THIN_FACTOR, POINT_MARKER_OPACITY)
CURVE_STYLE_FIELDS = {LINE_COLOR: ("line", "line_color"), LINE_WIDTH: ("line", "line_width_pt"),
                      POINT_COLOR: ("point", "marker_color"), POINT_MARKER: ("point", "marker"),
                      POINT_MARKER_DENSITY: ("point", "marker_density"),
                      POINT_MARKER_THIN_FACTOR: ("point", "marker_thin_factor"),
                      POINT_MARKER_OPACITY: ("point", "marker_opacity")}
Targets = dict[str, tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]


def _is_raw_measurement(document: dict[str, Any], spec: dict[str, Any]) -> bool:
    science = document["scientific"]
    provenance = science["provenance"]
    rule = provenance["managed"].get("rule_id")
    if rule == "ordinary_xy":
        return True
    task = provenance.get("binding", {}).get("semantic_task", {})
    return (rule in {"dsc_curve", "ftir_spectrum"} and task.get("resolution", {}).get("rule_id") == rule
            and all("display_stack" not in view for view in spec["views"])
            and all(node["kind"] in {"select", "rename", "row_slice", "convert_unit"} for node in science["transforms"]))


def _curve_mark_targets(document: dict[str, Any], spec: dict[str, Any], kind: str,
                        rule_ids: tuple[str, ...] | None) -> Targets:
    if rule_ids is None:
        if not _is_raw_measurement(document, spec):
            return {}
    elif document["scientific"]["provenance"]["managed"].get("rule_id") not in rule_ids:
        return {}
    # Only bound point rendering represents the marker density/opacity contract.
    if kind == "point" and "rendering_contract" not in spec:
        return {}
    return {layer["id"]: (view, layer, matches[0])
            for view in spec["views"] for layer in view["layers"]
            if layer["role"] == "measurement" and all(mark["type"] in {"line", "point"} for mark in layer["marks"])
            and len(matches := [mark for mark in layer["marks"] if mark["type"] == kind]) == 1}


def line_style_targets(document: dict[str, Any], spec: dict[str, Any], *,
                       rule_ids: tuple[str, ...] | None = None) -> Targets:
    return _curve_mark_targets(document, spec, "line", rule_ids)


def point_marker_targets(document: dict[str, Any], spec: dict[str, Any], *,
                         rule_ids: tuple[str, ...] | None = None) -> Targets:
    return _curve_mark_targets(document, spec, "point", rule_ids)


class CurveStyle(NamedTuple):
    view_id: str
    mark: dict[str, Any]
    value: Any
    visible_line: bool


def supported_curve_styles(document: dict[str, Any], spec: dict[str, Any], *,
                           include_ftir_stack: bool = False) -> dict[str, dict[str, CurveStyle]]:
    """Read resolved native values from the one house resolver, without compiling."""
    lines, points = line_style_targets(document, spec), point_marker_targets(document, spec)
    if include_ftir_stack and not lines:
        from sciplot_core.plot_document.ftir_stack import ftir_stack_layers

        layers = ftir_stack_layers(document, spec)
        if layers:
            view, = spec["views"]
            lines = {key: (view, layer, layer["marks"][0]) for key, layer in layers.items()}
    if not (lines or points):
        return {}
    from .legend_intent import ordinary_line_view

    resolver = StyleResolver(spec)
    physical = ordinary_line_view(document, spec) is not None
    targets = {}
    for kind, marks in (("line", lines), ("point", points)):
        for target, (view, layer, mark) in marks.items():
            scopes = [spec["theme"]["project"], spec["theme"]["figure"], view["style"], layer["style"]]
            resolved = resolver.resolve(mark["id"], kind, scopes, mark["style"], index=view["layers"].index(layer))
            props = targets.setdefault(target, {})
            visible_line = (props[LINE_COLOR].visible_line if LINE_COLOR in props else kind == "point" and any(
                other["type"] == "line"
                and resolver.resolve(other["id"], "line", scopes, other["style"], index=view["layers"].index(layer)).get("line_opacity", 1) > 0
                for other in layer["marks"]
            ))
            for prop, (mark_type, field) in CURVE_STYLE_FIELDS.items():
                # An explicitly separate marker fill is not representable as one color.
                if mark_type != kind or prop == POINT_COLOR and "marker_fill_color" in resolved:
                    continue
                if prop == POINT_MARKER_DENSITY and not (physical and visible_line):
                    continue
                value = resolved.get(field, "manual") if prop == POINT_MARKER_DENSITY else resolved[field]
                props[prop] = CurveStyle(view["id"], mark, value,
                                         resolved.get("line_opacity", 1) > 0 if kind == "line" else visible_line)
    return targets


def measured_curve_styles(document: dict[str, Any], spec: dict[str, Any] | None = None, *,
                          include_ftir_stack: bool = False) -> dict[str, dict[str, Any]]:
    """Per measured layer, only the typed literal fields that can be applied back."""
    return {target: {prop: info.value for prop, info in fields.items()}
            for target, fields in supported_curve_styles(
                document, figure_spec(document) if spec is None else spec, include_ftir_stack=include_ftir_stack).items()}
