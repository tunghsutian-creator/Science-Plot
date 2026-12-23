"""Place child envelopes in millimetres relative to the parent plotting area."""


class InsetSizeError(ValueError):
    reason_code = "layout_insufficient_plot_space"


def insert_children(layout, views):
    frames = {p["view_id"]: p for p in layout["panels"]}
    children = {v["id"]: v for v in views if "placement" in v}
    while children:
        count = len(children)
        for key, view in list(children.items()):
            rule = view["placement"]
            parent = rule["parent_view"]
            if parent not in frames:
                continue
            px, py, pw, ph = frames[parent]["plot_mm"]
            if len({"box", "box_mm", "size_mm"} & rule.keys()) != 1:
                raise ValueError("Declare one inset box, box_mm or size_mm.")
            if ("anchor" in rule or "padding_mm" in rule) and "size_mm" not in rule:
                raise ValueError("Specify anchor or padding only with size_mm.")
            if "size_mm" in rule:
                w, h = rule["size_mm"]
                gap = rule.get("padding_mm", 1.5)
                anchor = rule.get("anchor", "bottom-right")
                if anchor == "auto":
                    anchor = rule["resolved_anchor"]
                x = pw - w - gap if anchor.endswith("right") else gap
                y = ph - h - gap if anchor.startswith("bottom") else gap
            elif "box" in rule:
                x, y, w, h = [k * v for k, v in zip(rule["box"], (pw, ph, pw, ph), strict=True)]
            else:
                x, y, w, h = rule["box_mm"]
            if min(x, y) < -1e-8 or x + w > pw + 1e-8 or y + h > ph + 1e-8:
                raise InsetSizeError(f"{key} lies outside {parent} at the selected physical size.")
            left, top, right, bottom = rule.get("margins_mm", [13, 2, 2, 10])
            if min(left, top, right, bottom) < 0 or min(w - left - right, h - top - bottom) < 4:
                raise ValueError(f"{key} leaves insufficient space for its axes.")
            frames[key] = dict(
                view_id=key,
                row=frames[parent]["row"],
                column=frames[parent]["column"],
                parent_view=parent,
                z_order=rule.get("z_order", 0),
                cell_mm=[px + x, py + y, w, h],
                plot_mm=[px + x + left, py + y + top, w - left - right, h - top - bottom],
                suppressed_axis_ids=[],
                panel_label_mm=None,
            )
            del children[key]
        if count == len(children):
            raise ValueError("Unresolved inset placement.")
    layout["panels"] = list(frames.values())
    return layout


def paint_order(ir):
    panels = ir["layout"]["panels"]
    by_id = {v["id"]: v for v in ir["views"]}

    def branch(parent):
        for p in sorted(
            (p for p in panels if p.get("parent_view") == parent), key=lambda p: p.get("z_order", 0)
        ):
            yield by_id[p["view_id"]]
            yield from branch(p["view_id"])

    return reversed(list(branch(None)))


CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")


def candidates(spec):
    """Four deterministic rounds for the complete graph, independent of its size."""
    offsets = {}
    counters = {}
    for view in spec["views"]:
        rule = view.get("placement", {})
        if rule.get("anchor") != "auto":
            continue
        parent = rule["parent_view"]
        offsets[view["id"]] = counters.get(parent, 0)
        counters[parent] = offsets[view["id"]] + 1
        if counters[parent] > len(CORNERS):
            raise ValueError("At most four automatic corners per parent. Use explicit inset boxes.")
    return [
        {key: CORNERS[(i + offset) % len(CORNERS)] for key, offset in offsets.items()}
        for i in range(len(CORNERS) if offsets else 1)
    ]


def resolve(spec, choice):
    for view in spec["views"]:
        if view["id"] in choice:
            view["placement"]["resolved_anchor"] = choice[view["id"]]
