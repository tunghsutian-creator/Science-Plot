"""Resolve a new view once. Replaying a bound figure never consults these defaults."""

from math import sqrt

RESPONSES = {
    "tan",
    "relaxation_modulus",
    "normalized_modulus",
    "norm",
    "g1",
    "g2",
    "gstar",
    "eta",
    "e1",
    "e2",
    "estar",
    "viscosity",
    "creep_compliance",
    "stress",
}


def display(name, axes, series, options):
    if not (name.startswith(("rheology_", "dma_")) or name == "steady_shear_viscosity"):
        return
    if (
        "y_scale" in options
        or any(
            "y" in options.get(k, {})
            for k in ("limits", "ticks")
            if isinstance(options.get(k), dict)
        )
        or any("y_limits" in link for link in options.get("links", []))
    ):
        return
    coord = axes["y"]
    if (
        coord["quantity"] not in RESPONSES
        or not set(coord.get("quantity_members", [])) <= RESPONSES
    ):
        return
    values = [v for s in series for v in s["y"]["values"] if v is not None]
    if (
        not values
        or min(values) <= 0
        or any(
            v is not None and v <= 0
            for s in series
            for key in ("y_low", "y_high")
            if key in s
            for v in s[key]["values"]
        )
    ):
        return
    if max(values) / min(values) >= sqrt(1000):
        coord["scale"] = "log"


def _segments(fig, layer, src, scales):
    """Finite visible segments in axis space. Do not connect separate instrument runs."""
    from sciplot_core.plot_grammar.mark_geometry import fraction
    from sciplot_core.foundation.rectangle_geometry import clip_segment
    from .display_gaps import flagged

    xs, ys = (scales[layer[d + "_scale"]] for d in "xy")
    cols = fig["datasets"][layer["dataset_id"]]["columns"]
    x, y = (cols[layer["mappings"][d]]["values"] for d in "xy")
    flags = flagged(src)
    segments = []
    prev = None
    for i, (a, b) in enumerate(zip(x, y, strict=True)):
        if (
            i in flags
            or a is None
            or b is None
            or (xs["transform"] == "log" and a <= 0)
            or (ys["transform"] == "log" and b <= 0)
        ):
            prev = None
            continue
        point = fraction(a, xs), fraction(b, ys)
        if prev is not None and (part := clip_segment(prev, point, [0, 0, 1, 1])):
            p, q = sorted(part)
            if q[0] > p[0]:
                segments.append((p, q))
        prev = point
    return sorted(segments)


def _crosses(left, right):
    """Sweep the common x intervals, including intersections exactly on a measured vertex."""

    def height(seg, x):
        (x0, y0), (x1, y1) = seg
        return y0 + (x - x0) / (x1 - x0) * (y1 - y0)

    i = j = 0
    previous = None
    sign = 0
    while i < len(left) and j < len(right):
        a, b = left[i], right[j]
        lo, hi = max(a[0][0], b[0][0]), min(a[1][0], b[1][0])
        if lo < hi:
            if previous != lo:
                sign = 0
            for x in [lo, hi]:
                delta = height(a, x) - height(b, x)
                if abs(delta) > 1e-10:
                    if sign * delta < 0:
                        return True
                    sign = delta
            previous = hi
        i += a[1][0] <= b[1][0]
        j += a[1][0] >= b[1][0]
    return False


def encode_curves(fig, definition, doc):
    """Materialize print-safe redundancy only on default, quantitative curve views."""
    from itertools import combinations
    from sciplot_core.plot_grammar.house import StyleResolver, series_layers
    from sciplot_core.rendering_contract.registry import unified
    from . import accessibility_review, color_review

    spec = fig["spec"]
    if not unified(spec["rendering_contract"]):
        return
    scales = {s["id"]: s for s in spec["scales"]}
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    new_linked = False
    authored = {v["id"]: v for v in definition["views"]}
    origins = fig.get("declaration", {}).get("preference_origin", {})
    for view in spec["views"]:
        name = view["id"].removeprefix("view:")
        opts = authored.get(name, {})
        if (
            len(view["layers"]) < 3
            or {"marks", "marker_every"} & opts.keys()
            or opts.get("line_only")
            or {"marks", "marker.thin_factor"} & origins.get(name, {}).keys()
            or {
                "waterfall",
                "display_stack",
                "continuous",
                "coordinate",
                "trajectory",
                "mirror_side",
                "reference_track",
            }
            & view.keys()
        ):
            continue
        resolver = StyleResolver(spec)
        curves = []
        for i, layer in series_layers(view["layers"]):
            src = sources[layer["dataset_id"]]
            if (
                layer["role"] != "measurement"
                or not layer.get("visible", True)
                or "series_role" in src
                or "condition_name" in layer
                or "statistic_id" in src
                or any(
                    scales[layer[d + "_scale"]]["quantity"] in {"category", "layout", "index"}
                    for d in "xy"
                )
                or not any(m["type"] == "line" for m in layer["marks"])
            ):
                continue
            marks = dict(color_review.resolved_marks(resolver, spec, view, i, layer))
            line = marks["line"]
            if line[0].get("interpolation", "linear") != "linear" or line[0].get("area_fill"):
                continue
            ink = accessibility_review.series(layer, src, {"line": line}, {})
            if ink and ink.pattern:
                curves.append((layer, src, ink))
        if len(curves) < 3:
            continue
        if not any(accessibility_review.review(view, spec["guides"], [c[2] for c in curves])):
            paths = [_segments(fig, layer, src, scales) for layer, src, _ in curves]
            if not any(_crosses(a, b) for a, b in combinations(paths, 2)):
                continue
        for layer, src, ink in curves:
            points = next((m for m in layer["marks"] if m["type"] == "point"), None)
            if points is None:
                new_linked |= "link" in src
                points = dict(
                    type="point", id=f"{layer['id']}:point:1", style={"marker_color": ink.color}
                )
                profile = fig["sample_contract"].get(src.get("sample_id"), {})
                if "marker" in profile:
                    points["style"]["marker"] = profile["marker"]
                layer["marks"].insert(
                    next(i for i, m in enumerate(layer["marks"]) if m["type"] == "line") + 1, points
                )
            points["style"].update(marker_density="physical", marker_thin_factor=1)
            points["sparse"] = True
    if new_linked:
        from .paper_style import style_panel

        style_panel(fig, doc["paper"]["samples"], restyle=True)
