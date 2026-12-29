"""Compare actual sample inks and independent quantitative scales, without changing either."""

from collections import defaultdict
from itertools import combinations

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


def audit(doc):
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
        key = (view["rule_id"], scale["quantity"], scale["unit"])
        axes[key].setdefault((panel, vid, scale["id"], max(scale["domain"])), set()).add(sid)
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
    for (rule, quantity, unit), groups in axes.items():
        for ((a, va, _, x), left), ((b, vb, _, y), right) in combinations(groups.items(), 2):
            if (
                a == b
                or not left.isdisjoint(right)
                or min(x, y) <= 0
                or max(x, y) <= 1.5 * min(x, y)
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
