"""Compile measured XYZ into an embedded Veusz surface and its physical color key."""

from sciplot_core.plot_grammar.surface import field
from .scalar_grid import grid_dataset_name


def geometry(ir, view):
    coord = view["coordinate"]
    key = coord["surface_binding"]
    datasets = {
        layer["dataset_id"]: ir["datasets"][layer["dataset_id"]] for layer in view["layers"]
    }
    axes, levels = field(coord, datasets)
    mark = next(layer["marks"][0] for layer in view["layers"] if layer["dataset_id"] == key)
    return grid_dataset_name(mark["id"]), axes, levels


def tables(ir):
    for view in ir["views"]:
        if key := view.get("coordinate", {}).get("surface_binding"):
            name, axes, _ = geometry(ir, view)
            cols = ir["datasets"][key]["columns"]
            xs, ys = axes["x_values"], axes["y_values"]
            lookup = {
                (x, y): z for x, y, z in zip(*(cols[k]["values"] for k in "xyz"), strict=True)
            }
            yield (
                name,
                [[lookup[x, y] for x in xs] for y in ys],
                dict(xcent=xs, ycent=ys),
                cols["z"]["unit"],
            )


def settings(spec, coord, grid):
    scale = spec["field"]
    lo, hi = scale["color_range"]
    return {
        "data": grid,
        "mode": "z(x,y)",
        "highres": True,
        "DataColor/points": grid,
        "DataColor/min": lo,
        "DataColor/max": hi,
        "DataColor/scaling": scale.get("color_scale", "linear"),
        "Surface/colorMap": "field_" + scale["field_palette"]["sha256"],
        "Surface/reflectivity": 0,
        "Surface/transparency": 0,
        "Surface/hide": False,
        "Line/hide": not coord["mesh_width_pt"],
        "Line/width": max(0.01, coord["mesh_width_pt"]) * spec["factor"],
        "Line/color": "#364550",
        "Line/transparency": 48,
        "Line/reflectivity": 0,
    }
