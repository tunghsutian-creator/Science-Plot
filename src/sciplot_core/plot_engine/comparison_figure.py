"""Author a measured comparison from the exact bound dataset and reference view."""

from collections import defaultdict
from typing import Any

from sciplot_core.plot_grammar.authoring import summary_marks, view_legend
from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges
from sciplot_core.policy.current_categorical_geometry import summary_bar_fill, summary_bar_width
from sciplot_core.policy.visual_identity import DEFAULT_PALETTE_COLORS
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.task_semantic_axes import axis_spec


def _marks(kind: str, index: int, columns: dict[str, Any]) -> list[dict[str, Any]]:
    color = DEFAULT_PALETTE_COLORS[index % len(DEFAULT_PALETTE_COLORS)]
    if kind == "dma":
        # Only observed matches are drawn. A line could imply interpolation across gaps.
        return [{"id": f"point:{index}", "type": "point", "style": {"marker_color": color}}]
    if kind == "grouped":
        return summary_marks(index, width=summary_bar_width(len(columns["x"]["values"]), 2),
                             color=summary_bar_fill(color, 0, 1))
    grid = {ax + "_values": sorted(set(columns[ax]["values"])) for ax in ("x", "y")}
    if min(map(len, grid.values())) < 2:
        raise EngineError("comparison_grid_incomplete", "A native scalar comparison needs at least two shared positions on each axis.")
    span = max(abs(v) for v in columns["z"]["values"]) or 1.
    return [{"id": "mark:scalar", "type": "scalar_grid", "style": {}, "grid": grid, "color_range": [-span, span]}]


def comparison_figure(spec: dict[str, Any], evidence: dict[str, Any], datasets: dict[str, Any],
                      slots: dict[str, Any]) -> dict[str, Any]:
    """Replace the layers of a detached reference spec, retaining its exact style binding."""
    kind, pairs, axes = evidence["kind"], evidence["pairs"], evidence["axes"]
    view, = spec["views"]
    view["layers"] = []
    view.pop("display_stack", None)
    spec.update(annotations=[], domain_semantics=CURRENT_VIEW_V2, scales=[])
    # Each sample has one reference layer and one observed layer.
    wide = kind == "dma" and len(slots) > 8
    spec["guides"] = [] if kind == "scalar" else [view_legend(view_id=view["id"], columns=2 if wide else 1)]
    if wide:
        spec["layout"].update(width_mm=160, height_mm=100)
    if kind == "grouped" and len(pairs) > 6:
        spec["layout"]["width_mm"] = max(155, 12 * len(pairs))
    bounds: defaultdict[str, list[float]] = defaultdict(list)
    for i, (lid, slot) in enumerate(slots.items()):
        ds, label = slot["x"]["source_id"], slot["sample"]
        columns = datasets[ds]["columns"]
        for ax, column in columns.items():
            key = "y" if ax in ("y_low", "y_high") else ax
            if key in ("x", "y"):
                bounds[key].extend(v for v in column["values"] if v is not None)
        view["layers"].append({
            "id": lid, "dataset_id": ds, "mappings": {k: k for k in columns if k != "n"},
            "mapping_semantics": {ax: axes[ax]["quantity"] for ax in ("x", "y")},
            "x_scale": "scale:x", "y_scale": "scale:y", "z_order": i, "style": {},
            "role": "measurement", "label": label, "legend": {"visible": kind != "scalar", "label": label},
            "marks": _marks(kind, i, columns),
        })
    view["axes"] = []
    for ax, side in (("x", "bottom"), ("y", "left")):
        coord = dict(axes[ax])
        if kind == "grouped" and ax == "x":
            coord.update(label="Sample / condition", minimum=.5, maximum=len(pairs) + .5)
        if kind == "grouped" and ax == "y":
            bounds[ax].append(0.)
        if kind == "scalar":
            grid = view["layers"][0]["marks"][0]["grid"]
            lo, hi = scalar_grid_edges(grid[ax + "_values"])
            coord.update(minimum=lo, maximum=hi)
        scale, axis = axis_spec(ax, coord, side, coord["unit"], bounds[ax], {})
        if kind == "grouped" and ax == "x":
            axis.update(ticks=list(range(1, len(pairs) + 1)), ticks_mode="fixed",
                        tick_labels=[" / ".join(filter(None, (p["sample"], p["condition"]))) for p in pairs])
        spec["scales"].append(scale)
        view["axes"].append(axis)
    return spec
