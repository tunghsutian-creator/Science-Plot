"""Resolve one editable rectangular scalar mark from its bound measurement table."""

from itertools import pairwise
from math import isfinite
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.rendering_contract.quantities import normalize_label
from sciplot_core.policy.visual_identity import published_palette
from sciplot_core.rendering_contract.registry import capabilities


COLORBAR_RIGHT_MARGIN_MM = 15.0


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
    view, layer, mark = records[0]
    if layer.get("facet") and layer["mapping_semantics"]["y"] != "category":
        fail(
            "figure_scalar_scope",
            "Facets require measured sample profiles.",
            "/views",
            "scalar_grid_scope",
        )
    if (
        "rendering_contract" not in figure
        or len(records) != 1
        or len(figure["views"]) != 1
        or any(
            other is not layer
            and (other["role"] != "guide" or any(m["type"] != "rule" for m in other["marks"]))
            for other in view["layers"]
        )
        or len(layer["marks"]) != 1
        or not layer.get("visible", True)
        or layer["legend"]["visible"]
        or "display_stack" in view
        or any(guide["visible"] for guide in figure["guides"])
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
                caps = capabilities(binding)
                palette = caps.field_palette
                if custom := mark.get("field_palette"):
                    from sciplot_core.foundation.json_hashing import canonical_json_sha256
                    from sciplot_core.scalar_visual import normalize_opaque_colormap_colors

                    colors = normalize_opaque_colormap_colors(custom["colors"])
                    if not caps.physical_layout or custom["sha256"] != canonical_json_sha256(
                        colors
                    ):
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
                    z_label=normalize_label(z["label"] or "Z", unit=z["unit"]),
                    z_unit=z["unit"],
                    color_range=mark["color_range"],
                    colormap_name=palette,
                    colormap_colors=colors,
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

    layer = views[0]["layers"][0]  # The scalar authority admits exactly one layer.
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
