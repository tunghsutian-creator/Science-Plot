"""Lower point captions to native page labels and independently audit their ink."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from sciplot_core.plot_layout import point_labels as placement
from sciplot_core.plot_layout.decorations import PT_MM
from sciplot_core.plot_grammar.mark_geometry import coordinates, fraction, visible_mark
from sciplot_core.style_values import physical_size_points

from .key_layout import Ink, advance
from .physical_markers import physical_marker_radius_mm
from .figure_marks import line_settings
from .native_primitives import native_name


def _obstacles(ir, view, frame, nodes):
    ink = Ink(ir, view, frame)
    # Ink already projects every outer edge and hole into the segment set.
    ink.areas = ()
    lines = [
        (*node["iso_segment"], physical_size_points(node["settings"]["Line/width"]) * PT_MM / 2)
        for node in nodes
        if node.get("view_id") == view["id"] and "iso_segment" in node
    ]
    return ink, lines


def _points(ir, view, frame):
    x, y, w, h = frame
    scales = {s["id"]: s for s in ir["scales"]}
    for layer in view["layers"]:
        config = layer.get("point_labels")
        if not config or not layer.get("visible", True):
            continue
        point = next(m for m in layer["marks"] if m["type"] == "point")
        if not visible_mark("point", point["style"]):
            continue
        if (
            point["style"].get("marker_thin_factor", 1) != 1
            or point["style"].get("marker_density") == "physical"
        ):
            raise ValueError("Use unthinned point marks with point_labels.")
        radius = physical_marker_radius_mm(point, binding=ir.get("rendering_contract"))
        data = coordinates(ir, layer)
        sx, sy = [scales[layer[d + "_scale"]] for d in "xy"]
        style = dict(
            view["axes"][0]["style"],
            font_size_pt=config["font_size_pt"],
            font_weight="normal",
            align_h="center",
            align_v="center",
        )
        offsets = layer.get("label_offsets", {})
        if any(int(k) >= len(data["x"]) for k in offsets):
            raise ValueError("Use zero-based point rows for label_offsets.")
        for i, (a, b, text) in enumerate(zip(data["x"], data["y"], config["labels"], strict=True)):
            if a is None or b is None:
                continue
            fx, fy = fraction(a, sx), fraction(b, sy)
            if not 0 <= fx <= 1 or not 0 <= fy <= 1:
                continue
            if "size" in data:
                from sciplot_core.plot_grammar.continuous import diameter

                radius = diameter(view["bubble"], data["size"][i]) * PT_MM / 2
            yield dict(
                at=(x + w * fx, y + h * (1 - fy)),
                text=text,
                row=i,
                style=style,
                target=layer["id"],
                priority=point["style"]["marker"] == "star" or text.casefold() == "this work",
                radius=radius,
                mode=config["mode"],
                offset=offsets.get(str(i)),
                size=(advance(text, style) + 0.32, style["font_size_pt"] * PT_MM * 1.12),
            )


def captions(ir, view, panel, page):
    from .figure_plan import page_label

    frame = panel["plot_mm"]
    layout = ir["layout"]
    width, height = layout["width_mm"], layout["height_mm"]
    ink, lines = _obstacles(ir, view, frame, page)
    reserved = [p["cell_mm"] for p in layout["panels"] if p.get("parent_view") == view["id"]]
    reserved.extend(
        n["key_box_mm"] for n in page if n.get("key_view") == view["id"] and "key_box_mm" in n
    )
    for node in page:
        if node.get("view_id") != view["id"] or not node.get("iso_label"):
            continue
        from math import radians, cos, sin

        settings = node["settings"]
        theta = radians(settings["angle"])
        extent = (
            advance(node["iso_label"], dict(font_family=settings["Text/font"], font_size_pt=6)) / 2
        )
        x, y = settings["xPos"][0] * width, (1 - settings["yPos"][0]) * height
        u, v = extent * cos(theta), extent * sin(theta)
        lines.append(((x - u, y - v), (x + u, y + v), 1.15))
    for point, (x, y, w, h), leader in placement.solve(
        _points(ir, view, frame), ink, reserved, lines
    ):
        ident = f"{point['target']}:caption:{point['row']}"
        meta = dict(caption_target=point["target"], row=point["row"])
        label = page_label(
            ident,
            point["text"],
            [x + w / 2, y + h / 2],
            point["style"],
            layout,
            role="annotation",
            view_id=view["id"],
            allowed=frame,
        )
        label.update(**meta, caption_kind="point_label")
        page.append(label)
        if leader:
            (a, b), (u, v) = leader
            settings = dict(
                positioning="relative",
                mode="point-to-point",
                xPos=[a / width],
                yPos=[1 - b / height],
                xPos2=[u / width],
                yPos2=[1 - v / height],
                **line_settings(
                    dict(
                        line_color="#555555",
                        line_width_pt=pen_width(
                            ir.get("rendering_contract"), "guide.line_width_pt", placement.PEN
                        ),
                        line_style="solid",
                    )
                ),
            )
            page.append(
                dict(
                    type="line",
                    path="/page1/" + native_name("leader", ident),
                    view_id=view["id"],
                    semantic_id=ident + ":leader",
                    role="leader_line",
                    caption_kind="leader_line",
                    settings=settings,
                    **meta,
                )
            )


def audit(ir, report, observations, panels, nodes, loaded):
    rows = []
    for view in ir["views"]:
        key = view["id"]
        local = [n for n in nodes if n.get("view_id") == key]
        targets = {
            n["semantic_id"]
            for n in local
            if n.get("caption_kind") in ("point_label", "endpoints", "delta") or n.get("iso_label")
        }
        if not targets:
            continue
        ink, lines = _obstacles(ir, view, panels[key]["plot_mm"], local)
        leaders = {}
        for n in local:
            if n.get("caption_kind") != "leader_line":
                continue
            widget = loaded.resolveWidgetPath(None, n["path"])

            def endpoint(suffix, widget=widget):
                x, y = [widget.settings.get(dim + "Pos" + suffix).get()[0] for dim in "xy"]
                return (x * ir["layout"]["width_mm"], (1 - y) * ir["layout"]["height_mm"])

            leaders[n["semantic_id"].removesuffix(":leader")] = (endpoint(""), endpoint("2"))
        measured = [o for o in observations if o.get("view_id") == key]
        for text in measured:
            identity = text["semantic_id"]
            if identity not in targets:
                continue
            boxes = [o["bounds_mm"] for o in measured if o is not text and "rotated_mm" not in o]
            other = [(*s, placement.RADIUS) for k, s in leaders.items() if k != identity]
            if rotated := text.get("rotated_mm"):
                # The bounding rectangle of a long diagonal covers unrelated data.
                edge = ink.gaps(text["bounds_mm"])[0]
                own = next(
                    n["iso_segment"]
                    for n in local
                    if n.get("decoration_target") == identity and "iso_segment" in n
                )
                obstacles = [*other, *((a, b, r) for a, b, r in lines if (a, b) != own)]
                obstacles.extend(((a, b), (u, v), r) for a, b, u, v, r in ink.segments.T)
                obstacles.extend(((a, b), (u, v), r) for a, b, u, v, r in ink.obstacles.T)
                gap = min(
                    (placement.rotated_gap(rotated, *line) for line in obstacles), default=edge
                )
                gap = min(gap, edge)
                space = min(
                    (placement.rotated_box_gap(rotated, rect) for rect in boxes), default=1e6
                )
            else:
                other.extend(lines)
                gap, space = placement.clearance(
                    text["bounds_mm"], ink, boxes, other, leaders.get(identity)
                )
            for o in measured:
                if o is not text and "rotated_mm" in o:
                    space = min(
                        space, placement.rotated_box_gap(o["rotated_mm"], text["bounds_mm"])
                    )
                    if identity in leaders:
                        gap = min(
                            gap,
                            placement.rotated_gap(
                                o["rotated_mm"], *leaders[identity], placement.RADIUS
                            ),
                        )
            for kind, value, threshold in (
                ("ink", gap, placement.INK_GAP),
                ("text", space, placement.TEXT_GAP),
            ):
                row = dict(
                    semantic_id=identity, kind=kind, gap_mm=round(value, 6), threshold_mm=threshold
                )
                rows.append(row)
                if value < threshold - 1e-6:
                    witness = {}
                    if kind == "ink" and any(
                        n.get("semantic_id") == identity
                        and n.get("caption_kind") in ("endpoints", "delta")
                        for n in local
                    ):
                        witness = dict(view_id=key, deficit_mm=round(threshold - value, 6))
                    report["hard"].append(dict(code="caption_clearance", **row, **witness))
                    report["status"] = "failed"
    if rows:
        report["measurement"]["caption_clearance"] = rows
        report["checks"].append("caption_clearance")
