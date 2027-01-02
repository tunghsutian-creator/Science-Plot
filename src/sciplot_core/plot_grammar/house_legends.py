"""Resolve the retained semantic inside-best policy before backend compilation."""

from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.plot_layout import resolve_guides
from sciplot_core.plot_layout.decorations import guide_metrics
from sciplot_core.rendering_contract import contract_value
from sciplot_core.rendering_contract.registry import unified
from sciplot_core.style_values import marker_transparency

from .house import StyleResolver
from .mark_geometry import (
    Geometry,
    Point,
    error_caps,
    fraction,
    geometry_intersects_box,
    layer_geometry,
    polygon_appearance,
    visible_mark,
)


_FOOTPRINT_MARKS = {"polygon", "segment", "stick", "bar", "band", "errorbar"}


def legend_marks(layer):
    """A shared condition key describes lightness, independent of the first sample."""
    marks = layer["marks"]
    if "legend_point_style" in layer:
        marks = [
            dict(m, style=layer["legend_point_style"]) if m["type"] == "point" else m for m in marks
        ]
    if "condition_tint" not in layer or not layer.keys() & {"condition_name", "condition_key"}:
        return marks
    from sciplot_core.rendering_contract.projection import tint

    edge = "#333333"
    fill = tint(edge, layer["condition_tint"])
    for kind in ("bar", "boxplot", "point"):
        mark = next((m for m in marks if m["type"] == kind), None)
        if mark:
            colors = (
                dict(marker="circle", marker_color=edge, marker_fill_color=fill)
                if kind == "point"
                else dict(border_color=edge, fill_color=fill)
            )
            return [dict(mark, style={**mark["style"], **colors})]
    return marks


def resolve_house_legends(
    spec: dict[str, Any],
    guides: list[dict[str, Any]],
    datasets: dict[str, Any],
    layout: dict[str, Any],
    resolver: StyleResolver,
    geometry: dict[str, list[Geometry]],
    resolved_views: list[dict[str, Any]],
) -> None:

    views = {view["id"]: view for view in resolved_views}
    scales = {scale["id"]: scale for scale in spec["scales"]}
    footprints = _FOOTPRINT_MARKS | {"boxplot"} if unified(resolver.binding) else _FOOTPRINT_MARKS
    for guide in guides:
        if guide["scope"] != "view":
            continue
        if (guide["entries"] or guide["location"] != "inside-best") and all(
            all(
                mark["type"] in {"segment", "stick", "polygon", "line", "point"}
                for mark in entry["marks"]
            )
            and len({mark["type"] for mark in entry["marks"]}) == len(entry["marks"])
            for entry in guide["entries"]
        ):
            guide["text_layout"] = "legend-metric-flow"
        if guide["location"] == "inside-best":
            view = views[guide["view_id"]]
            layers = {layer["id"]: layer for layer in view["layers"]}
            selected = [layers[entry["layer_id"]] for entry in guide["entries"]]
            if not selected:
                guide["location"] = "bottom-right"
                continue
            footprint_types = {
                mark["type"]
                for layer in view["layers"]
                if layer.get("visible", True)
                for mark in layer["marks"]
                if mark["type"] in footprints and visible_mark(mark["type"], mark["style"])
            }
            if footprint_types:
                # A drawn area stays an obstacle even when omitted from the
                # key. Use the active guide's own corner budget.
                guide["location"] = _occupied_corner(
                    guide, view, scales, layout, geometry, footprints
                )
                resolver.trace[f"{guide['id']}:inside_best"] = {
                    "geometry_policy": "mark_footprints_v1"
                    if "bar" in footprint_types
                    else "uncertainty_paths_v1",
                    "rendering_contract": resolver.binding,
                }
                continue
            if any(
                (layer["x_scale"], layer["y_scale"])
                != (selected[0]["x_scale"], selected[0]["y_scale"])
                for layer in selected
            ):
                fail(
                    "figure_legend_auto_scale_conflict",
                    "Inside-best requires one scale pair; provide a corner for multiple scales.",
                    "/guides/location",
                    "placement_scale_pair",
                )
            options: dict[str, Any] = {"size": f"{layout['width_mm']}x{layout['height_mm']}"}
            for dimension in ("x", "y"):
                scale = scales[selected[0][dimension + "_scale"]]
                options.update(
                    {
                        dimension + "_min": scale["domain"][0],
                        dimension + "_max": scale["domain"][1],
                        dimension + "scale": scale["transform"],
                        "reverse_" + dimension: scale["direction"] == "descending",
                    }
                )
            paths = None
            if all(
                mark["type"] in {"line", "point"} for layer in selected for mark in layer["marks"]
            ):
                # Layout shares the exact line runs and point anchors already
                # projected for domains and viewport validation.
                paths = [
                    path
                    for entry in guide["entries"]
                    for path in _legend_paths(entry, geometry[entry["layer_id"]])
                ]
            curves = []
            for entry, layer in zip(guide["entries"], selected, strict=True):
                if paths is not None:
                    pairs = []
                elif "y" in layer["mappings"]:
                    columns = datasets[layer["dataset_id"]]["columns"]
                    pairs = [
                        (x, y)
                        for x, y in zip(
                            columns[layer["mappings"]["x"]]["values"],
                            columns[layer["mappings"]["y"]]["values"],
                            strict=True,
                        )
                        if x is not None and y is not None
                    ]
                else:
                    pairs = [
                        point for mark in layer_geometry(layer, datasets) for point in mark.points
                    ]
                curves.append((entry["label"], pairs))
            native_frame = None
            if guide.get("text_layout") == "legend-metric-flow":
                _, _, width, height = next(
                    panel["plot_mm"]
                    for panel in layout["panels"]
                    if panel["view_id"] == guide["view_id"]
                )
                native_frame = guide, width, height
            placement, anchor = _placement(
                curves, options, resolver, paths=paths, native_frame=native_frame
            )
            if anchor is not None:
                guide["position_fraction"] = anchor
            guide["location"] = {
                "upper_right": "top-right",
                "upper_left": "top-left",
                "upper_center": "top-center",
                "lower_right": "bottom-right",
                "lower_left": "bottom-left",
            }[placement["position"]]


def _occupied_corner(
    guide: dict[str, Any],
    view: dict[str, Any],
    scales: dict[str, Any],
    layout: dict[str, Any],
    geometry: dict[str, list[Geometry]],
    footprints: set[str],
) -> str:
    px, py, width, height = next(
        panel["plot_mm"] for panel in layout["panels"] if panel["view_id"] == view["id"]
    )
    occupied: list[Geometry] = []
    for layer in view["layers"]:
        if not layer.get("visible", True):
            continue
        marks = {
            mark["id"]: mark
            for mark in layer["marks"]
            if mark["type"] in footprints | {"line", "point"}
            and visible_mark(mark["type"], mark["style"])
        }
        x_scale, y_scale = scales[layer["x_scale"]], scales[layer["y_scale"]]
        for item in geometry[layer["id"]]:
            mark = marks.get(item.mark_id)
            if mark is None or (
                mark["type"] == "point" and item.run_index % mark["style"]["marker_thin_factor"]
            ):
                continue
            points = tuple((fraction(x, x_scale), fraction(y, y_scale)) for x, y in item.points)
            if item.kind == "polygon":
                occupied.extend(polygon_appearance(points, mark))
            else:
                occupied.append(Geometry(item.kind, points))
            if mark["type"] == "errorbar":
                occupied.extend(
                    Geometry("path", cap)
                    for cap in error_caps(points, mark["style"]["cap_width_pt"], width)
                )

    boxes = "boxplot" in footprints and any(
        m["type"] == "boxplot" for e in guide["entries"] for m in e["marks"]
    )
    pad = 1.1 if boxes else 0

    def overlap(location: str) -> int:
        (candidate,) = resolve_guides(
            layout, [{**guide, "location": location}], native_key_corner_budget=True
        )
        x, y, w, h = candidate["rect_mm"]
        box = [
            (x - px - pad) / width,
            1 - (y + h - py + pad) / height,
            (x + w - px + pad) / width,
            1 - (y - py - pad) / height,
        ]
        return sum(geometry_intersects_box(item, box) for item in occupied)

    corners = ("top-right", "bottom-right", "top-left", "bottom-left")
    if boxes:
        corners = ("top-right", "top-left", "bottom-right", "bottom-left")
    return min(corners, key=overlap)


def _legend_paths(entry: dict[str, Any], geometry: list[Geometry]) -> list[tuple[Point, ...]]:
    marker_strides = {
        mark["id"]: mark["style"]["marker_thin_factor"]
        for mark in entry["marks"]
        if mark["type"] == "point" and marker_transparency(mark["style"]["marker_opacity"]) < 100
    }
    # Veusz applies the stride to each finite run before graph clipping.
    return [
        item.points
        for item in geometry
        if item.kind != "point"
        or (item.mark_id in marker_strides and item.run_index % marker_strides[item.mark_id] == 0)
    ]


def _placement(
    curves: list[tuple[str, list[Point]]],
    options: dict[str, Any],
    resolver: StyleResolver,
    *,
    paths: list[tuple[Point, ...]] | None,
    native_frame: tuple[dict[str, Any], float, float] | None = None,
) -> tuple[dict[str, Any], list[float] | None]:
    from sciplot_core.rendering_contract.current_inside_best import (
        anchor_fraction,
        clear_anchor,
        inside_best_geometry,
        score_inside_best,
    )

    binding = resolver.binding
    geometry = inside_best_geometry(
        curves,
        options,
        margins_mm={
            side: float(contract_value("frame." + side + "_mm", binding))
            for side in ("left", "right", "top", "bottom")
        },
        font_size_pt=float(contract_value("legend.font_size_pt", binding)),
        key_length_mm=float(contract_value("legend.key_length_mm", binding)),
        frame_visible=bool(contract_value("legend.frame_visible", binding)),
        paths=paths,
    )
    if geometry is not None:
        samples, footprint = geometry
        padding = float(contract_value("legend.edge_padding_mm", binding))
        clearance = float(contract_value("legend.curve_clearance_mm", binding))
        if native_frame is not None:
            guide, width, height = native_frame
            body_width, body_height, inset = guide_metrics(guide)
            columns = guide["columns"]
            footprint.update(
                columns=columns,
                rows=(len(guide["entries"]) + columns - 1) // columns,
                box_width_mm=body_width,
                box_height_mm=body_height,
                graph_width_mm=width,
                graph_height_mm=height,
                font_height_mm=inset,
            )
        placement = score_inside_best(
            samples,
            footprint,
            edge_padding_mm=padding,
            clearance_mm=clearance,
            wide=float(options["size"].split("x")[0]) >= 120,
        )
        anchor = anchor_fraction(placement)
        overlap = placement["candidates"][placement["position"]]["overlap_samples"]
        if overlap and native_frame is not None:
            free = clear_anchor(
                samples,
                frame=(width, height),
                box=(body_width, body_height),
                padding=padding,
                clearance=clearance,
            )
            if free is not None:
                anchor, overlap = free, 0
        resolver.trace["rendering:inside_best_binding"] = {
            "overlap_samples": overlap,
            "algorithm_id": contract_value("legend.inside_best_algorithm", binding),
            "rendering_contract": binding,
            **({"geometry_policy": "display_paths_v1"} if paths is not None else {}),
        }
        return placement, anchor
    raise ValueError("Select a corner for a legend on an almost constant axis.")
