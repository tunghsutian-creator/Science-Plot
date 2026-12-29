"""Compare actual sample inks and independent quantitative scales, without changing either."""

from collections import defaultdict
from itertools import combinations
from math import log10

from sciplot_core.current.series import clipping_notices
from sciplot_core.current.scale_groups import groups as scale_groups

from sciplot_core.current.samples import identity
from sciplot_core.current.color_review import resolved_marks
from sciplot_core.plot_grammar.house import StyleResolver, series_layers
from sciplot_core.rendering_contract.registry import unified

DRIFT = "cross_panel_sample_color_drift"
SCALE = "cross_panel_scale_mismatch"
PRIMARY = {
    "line": "line_color",
    "bar": "border_color",
    "boxplot": "border_color",
    "point": "marker_color",
    "stick": "line_color",
}


def observations(doc):
    for fig in doc["figures"]:
        spec = fig["spec"]
        if not unified(spec["rendering_contract"]):
            continue
        sources = {s["dataset_id"]: s for s in fig["sources"]}
        resolver = StyleResolver(spec)
        scales = {s["id"]: s for s in spec["scales"]}
        for view in spec["views"]:
            if view.get("zoom_of") or view.get("reference_track") or view.get("continuous"):
                continue
            for i, layer in series_layers(view["layers"]):
                src = sources.get(layer["dataset_id"], {})
                sid = identity(src.get("sample_id"))
                if (
                    not sid
                    or not layer.get("visible", True)
                    or layer["role"] != "measurement"
                    or "series_role" in src
                ):
                    continue
                if doc.get("paper", {}).get("samples", {}).get(sid, {}).get("role") == "reference":
                    continue
                link = src.get("link", {})
                if (
                    "condition_name" in layer
                    or "stack_component" in layer
                    or link.get("condition") is not None
                    or link.get("group_styles")
                    or link.get("legend_mode") == "overview"
                ):
                    continue
                marks = dict(resolved_marks(resolver, spec, view, i, layer))
                color = next(
                    (
                        marks[k][1][channel].lower()
                        for k, channel in PRIMARY.items()
                        if k in marks and channel in marks[k][1]
                    ),
                    None,
                )
                if color:
                    yield fig["name"], sid, color, view, scales[layer["y_scale"]]


def _axis_span(domain, log):
    lo, hi = domain
    return log10(hi) - log10(lo) if log else hi - lo


def _coverage(fig, view, scale, domain):
    """Compare measured span in plot space, excluding uncertainty caps and guides."""
    dim = scale["dimension"]
    log = scale["transform"] == "log"
    lo, hi = domain
    bottom, top = hi, lo
    for layer in view["layers"]:
        if (
            layer[dim + "_scale"] != scale["id"]
            or not layer.get("visible", True)
            or layer["role"] == "guide"
        ):
            continue
        field = layer["mappings"].get(dim)
        if not field:
            continue
        col = fig["datasets"][layer["dataset_id"]]["columns"][field]
        for value in col["values"]:
            if value is not None:
                bottom = min(bottom, value)
                top = max(top, value)
        for mark in layer["marks"]:
            if mark["type"] == "bar" and dim == "y" and not log:
                bottom = min(bottom, mark["baseline"])
                top = max(top, mark["baseline"])
    full = _axis_span(domain, log)
    occupied = _axis_span((max(bottom, lo), min(top, hi)), log) if bottom < hi and top > lo else 0
    return occupied / full, full - occupied if log else 0


def _axis_notices(doc, figures):
    for fig in figures.values():
        yield from clipping_notices(fig)
    if not doc.get("paper", {}).get("scale_groups"):
        return
    for family, name, _, members, _ in scale_groups(doc):
        if family != "scale_groups":
            continue
        for m in members:
            if m.fig["name"] not in figures:
                continue
            scale = m.item
            fraction, blank = _coverage(m.fig, m.view, scale, scale["domain"])
            if fraction < 0.35 or blank >= 1.5:
                yield dict(
                    code="scale_group_compression",
                    status="warning",
                    group=name,
                    panels=[m.fig["name"]],
                    view=m.view["id"].removeprefix("view:"),
                    axis=scale["dimension"],
                    fraction=round(fraction, 5),
                    blank_decades=round(blank, 5),
                    message=f"{m.fig['name']} uses {fraction:.1%} of the shared {scale['dimension']} range. Consider unlinking this panel from scale_groups.{name}.",
                )


def audit(doc, *, full_doc=None):
    figures = {f["name"]: f for f in doc["figures"]}
    yield from _axis_notices(full_doc or doc, figures)
    details = {}
    inks = defaultdict(dict)
    axes = defaultdict(dict)
    locks = {
        (t["panel"], t["view"])
        for group in doc.get("paper", {}).get("scale_groups", {}).values()
        for t in group["targets"]
        if t.get("axis") == "y"
    }
    for panel, sid, color, view, scale in observations(doc):
        inks[sid].setdefault(panel, color)
        vid = view["id"].removeprefix("view:")
        if (panel, vid) in locks or scale["quantity"] in {"category", "index", "layout", "sample"}:
            continue
        key = (
            view["rule_id"],
            scale["quantity"],
            scale["unit"],
            scale["transform"],
            scale["direction"],
        )
        ref = (panel, vid, scale["id"])
        details[ref] = view, scale
        axes[key].setdefault(ref, set()).add(sid)
    for sid, panels in inks.items():
        first = next(iter(panels))
        for name, actual in panels.items():
            if actual != panels[first]:
                yield dict(
                    code=DRIFT,
                    sample_id=sid,
                    panels=[first, name],
                    colors=[panels[first], actual],
                    message=f"{sid} uses {panels[first]} in {first} and {actual} in {name}. Check the override against paper.samples.",
                )
    for (rule, quantity, unit, transform, _), groups in axes.items():
        for (first_ref, left), (second_ref, right) in combinations(groups.items(), 2):
            a, va, _ = first_ref
            b, vb, _ = second_ref
            if a == b or not left.isdisjoint(right):
                continue
            first_view, first_scale = details[first_ref]
            second_view, second_scale = details[second_ref]
            d1, d2 = first_scale["domain"], second_scale["domain"]
            x, y = d1[1], d2[1]
            if min(x, y) <= 0 or not 1.5 < max(x, y) / min(x, y) <= 4:
                continue
            if transform == "log" and abs(_axis_span(d1, True) - _axis_span(d2, True)) >= 1.5:
                continue
            shared = [min(d1[0], d2[0]), max(x, y)]
            if any(
                _coverage(figures[panel], view, scale, shared)[0] < 0.4
                for panel, view, scale in (
                    (a, first_view, first_scale),
                    (b, second_view, second_scale),
                )
            ):
                continue
            yield dict(
                code=SCALE,
                panels=[a, b],
                views=[va, vb],
                rule_id=rule,
                quantity=quantity,
                unit=unit,
                upper_limits=[x, y],
                message=f"{a} and {b} use different upper limits for {quantity} ({x:g}, {y:g} {unit}). Compare in one view or link the y axes with scale_groups.",
            )


def by_panel(doc, changed):
    result = defaultdict(list)
    for warning in audit(doc):
        for name in reversed(warning["panels"]):
            if name in changed:
                result[name].append(warning)
                break
    return result
