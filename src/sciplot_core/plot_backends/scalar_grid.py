"""Native rectangle and colorbar lowering for a sealed scalar-grid mark."""

from typing import Any

from sciplot_core.plot_backends.native_primitives import native_name
from sciplot_core.scalar_visual import opaque_color_to_veusz_rgba
from sciplot_core.studio_core.veusz_primitives import scalar_colorbar_settings, scalar_image_settings
from sciplot_core.studio_render.scalar_plot_spec import _scalar_field_plot_contract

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
    label = grid["z_label"] or "Z"
    if grid["z_unit"] and not label.endswith(f'({grid["z_unit"]})'):
        label += f' ({grid["z_unit"]})'
    bar_height = max(5.0, min(height, COLORBAR_HEIGHT_MM))
    scalar = _scalar_field_plot_contract(
        {"scalar_field": {"data_name": grid_dataset_name(mark["id"]), "z_label": label,
                          "z_data_min": lo, "z_data_max": hi}},
        render_options={"colormap_name": grid["colormap_name"], "colormap_colors": grid["colormap_colors"],
                        "colorbar_direction": "vertical", "colorbar_width_mm": COLORBAR_WIDTH_MM,
                        "colorbar_height_mm": bar_height},
        template_id="heatmap",
    )
    assert scalar is not None
    colorbar = scalar_colorbar_settings(scalar, image_name=path.rsplit("/", 1)[1])
    # The outward scale belongs on the right edge of the bar. Left-facing
    # labels can overlap the field as the printed tick strings get wider.
    colorbar.update(horzManual=1 + COLORBAR_GAP_MM / width, vertManual=(height - bar_height) / (2 * height),
                    otherPosition=1.0, reflect=False)
    if view["axes"]:
        font = view["axes"][0]["style"]["font_family"]
        colorbar.update({"Label/font": font, "TickLabels/font": font})
    image = {**scalar_image_settings(scalar), "xAxis": x_axis, "yAxis": y_axis}
    # Colorbar precedes image in the native tree, which paints in reverse.
    cell_left, cell_top, cell_width, cell_height = panel["cell_mm"]
    plot_right = left + width
    return [{"type": "colorbar", "path": path + "_colorbar", "settings": colorbar,
             "semantic_id": mark["id"] + ":colorbar", "role": "colorbar", "view_id": view["id"],
             "allowed_bounds_mm": [plot_right, cell_top, cell_left + cell_width - plot_right, cell_height]},
            {"type": "image", "path": path, "settings": image}]


def native_grid_values(grid: dict[str, Any]) -> list[list[float]]:
    return [[float("nan") if val is None else val for val in row] for row in grid["z_values"]]


def bind_scalar_grids(interface: Any, ir: dict[str, Any]) -> None:
    for mark_id, grid in ir.get("scalar_grids", {}).items():
        interface.SetData2D(grid_dataset_name(mark_id), native_grid_values(grid),
                            xcent=grid["x_values"], ycent=grid["y_values"])
        interface.AddCustom("colormap", grid["colormap_name"],
                            [opaque_color_to_veusz_rgba(color) for color in grid["colormap_colors"]], mode="replace")
