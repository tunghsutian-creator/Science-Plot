"""Measure submitted marks and crop the actual PDF, with or without a trial."""

from .prepare import only_keys


class NoRegion(ValueError):
    """The target has no visible bounds on this page."""


def _warnings(scene, report):
    return [
        [
            w["code"],
            scene.alias.get(w.get("semantic_id"), w.get("semantic_id")),
            w.get("primitive_count", w.get("vertex_count")),
        ]
        if isinstance(w, dict) and "code" in w
        else w
        for w in report["warnings"]
    ]


def _verdict(row):
    """Retain the distinction between a projected target and measured ink."""
    status = row["status"]
    if status == "clipped" and "edge_mm" in row and row.get("ink") == "visible":
        return "edge"
    if status not in {"inside", "partial"}:
        return status
    ink = row.get("ink", "unknown")
    if status == "partial":
        return "partial" if ink == "visible" else "partial_" + ink
    return ink


def parts_for(scene, report, watch):
    return {
        scene.alias[layer] + "." + kind: [rows[str(i)] for i in watch[layer]]
        for layer, parts in report.get("regions", {}).items()
        for kind, rows in parts.items()
    }


def facts(scene, report, watch, *, detail=False):
    facts = {}
    layout = report["layout"]
    if detail:
        facts["layout"] = layout
    else:
        changes = {
            key: values
            for key, values in layout["domains"].items()
            if values != scene.scales[key]["domain"]
        }
        if changes:
            facts["domains"] = changes
    warnings = _warnings(scene, report)
    if warnings:
        facts["warnings"] = report["warnings"] if detail else warnings
    if watch:
        points = {}
        gaps = []
        for layer, indices in watch.items():
            if "point" not in report["regions"].get(layer, {}):
                continue
            observations = [report["watched"][layer][str(i)] for i in indices]
            points[scene.alias[layer]] = (
                observations if detail else [v["status"] for v in observations]
            )
            gaps.extend(v["gap_bound_mm"] for v in observations if "gap_bound_mm" in v)
        if points:
            facts["points"] = points
        marks = {}
        for target, rows in parts_for(scene, report, watch).items():
            alias, kind = target.split(".")
            states = [_verdict(r) for r in rows]
            if not detail:
                if kind == "point" and all(r.get("ink") == "visible" for r in rows):
                    continue
                if (
                    kind == "line"
                    and alias in points
                    and all(s == "drawn" for s in points[alias])
                    and all(s == "visible" for s in states)
                ):
                    continue
            marks[target] = rows if detail else states
        if marks:
            facts["marks"] = marks
        if report["observed_counts"]:
            facts["symbols"] = sum(report["observed_counts"].values())
        if gaps and not detail:
            facts["min_gap_bound_mm"] = min(gaps)
    if detail and "marker_counts" in report:
        facts["counts"] = report["marker_counts"]
    return facts


def region(pages, watch, box, scene):
    """Use a common physical scale across options, including a thinned sibling."""
    if not isinstance(box, str):
        return box
    if box == "watch":
        rects = [
            [*p["center_mm"], 0, 0]
            for page in pages
            for layer in page.get("watched", {}).values()
            for p in layer.values()
            if "center_mm" in p
        ]
        for page in pages:
            for layer, parts in page.get("regions", {}).items():
                rects.extend(
                    p["box_mm"]
                    for kind, rows in parts.items()
                    for i, p in rows.items()
                    if "box_mm" in p
                    and kind != "point"
                    and "center_mm" not in page["watched"][layer][i]
                )
    elif "." in box:
        rects = [
            r["box_mm"]
            for page in pages
            for r in parts_for(scene, page, watch).get(box, [])
            if "box_mm" in r
        ]
    elif box in scene.axes or box in scene.guides:
        key = scene.targets[box]["id"]
        rects = [
            page["layout"]["text_mm"][key] for page in pages if key in page["layout"]["text_mm"]
        ]
    else:
        raise ValueError("Select watch, an axis, a guide or a box in mm.")
    if not rects:
        raise NoRegion("No measured region. Select a full page or an explicit box.")
    pw, ph = map(min, zip(*(p["layout"]["page_mm"] for p in pages), strict=True))
    left = max(0, min(r[0] for r in rects) - (8 if box == "legend" else 3))
    top = max(0, min(r[1] for r in rects) - 3)
    right = max(x + w for x, _, w, _ in rects)
    bottom = max(y + h for _, y, _, h in rects)
    if right > pw or bottom > ph:
        raise ValueError("Different page sizes. Request separate views.")
    height = min(ph, bottom + 3) - top
    width = min(pw, max(min(right + 3, pw) - left, height * 0.58))
    left = max(0, min(left - (width - (min(right + 3, pw) - left)) / 2, pw - width))
    return [left, top, width, height]


def request(scene, options):
    """Resolve requested data and preview targets before starting the renderer."""
    watch, values = scene.observe(options.get("watch", {}))
    if "preview" not in options:
        return watch, values, None
    view = options["preview"]
    only_keys(view, {"width", "box"})
    width = view.get("width", 480)
    if type(width) is not int or not 128 <= width <= 2048:
        raise ValueError("Preview width must be 128–2048 pixels.")
    box = view.get("box")
    if isinstance(box, str):
        if box == "watch":
            if not watch:
                raise ValueError("A watch preview needs selected samples.")
        elif "." in box:
            series, _, kind = box.partition(".")
            layer = scene.layers.get(series)
            if (
                not layer
                or layer["id"] not in watch
                or not any(m["type"] == kind for m in layer["marks"])
            ):
                raise ValueError("Select a watched series and a mark it contains.")
        elif box not in scene.axes and box not in scene.guides:
            raise ValueError("Unknown preview target.")
    elif box is not None and not (
        isinstance(box, list)
        and len(box) == 4
        and all(type(n) in (int, float) and 0 <= n <= 5080 for n in box)
        and min(box[2:]) > 0
    ):
        raise ValueError("Use a preview box [left, top, width, height] in mm.")
    return watch, values, dict(box=box, width=width)


def preview(scene, pdf, report, watch, view):
    """Use the exact audited PDF. Never substitute a whole page for a missing crop."""
    if view is None:
        return {}
    from .proof_views import make_view

    try:
        box = region([report], watch, view["box"], scene)
    except NoRegion:
        return dict(preview_issue="no_visible_region")
    image = pdf.with_suffix(".png")
    make_view([("figure", pdf)], image, width=view["width"], box=box)
    return dict(preview=image.name)


def zoom_layers(fig):
    """Explicit inset traces and clip_to_limits display windows may leave their viewport."""
    return [
        layer["id"]
        for view in fig["spec"]["views"]
        if view.get("zoom_of") or view.get("clip_to_limits")
        for layer in view["layers"]
        if {mark["type"] for mark in layer["marks"]} <= {"line", "point"}
    ]


def layout_findings(report):
    """Only frame crossings and measured layout faults need an agent response."""
    return (
        w
        for w in report["warnings"]
        if any(k in w["code"] for k in ("outside", "partial_", "collision", "clip", "overlap"))
        and not (
            w["code"] in {"geometry_outside_current_domain", "line_vertices_outside_current_domain"}
            and w.get("semantic_id") in report.get("zoom_layers", ())
        )
    )


def layout_issues(report):
    return sorted({w["code"] for w in layout_findings(report)})
