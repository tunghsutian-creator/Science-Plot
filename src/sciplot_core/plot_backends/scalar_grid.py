"""Native rectangle and colorbar lowering for a sealed scalar-grid mark."""

from typing import Any

from sciplot_core.plot_backends.native_primitives import native_name
from sciplot_core.scalar_visual import opaque_color_to_veusz_rgba
from .house_guides import native_axis_style
from .scientific_labels import native_label
from sciplot_core.plot_layout.physical import template


COLORBAR_WIDTH_MM = 2.4
COLORBAR_HEIGHT_MM = 31.0
COLORBAR_GAP_MM = 2.0


def grid_dataset_name(mark_id: str) -> str:
    return native_name("grid", mark_id)


def _colorbar(ir, view, mark, path, title, identity):
    panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
    left, _, width, height = panel["plot_mm"]
    lo, hi = mark["color_range"]
    bar_height = max(5.0, min(height, COLORBAR_HEIGHT_MM))
    style = view["axes"][0]["style"]
    colorbar = {
        "widgetName": path.rsplit("/", 1)[1],
        "min": lo,
        "max": hi,
        "direction": "vertical",
        "horzPosn": "manual",
        "vertPosn": "manual",
        "width": f"{COLORBAR_WIDTH_MM:g}mm",
        "height": f"{bar_height:g}mm",
        "label": native_label(title),
        "autoMirror": False,
        **native_axis_style(style),
        "Border/width": f"{style['line_width_pt']:g}pt",
        "Border/color": style["color"],
        "Border/hide": False,
        "Border/transparency": 0,
        "MajorTicks/hide": False,
        "TickLabels/format": "Auto",
        "TickLabels/hide": False,
        "Label/hide": False,
    }
    # The outward scale belongs on the right edge of the bar. Left-facing
    # labels can overlap the field as the printed tick strings get wider.
    colorbar.update(
        horzManual=1
        + (
            COLORBAR_GAP_MM
            + (6.5 if view.get("coordinate", {}).get("kind") == "cartesian_3d" else 0)
        )
        / width,
        vertManual=(height - bar_height)
        / height
        * {"right": 0.5, "outer-right": 0.5, "top-right": 0, "bottom-right": 1}[
            mark.get("colorbar_location", "right")
        ],
        otherPosition=1.0,
        reflect=False,
    )
    # Colorbar precedes image in the native tree, which paints in reverse.
    cell_left, cell_top, cell_width, cell_height = panel["cell_mm"]
    plot_right = left + width
    from sciplot_core.plot_layout.placements import outer_colorbar

    if outer_colorbar(view):
        from sciplot_core.plot_grammar.scalar_grids import COLORBAR_RIGHT_MARGIN_MM

        edge = max(p["cell_mm"][0] + p["cell_mm"][2] for p in ir["layout"]["panels"])
        colorbar["horzManual"] += (edge - plot_right) / width
        plot_right = cell_left = edge
        cell_width = COLORBAR_RIGHT_MARGIN_MM
    bar = {
        "type": "colorbar",
        "path": path + "_colorbar",
        "settings": colorbar,
        "semantic_id": identity + ":colorbar",
        "role": "colorbar",
        "view_id": view["id"],
        "allowed_bounds_mm": [
            plot_right,
            cell_top,
            cell_left + cell_width - plot_right,
            cell_height,
        ],
    }
    return bar


def continuous_nodes(ir, view, path):
    """An empty XY palette provider binds the native colorbar without a synthetic grid."""
    field = view["continuous"]
    if not field.get("colorbar_visible", True):
        return []
    path += "/" + native_name("ramp", view["id"])
    lo, hi = field["color_range"]
    palette = field["field_palette"]
    settings = {
        "hide": True,
        "Color/min": lo,
        "Color/max": hi,
        "Color/scaling": field.get("color_scale", "linear"),
        "MarkerFill/colorMap": "field_" + palette["sha256"],
        "MarkerFill/colorMapInvert": False,
    }
    return [
        dict(type="xy", path=path, settings=settings, view_id=view["id"]),
        _colorbar(ir, view, field, path, field["title"], view["id"]),
    ]


def scalar_nodes(
    ir: dict[str, Any],
    view: dict[str, Any],
    mark: dict[str, Any],
    path: str,
    *,
    x_axis: str,
    y_axis: str,
) -> list[dict[str, Any]]:
    grid = ir["scalar_grids"][mark["id"]]
    lo, hi = grid["color_range"]
    bar = _colorbar(ir, view, mark, path, grid["z_label"], mark["id"])
    colorbar = bar["settings"]
    panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
    left, _, width, height = panel["plot_mm"]
    cell_left, cell_top, _, cell_height = panel["cell_mm"]
    bar_height = max(5.0, min(height, COLORBAR_HEIGHT_MM))
    image = {
        "data": grid_dataset_name(mark["id"]),
        "min": lo,
        "max": hi,
        "colorScaling": "linear",
        "colorMap": grid["colormap_name"],
        "colorInvert": False,
        "mapping": "bounds",
        "drawMode": "rectangles",
        "transparency": 0,
        "xAxis": x_axis,
        "yAxis": y_axis,
    }
    bars = [bar] if mark.get("colorbar_visible", True) else []
    images = [
        {
            "type": "image",
            "path": path if not i else f"{path}_{i}",
            "settings": {**image, "data": name},
        }
        for i, (name, _, _) in enumerate(native_tiles(mark["id"], grid))
    ]
    if view["layers"][0].get("facet"):
        from sciplot_core.plot_grammar.domain_values import linear_ticks

        ticks = linear_ticks([lo, hi])
        if len(ticks) >= 2:
            # Extra endpoint precision can dominate the fixed print margin.
            # Keep exact bounds on the image and ramp. Only label actual tick positions.
            def digits(value):
                return len(str(value).removesuffix(".0"))

            if max(digits(lo), digits(hi)) <= max(map(digits, ticks)):
                gap = (hi - lo) * 3 / bar_height
                ticks = [lo, *(t for t in ticks if lo + gap < t < hi - gap), hi]
            colorbar["MajorTicks/manualTicks"] = ticks
        colorbar.update(
            horzManual=-(COLORBAR_WIDTH_MM + COLORBAR_GAP_MM) / width, otherPosition=0.0
        )
        frame = template(ir.get("rendering_contract"))
        if frame:
            bx, by, bw, bh = frame["scale_mm"]
            colorbar.update(
                horzManual=(bx - left) / width,
                vertManual=by / height,
                width=f"{bw}mm",
                height=f"{bh}mm",
                outerticks=False,
                **{"TickLabels/offset": "0pt", "Label/offset": "0pt", "MajorTicks/length": "1.8pt"},
            )
            ts = colorbar.get("MajorTicks/manualTicks", [])
            colorbar["MinorTicks/manualTicks"] = [
                (a + b) / 2 for a, b in zip(ts, ts[1:], strict=False)
            ]
        bar["allowed_bounds_mm"] = [cell_left, cell_top, left - cell_left, cell_height]
        axes = []
        for i, (image_node, y) in enumerate(zip(images, grid["y_values"], strict=True)):
            a, b = facet_bounds(i, len(images), ir)
            xname, yname = f"fx{i}", f"fy{i}"
            image_node["settings"].update(xAxis=xname, yAxis=yname)
            for key, settings in (
                (
                    xname,
                    dict(
                        direction="horizontal",
                        min=ir["scales"][0]["domain"][0],
                        max=ir["scales"][0]["domain"][1],
                        lowerPosition=a,
                        upperPosition=b,
                    ),
                ),
                (yname, dict(direction="vertical", min=y - 0.5, max=y + 0.5)),
            ):
                axes.append(
                    dict(
                        type="axis",
                        path=path.rsplit("/", 1)[0] + "/" + key,
                        settings=dict(settings, hide=True, autoMirror=False),
                    )
                )
        return [*bars, *axes, *images]
    return [*bars, *images]


def facet_bounds(i, n, ir):
    frame = template(ir.get("rendering_contract"))
    if frame:
        w = ir["layout"]["panels"][0]["plot_mm"][2]
        gap = frame["facet_mm"][4] / w
        tile = (1 - gap * (n - 1)) / n
        if tile * w < 15:
            raise ValueError("Profile labels need a wider frame or fewer facets.")
        start = i * (tile + gap)
        return start, min(1.0, start + tile)
    gap = 0.09 / (n - 1)
    start = i * (0.91 / n + gap)
    return start, start + 0.91 / n


def facet_guides(ir, view, panel, graph, page):
    """Independent x axes for row-local native tiles, one shared scale."""
    from .figure_plan import page_label
    from .house_guides import axis_node

    x, y, w, _ = panel["plot_mm"]
    labels = view["axes"][1]["tick_labels"]
    for i, label in enumerate(labels):
        a, b = facet_bounds(i, len(labels), ir)
        axis = view["axes"][0]
        node = axis_node(axis, ir["scales"][0], view, ir["layout"], panel)
        node["path"] += f"_{i}"
        node["axis_target"] = axis["id"]
        if "semantic_id" in node:
            node["semantic_id"] += f":{i}"
        node["settings"].update(lowerPosition=a, upperPosition=b)
        graph.append(node)
        # A profile can start well inside the domain. A label over that blank
        # area must not depend on the colors of either the data or the palette.
        style = dict(view["panel_label_style"], align_h="center", align_v="center")
        top = panel["cell_mm"][1]
        if template(ir.get("rendering_contract")):
            style["font_weight"] = "normal"
        page.append(
            page_label(
                f"profile:{i}",
                label,
                [x + (a + b) * w / 2, (top + y) / 2],
                style,
                ir["layout"],
                role="panel_label",
                view_id=view["id"],
                allowed=[x + a * w, top, (b - a) * w, y - top],
            )
        )


def native_grid_values(grid: dict[str, Any]) -> list[list[float]]:
    return [[float("nan") if val is None else val for val in row] for row in grid["z_values"]]


def native_tiles(mark_id, grid):
    """Keep row-local measured positions intact in native Veusz image datasets."""
    if grid.get("profile_rows"):
        from sciplot_core.plot_grammar.scalar_grids import profile_cells

        for i, (y, xs, zs) in enumerate(profile_cells(grid)):
            yield (
                grid_dataset_name(f"{mark_id}:{i}"),
                [zs],
                dict(xcent=xs, yrange=(y - 0.5, y + 0.5)),
            )
    else:
        yield (
            grid_dataset_name(mark_id),
            native_grid_values(grid),
            dict(xcent=grid["x_values"], ycent=grid["y_values"]),
        )


def bind_scalar_grids(interface: Any, ir: dict[str, Any]) -> None:
    for mark_id, grid in ir.get("scalar_grids", {}).items():
        for name, data, coordinates in native_tiles(mark_id, grid):
            interface.SetData2D(name, data, **coordinates)
        interface.AddCustom(
            "colormap",
            grid["colormap_name"],
            [opaque_color_to_veusz_rgba(color) for color in grid["colormap_colors"]],
            mode="replace",
        )
