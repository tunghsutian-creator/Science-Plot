"""Native rectangle and colorbar lowering for a sealed scalar-grid mark."""

from typing import Any

from sciplot_core.plot_backends.native_primitives import native_name
from sciplot_core.scalar_visual import opaque_color_to_veusz_rgba
from .house_guides import native_axis_style
from .scientific_labels import native_label


COLORBAR_WIDTH_MM = 2.4
COLORBAR_HEIGHT_MM = 31.0
COLORBAR_GAP_MM = 2.0


def grid_dataset_name(mark_id: str) -> str:
    return native_name("grid", mark_id)


def scalar_nodes(ir: dict[str, Any], view: dict[str, Any],
                 mark: dict[str, Any], path: str, *, x_axis: str, y_axis: str) -> list[dict[str, Any]]:
    grid = ir["scalar_grids"][mark["id"]]
    panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
    left, _, width, height = panel["plot_mm"]
    lo, hi = grid["color_range"]
    bar_height = max(5.0, min(height, COLORBAR_HEIGHT_MM))
    style = view["axes"][0]["style"]
    colorbar = {
        "widgetName":path.rsplit("/",1)[1],"min":lo,"max":hi,"direction":"vertical",
        "horzPosn":"manual","vertPosn":"manual","width":f"{COLORBAR_WIDTH_MM:g}mm",
        "height":f"{bar_height:g}mm","label":native_label(grid["z_label"]),"autoMirror":False,
        **native_axis_style(style),
        "Border/width":f'{style["line_width_pt"]:g}pt', "Border/color":style["color"],
        "Border/hide":False, "Border/transparency":0, "MajorTicks/hide":False,
        "TickLabels/format":"Auto", "TickLabels/hide":False, "Label/hide":False,
    }
    # The outward scale belongs on the right edge of the bar. Left-facing
    # labels can overlap the field as the printed tick strings get wider.
    colorbar.update(horzManual=1 + COLORBAR_GAP_MM / width, vertManual=(height - bar_height) / (2 * height),
                    otherPosition=1.0, reflect=False)
    image = {"data":grid_dataset_name(mark["id"]), "min":lo,"max":hi,"colorScaling":"linear",
             "colorMap":grid["colormap_name"],"colorInvert":False,"mapping":"bounds",
             "drawMode":"rectangles","transparency":0, "xAxis":x_axis,"yAxis":y_axis}
    # Colorbar precedes image in the native tree, which paints in reverse.
    cell_left, cell_top, cell_width, cell_height = panel["cell_mm"]
    plot_right = left + width
    bar = {"type": "colorbar", "path": path + "_colorbar", "settings": colorbar,
           "semantic_id": mark["id"] + ":colorbar", "role": "colorbar", "view_id": view["id"],
           "allowed_bounds_mm": [plot_right, cell_top, cell_left + cell_width - plot_right, cell_height]}
    images = [{"type": "image", "path": path if not i else f"{path}_{i}",
               "settings": {**image, "data": name}}
              for i, (name, _, _) in enumerate(native_tiles(mark["id"], grid))]
    return [bar, *images]


def native_grid_values(grid: dict[str, Any]) -> list[list[float]]:
    return [[float("nan") if val is None else val for val in row] for row in grid["z_values"]]


def native_tiles(mark_id, grid):
    """Keep row-local measured positions intact in native Veusz image datasets."""
    if grid.get("profile_rows"):
        from sciplot_core.plot_grammar.scalar_grids import profile_cells

        for i, (y, xs, zs) in enumerate(profile_cells(grid)):
            yield grid_dataset_name(f"{mark_id}:{i}"), [zs], dict(xcent=xs, yrange=(y - 0.5, y + 0.5))
    else:
        yield grid_dataset_name(mark_id), native_grid_values(grid), dict(xcent=grid["x_values"], ycent=grid["y_values"])


def bind_scalar_grids(interface: Any, ir: dict[str, Any]) -> None:
    for mark_id, grid in ir.get("scalar_grids", {}).items():
        for name, data, coordinates in native_tiles(mark_id, grid):
            interface.SetData2D(name, data, **coordinates)
        interface.AddCustom("colormap", grid["colormap_name"],
                            [opaque_color_to_veusz_rgba(color) for color in grid["colormap_colors"]], mode="replace")
