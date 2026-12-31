"""Resolve one editable rectangular scalar mark from its bound measurement table."""

from itertools import pairwise
from math import isfinite
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.rendering_contract.quantities import normalize_label
from sciplot_core.policy.visual_identity import published_palette


COLORBAR_RIGHT_MARGIN_MM = 15.0


def grid_values(cols, *, profiles=False, sparse=False):
    xs, ys = (cols[r]["values"] for r in ("x", "y"))
    gx, gy = sorted(set(xs)), sorted(set(ys))
    if (
        min(len(gx), len(gy)) < 2
        or (not profiles and not sparse and len(gx) * len(gy) != len(xs))
        or len(set(zip(xs, ys, strict=True))) != len(xs)
    ):
        raise ValueError("Provide exactly one value per grid coordinate, at least 2 by 2.")
    return {"x_values": gx, "y_values": gy}


def scalar_grid_edges(centres: list[float]) -> tuple[float, float]:
    """Outer edges use the same half-cell convention as the native dataset."""
    return centres[0] - 0.5 * (centres[1] - centres[0]), centres[-1] + 0.5 * (
        centres[-1] - centres[-2]
    )


def profile_cells(grid):
    """Each row has its own measured X centres. Structural blanks are never painted."""
    for y, row in zip(grid["y_values"], grid["z_values"], strict=True):
        cells = [(x, z) for x, z in zip(grid["x_values"], row, strict=True) if z is not None]
        yield y, [x for x, _ in cells], [z for _, z in cells]


def validate_scalar_scope(figure: dict[str, Any]) -> None:
    records = [
        (view, layer, mark)
        for view in figure["views"]
        for layer in view["layers"]
        for mark in layer["marks"]
        if mark["type"] == "scalar_grid"
    ]
    if not records:
        return
    for view, layer, mark in records:
        validate_field(figure, view, layer, mark)


def validate_field(figure, view, layer, mark):
    if layer.get("facet") and layer["mapping_semantics"]["y"] != "category":
        fail(
            "figure_scalar_scope",
            "Facets require measured sample profiles.",
            "/views",
            "scalar_grid_scope",
        )
    if (
        "rendering_contract" not in figure
        or any(
            other is not layer
            and (other["role"] != "guide" or any(m["type"] != "rule" for m in other["marks"]))
            for other in view["layers"]
        )
        or len(layer["marks"]) != 1
        or not layer.get("visible", True)
        or layer["legend"]["visible"]
        or "display_stack" in view
        or any(
            guide["visible"] and guide["scope"] != "figure" and guide.get("view_id") == view["id"]
            for guide in figure["guides"]
        )
    ):
        fail(
            "figure_scalar_scope",
            "A rectangular scalar figure needs the house frame, one visible grid, and its own continuous colorbar.",
            "/views",
            "scalar_grid_scope",
        )
    scales = {scale["id"]: scale for scale in figure["scales"]}
    for dim in ("x", "y"):
        scale = scales.get(layer[dim + "_scale"])
        if scale is not None and (
            scale["transform"] != "linear" or scale["direction"] != "ascending"
        ):
            fail(
                "figure_scalar_spatial_scale",
                "Rectangular scalar exploration currently uses ascending linear spatial axes.",
                "/scales",
                "scalar_grid_spatial_scale",
            )
        values = mark["grid"][dim + "_values"]
        if not all(isfinite(value) for value in values) or not all(
            a < b for a, b in pairwise(values)
        ):
            fail(
                "figure_scalar_centres",
                "Explicit scalar coordinates must be finite and strictly increasing.",
                "/views/layers/marks/grid",
                "scalar_grid_centres",
            )
    low, high = mark["color_range"]
    if not isfinite(low) or not isfinite(high) or low >= high:
        fail(
            "figure_scalar_color_range",
            "Linear color range endpoints must be finite and increasing.",
            "/views/layers/marks/color_range",
            "scalar_grid_color_range",
        )


def resolve_scalar_grids(
    views: list[dict[str, Any]], datasets: dict[str, dict[str, Any]], binding=None
) -> dict[str, Any]:
    result = {}
    shared = {}
    palettes = {}
    for view in views:
        for layer in view["layers"]:
            for mark in layer["marks"]:
                if mark["type"] != "scalar_grid":
                    continue
                from sciplot_core.source_tables.heatmap_tables import project_heatmap_grid

                columns = datasets[layer["dataset_id"]]["columns"]
                values = {
                    axis: columns[layer["mappings"][axis]]["values"] for axis in ("x", "y", "z")
                }
                try:
                    profiles = layer["mapping_semantics"]["y"] == "category"
                    grid = project_heatmap_grid(
                        mark["grid"]["x_values"],
                        mark["grid"]["y_values"],
                        values,
                        profile_rows=profiles,
                    )
                except ValueError as exc:
                    fail(
                        "figure_scalar_grid_data",
                        str(exc),
                        "/views/layers/marks/grid",
                        "bound_scalar_grid",
                    )
                z = columns[layer["mappings"]["z"]]
                palette = "viridis"
                if custom := mark.get("field_palette"):
                    from sciplot_core.foundation.json_hashing import canonical_json_sha256
                    from sciplot_core.scalar_visual import normalize_opaque_colormap_colors

                    colors = normalize_opaque_colormap_colors(custom["colors"])
                    if custom["sha256"] != canonical_json_sha256(colors):
                        raise ValueError("Field palette binding mismatch.")
                    palette = custom["id"]
                else:
                    colors = published_palette(palette)
                result[mark["id"]] = {
                    key: grid[key] for key in ("x_values", "y_values", "z_values", "grid_shape")
                }
                if profiles:
                    result[mark["id"]]["profile_rows"] = True
                result[mark["id"]].update(
                    z_label=normalize_label(mark.get("z_label", z["label"] or "Z"), unit=z["unit"]),
                    z_unit=z["unit"],
                    color_range=mark["color_range"],
                    colormap_name=palette,
                    colormap_colors=colors,
                )
                if palettes.setdefault(palette, colors) != colors:
                    raise ValueError("Color map IDs must identify unique colors.")
                if scale_id := mark.get("color_scale_id"):
                    g = result[mark["id"]]
                    definition = [
                        g[k] for k in ("z_label", "z_unit", "color_range", "colormap_colors")
                    ]
                    if shared.setdefault(scale_id, definition) != definition:
                        raise ValueError(
                            "Shared color scales need identical quantity, unit, limits and palette."
                        )
    return result


def require_visible_scalar_cells(
    views: list[dict[str, Any]], scales: dict[str, dict[str, Any]], grids: dict[str, Any]
) -> None:
    """A viewport containing only masked cells cannot produce a visible scalar plot."""

    def visible_cells(centres: list[float], domain: list[float]) -> list[int]:
        outer_min, outer_max = scalar_grid_edges(centres)
        edges = [outer_min, *(0.5 * (a + b) for a, b in pairwise(centres)), outer_max]
        return [
            index for index, (a, b) in enumerate(pairwise(edges)) if a < domain[1] and b > domain[0]
        ]

    for layer in (
        layer
        for view in views
        for layer in view["layers"]
        if any(m["id"] in grids for m in layer["marks"])
    ):
        _require_cells(layer, grids, scales, visible_cells)


def _require_cells(layer, grids, scales, visible_cells):
    grid = grids[layer["marks"][0]["id"]]
    xs, ys = (
        visible_cells(grid[axis + "_values"], scales[layer[axis + "_scale"]]["domain"])
        for axis in ("x", "y")
    )
    if grid.get("profile_rows"):
        xlim = scales[layer["x_scale"]]["domain"]
        if any(
            visible_cells(centres, xlim)
            for i, (_, centres, _) in enumerate(profile_cells(grid))
            if i in ys
        ):
            return
    elif any(grid["z_values"][y][x] is not None for y in ys for x in xs):
        return
    fail(
        "figure_empty_visible_layer",
        "The current spatial window contains no observed scalar cell.",
        "/views/layers/marks/grid",
        "visible_scalar_cells",
    )


def mask_runs(grid):
    """Closed occupied X runs on the native centre/half-spacing convention."""

    def edges(centers):
        lo, hi = scalar_grid_edges(centers)
        return [lo, *((a + b) / 2 for a, b in pairwise(centers)), hi]

    ys = edges(grid["y_values"])
    xs = edges(grid["x_values"])
    if grid.get("profile_rows"):
        for j, (_, centers, _) in enumerate(profile_cells(grid)):
            a, b = scalar_grid_edges(centers)
            yield a, ys[j], b, ys[j + 1]
        return
    for j, row in enumerate(grid["z_values"]):
        start = None
        for i, val in enumerate((*row, None)):
            if val is None:
                if start is not None:
                    yield xs[start], ys[j], xs[i], ys[j + 1]
                    start = None
            elif start is None:
                start = i
