"""Build exact VSZ scene, chart overlays and physical scale labels from sealed XYZ views."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from itertools import combinations
import json
from math import ceil, floor, log10

from sciplot_core.plot_grammar.domain_values import linear_ticks
from sciplot_core.plot_grammar.spatial import CORNERS, Camera, domains, fraction
from .native_primitives import dataset_name, native_name, number_unit
from .scientific_labels import native_label


def ticks(axis, limits):
    if names := axis.get("categories"):
        return list(enumerate(names))
    lo, hi = limits
    if axis["scale"] == "linear":
        values = linear_ticks(limits)
    else:
        values = [10.0**i for i in range(ceil(log10(lo)), floor(log10(hi)) + 1)]
    if len(values) < 2:
        values = [lo, hi]
    for precision in range(4, 16):
        labels = [f"{v:.{precision}g}" for v in values]
        if len(set(labels)) == len(labels):
            break
    return list(zip(values, labels, strict=True))


def title_positions(coord, cam, panel, size):
    """Keep the two horizontal titles on their respective sides of the lower corner."""
    from sciplot_core.plot_layout.decorations import text_width_mm

    cell = panel["cell_mm"]
    box = panel["plot_mm"]
    positions = {}
    for i, d in enumerate("xy"):
        edge = list(cam.edge(i, box)[0])
        edge[i] = 0.5
        positions[d] = cam.screen(edge, box)[0]
    left, right = sorted(positions, key=positions.get)
    widths = [text_width_mm(coord["axes"][d]["label"], size) for d in (left, right)]
    available = cell[2] - 4
    scale = min(1, available / sum(widths))
    a, b = (v * scale for v in widths)
    mid = (positions[left] + positions[right]) / 2
    gap = min(max(mid, cell[0] + a + 2), cell[0] + cell[2] - b - 2)
    positions[left] = max(cell[0] + 1 + a / 2, min(positions[left], gap - a / 2 - 1))
    positions[right] = min(cell[0] + cell[2] - 1 - b / 2, max(positions[right], gap + b / 2 + 1))
    return positions


def labels(ir, view, panel, cam, limits):
    from .figure_plan import page_label

    coord = view["coordinate"]
    layout = ir["layout"]
    w, h = layout["width_mm"], layout["height_mm"]
    box = panel["plot_mm"]
    style = dict(view["axes"][0]["style"], align_h="center", align_v="center")
    owner = view["id"]
    bottom = title_positions(coord, cam, panel, style["font_size_pt"])
    for i, d in enumerate("xyz"):
        axis = coord["axes"][d]
        edge, nx, ny = cam.edge(i, box)
        target = f"axis:{owner[5:]}:{d}"

        def at(t, offset=0, edge=edge, i=i, nx=nx, ny=ny):
            point = list(edge)
            point[i] = t
            x, y = cam.screen(point, box)
            return x + nx * offset, y + ny * offset

        x, y = at(0.5)
        pos = [box[0] - 10.7, y] if i == 2 else [bottom[d], box[1] + box[3] + 8.1]
        node = page_label(
            target,
            axis["label"],
            pos,
            style,
            layout,
            role="axis_label",
            view_id=owner,
            angle=-90 if i == 2 else 0,
            allowed=panel["cell_mm"],
        )
        node["settings"]["label"] = native_label(axis["label"])
        yield node
        pairs = ticks(axis, limits[d])
        # Bound label count by physical separation, always retaining both extremes.
        candidates = [(fraction(axis, limits[d], value), label) for value, label in pairs]
        size = style.get("tick_font_size_pt", style["font_size_pt"])
        selected = []
        for idx in dict.fromkeys([0, len(pairs) - 1, *range(1, len(pairs) - 1)]):
            t, label = candidates[idx]
            q, r = at(t, 2.75)
            if not any(
                abs(q - a) < 0.3 * size * (len(label) + len(text)) * 0.3528 + 1
                and abs(r - b) < size * 0.3528 + 1
                for a, b, text in selected
            ):
                selected.append((q, r, label))
            else:
                continue
            ident = target + f":tick:{idx}"
            tickstyle = dict(style, font_size_pt=size)
            if i == 2:
                tickstyle["align_h"] = "right"
                q, r = at(t, 1.65)
            yield page_label(
                ident,
                label,
                [q, r],
                tickstyle,
                layout,
                role="tick_label",
                view_id=owner,
                allowed=panel["cell_mm"],
            )
            a, b = at(t)
            c, e = at(t, 0.92)
            yield dict(
                type="line",
                path="/page1/" + native_name("tick", ident),
                semantic_id=ident,
                view_id=owner,
                role="axis_grid",
                settings={
                    "positioning": "relative",
                    "mode": "point-to-point",
                    "xPos": [a / w],
                    "yPos": [1 - b / h],
                    "xPos2": [c / w],
                    "yPos2": [1 - e / h],
                    "Line/color": style["color"],
                    "Line/width": f"{pen_width(ir.get('rendering_contract'), 'axis.major_tick_width_pt', 0.5):g}pt",
                },
            )


def solid(ir, view, limits):
    from sciplot_core.rendering_contract.registry import render_value
    from sciplot_core.plot_grammar.spatial import base_height, slot

    coord = view["coordinate"]
    if "color_by" not in coord:
        return {}
    data = [ir["datasets"][layer["dataset_id"]]["columns"] for layer in view["layers"]]

    def all_values(d):
        return sorted({v for cols in data for v in cols[d]["values"]})

    channel = coord["color_by"]
    bars = coord.get("bar_3d")
    result = dict(solid="bar" if bars else "curtain", z_base=base_height(coord, limits))
    if "continuous" not in view:
        d = "y" if channel == "sample" else channel
        result.update(
            color_axis=d,
            groups=all_values(d),
            palette=render_value("palette.colors", ir.get("rendering_contract")),
        )
    if bars:
        widths = []
        for d in "xy":
            log = coord["axes"][d]["scale"] == "log"
            a, b = limits[d]
            widths.append(0.34 * slot(all_values(d), log) / (log10(b) - log10(a) if log else b - a))
        result.update(half_width=widths)
    else:
        result.update(fill_opacity=coord["fill_opacity"])
    return result


def nodes(ir, view, panel):
    coord = view["coordinate"]
    cam = Camera(coord)
    owner = view["id"]
    path = "/page1/" + native_name("scene", owner)
    left, top, width, height = panel["plot_mm"]
    layout = ir["layout"]
    # threed expresses pen widths in thousandths of the longest scene side.
    factor = 1000 * (25.4 / 72) / max(width, height)
    settings = {
        "rendermode": "bsp",
        "distance": cam.distance,
        **{d + "Rotation": a for d, a in zip("xyz", cam.rotation, strict=True)},
        **{f"Lighting{i}/enable": False for i in range(1, 4)},
        **{
            side + "Margin": number_unit(n, "mm")
            for side, n in zip(
                ("left", "top", "right", "bottom"),
                (left, top, layout["width_mm"] - left - width, layout["height_mm"] - top - height),
                strict=True,
            )
        },
    }
    yield dict(type="scene3d", path=path, settings=settings, view_id=owner)
    graph = path + "/box"
    yield dict(
        type="graph3d",
        path=graph,
        view_id=owner,
        settings={
            **{d + "Size": v for d, v in zip("xyz", cam.aspect, strict=True)},
            "Border/color": "#949DA6",
            "Border/width": pen_width(ir.get("rendering_contract"), "axis.line_width_pt", 0.36)
            * factor,
            "Border/reflectivity": 0,
            "Back/hide": True,
            "Back/reflectivity": 0,
        },
    )
    limits = domains(coord, [ir["datasets"][layer["dataset_id"]] for layer in view["layers"]])
    for d in "xyz":
        axis = coord["axes"][d]
        a, b = limits[d]
        if axis["direction"] == "descending":
            a, b = b, a
        yield dict(
            type="axis3d",
            path=graph + "/" + d,
            view_id=owner,
            settings={
                "min": a,
                "max": b,
                "log": axis["scale"] == "log",
                "direction": d,
                "autoMirror": False,
                "label": native_label(axis["label"]),
                **{
                    part + "/hide": True
                    for part in (
                        "GridLines",
                        "MinorGridLines",
                        "Line",
                        "MajorTicks",
                        "MinorTicks",
                        "TickLabels",
                        "Label",
                    )
                },
                **{
                    part + "/reflectivity": 0
                    for part in ("GridLines", "MinorGridLines", "Line", "MajorTicks", "MinorTicks")
                },
            },
        )
    extra = solid(ir, view, limits)
    if "surface_binding" in coord:
        from .surface import geometry, settings as surface_settings

        grid, _, levels = geometry(ir, view)
    for layer in view["layers"]:
        key = layer["dataset_id"]
        columns = {
            d: dataset_name(key, layer["mappings"][d] if d == "color" else d)
            for d in ("x", "y", "z", "color", "size")
            if d in layer["mappings"]
        }
        for mark in layer["marks"]:
            spec = dict(
                kind=mark["type"],
                style=mark["style"],
                factor=factor,
                columns=columns,
                walls=coord["wall_projections"],
                target=layer["id"],
                mark=mark["id"],
                field=view.get("continuous"),
                bubble=view.get("bubble"),
                **extra,
            )
            from sciplot_core.rendering_contract.registry import unified, contract_value

            binding = ir.get("rendering_contract")
            if unified(binding):
                from .physical_markers import native_radius

                if mark["type"] == "point" and "size" not in columns:
                    spec["point_radius_pt"] = native_radius(mark["style"], binding)
                spec.update(
                    guide_width_pt=contract_value("guide.line_width_pt", binding),
                    axis_width_pt=contract_value("axis.line_width_pt", binding),
                )
            native = "sciplot3d"
            options = {}
            if key == coord.get("surface_binding"):
                native = "surface3d"
                spec.update(levels=levels)
                options = surface_settings(spec, coord, grid)
            elif "surface_binding" in coord:
                spec.update(drop_lines=coord["drop_lines"], grid=grid)
            yield dict(
                type=native,
                path=graph + "/" + native_name("mark", mark["id"]),
                view_id=owner,
                mark_id=mark["id"],
                settings={
                    **options,
                    "hide": not layer["visible"],
                    "geometry": json.dumps(
                        spec, sort_keys=True, separators=(",", ":"), allow_nan=False
                    ),
                },
            )
    yield from labels(ir, view, panel, cam, limits)


def audit(ir, view, loaded):
    from .figure_audit import _same
    from sciplot_core.foundation.json_hashing import canonical_json_sha256 as digest

    panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
    marks = {}
    for node in nodes(ir, view, panel):
        widget = loaded.resolveWidgetPath(None, node["path"])
        if widget.typename != node["type"] or any(
            not _same(loaded.resolveSettingPath(widget, k).get(), v)
            for k, v in node["settings"].items()
        ):
            raise ValueError(f"Native 3D mapping changed at {node['path']}.")
        if mid := node.get("mark_id"):
            marks[mid] = digest(node)
    return marks


def verify_labels(ir, observations, report):
    from sciplot_core.plot_layout.publication import _rectangle_gap

    for view in ir["views"]:
        if view.get("coordinate", {}).get("kind") != "cartesian_3d":
            continue
        owner = view["id"]
        items = [o for o in observations if o.get("view_id") == owner]
        titles = {o["semantic_id"] for o in items if o["role"] == "axis_label"}
        if titles != {f"axis:{owner[5:]}:{d}" for d in "xyz"}:
            raise ValueError("A 3D axis title is missing.")
        from sciplot_core.foundation.rectangle_geometry import segment_box_distance

        box = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == owner)
        cam = Camera(view["coordinate"])
        corners = {p: cam.screen(p, box) for p in CORNERS}
        edges = [
            (corners[a], corners[b])
            for a, b in combinations(CORNERS, 2)
            if sum(x != y for x, y in zip(a, b, strict=True)) == 1
        ]
        for item in items:
            x, y, w, h = item["bounds_mm"]
            if any(segment_box_distance(a, b, [x, y, x + w, y + h]) < 0.10 for a, b in edges):
                report["hard"].append(
                    dict(
                        code="spatial_frame_collision",
                        object_id=item["semantic_id"],
                        bounds_mm=item["bounds_mm"],
                        text=item["text"],
                    )
                )
        for first, second in combinations(items, 2):
            if _rectangle_gap(first["bounds_mm"], second["bounds_mm"]) < 0:
                report["hard"].append(
                    dict(
                        code="spatial_text_collision",
                        object_id=first["semantic_id"],
                        other_id=second["semantic_id"],
                        labels=[first["text"], second["text"]],
                    )
                )
        if report["hard"]:
            report["status"] = "failed"
        report["checks"].append("spatial_axes")
