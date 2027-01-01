"""Data-space geometry for extent and window intersection, preserving gaps/order.

Physical marker, glyph and error-cap sizes belong to layout. A rule's domain
spanning direction has no independent extent and cannot bootstrap an auto axis.
"""

from collections.abc import Iterator
from dataclasses import dataclass
import math
from typing import Any

from sciplot_core.foundation.rectangle_geometry import clip_segment, segment_box_distance
from sciplot_core.style_values import marker_transparency

Point = tuple[float, float]


@dataclass(frozen=True)
class Geometry:
    kind: str
    points: tuple[Point, ...]
    mark_id: str | None = None
    run_index: int = 0
    stroke_radius: float = 0.0
    rings: tuple[tuple[Point, ...], ...] = ()
    error_axis: str | None = None

    def __post_init__(self):
        # Native nodes retain only the flattened odd-even operands. Recover rings
        # for physical ink checks after projection, including guide placement.
        if (
            self.kind == "polygon"
            and not self.rings
            and self.points
            and self.points.count(self.points[0]) >= 3
        ):
            borders = split_rings(self.points)
            if borders:
                object.__setattr__(self, "rings", borders)


def split_rings(points):
    anchor = points[0]
    end = points.index(anchor, 1)
    rings = [points[:end]]
    while end + 1 < len(points):
        begin = end + 1
        try:
            end = points.index(anchor, begin)
        except ValueError:
            return ()
        if end - begin < 4 or points[end - 1] != points[begin]:
            return ()
        rings.append(points[begin : end - 1])
    return tuple(rings)


def _runs(rows: Any) -> Iterator[list[Any]]:
    run: list[Any] = []
    for row in rows:
        if any(value is None for value in row):
            if run:
                yield run
                run = []
        else:
            run.append(row)
    if run:
        yield run


def measured_pair_runs(data: dict[str, list[Any]]) -> Iterator[tuple[int, int, int, float, float]]:
    """Run identity, offset and original paired index; gaps never compress row identity."""
    run, offset = 0, 0
    for index, (x, y) in enumerate(zip(data["x"], data["y"], strict=True)):
        if x is None or y is None:
            if offset:
                run += 1
                offset = 0
            continue
        yield run, offset, index, x, y
        offset += 1


def fraction(value: float, scale: dict[str, Any]) -> float:
    """Project through the actual axis, including right-axis ranges and reversal."""
    low, high = scale["domain"]
    if scale["transform"] == "log":
        value, low, high = math.log10(value), math.log10(low), math.log10(high)
    result = (value - low) / (high - low)
    return float(1 - result if scale["direction"] == "descending" else result)


def error_caps(
    points: tuple[Point, ...], cap_width_pt: float, plot_width_mm: float
) -> tuple[tuple[Point, Point], ...]:
    """The same normalized cap segments used by the native line primitive."""
    half_cap = cap_width_pt * 25.4 / 72 / plot_width_mm / 2
    return tuple(((x - half_cap, y), (x + half_cap, y)) for x, y in points)


def baseline_visible(mark, scale, container, height_mm):
    """A horizontal stroke only collides at the same physical ordinate."""
    if "baseline_border_visible" in mark["style"]:
        return mark["style"]["baseline_border_visible"]
    at = fraction(mark["baseline"], scale)
    return not any(
        container["frame_sides"][side] and abs(at - edge) * height_mm <= 1e-7
        for side, edge in (("bottom", 0), ("top", 1))
    )


def polygon_borders(
    points: tuple[Point, ...], mark: dict[str, Any]
) -> tuple[tuple[Point, ...], ...]:
    if mark["type"] == "bar" and mark["style"].get("baseline_border_visible") is False:
        # A single open contour includes every segment of both outer arcs.
        return ((*points[1:], points[0]),)
    if (
        mark["type"] == "polygon"
        and points.count(points[0]) >= 3
        and (rings := split_rings(points))
    ):
        return tuple((*ring, ring[0]) for ring in rings)
    return ((*points, points[0]),)


def polygon_appearance(points: tuple[Point, ...], mark: dict[str, Any]) -> list[Geometry]:
    if round((1 - mark["style"]["fill_opacity"]) * 100) < 100:
        return [Geometry("polygon", points, mark["id"])]
    return [Geometry("path", border, mark["id"]) for border in polygon_borders(points, mark)]


def visible_mark(kind: str, style: dict[str, Any]) -> bool:
    """Ignore fully transparent drawings, not hidden original observations."""
    if kind in {"polygon", "band", "bar", "boxplot"}:
        return bool(round((1 - style["fill_opacity"]) * 100) < 100 or style["border_width_pt"] > 0)
    if kind == "point":
        return style["marker"] != "none" and marker_transparency(style["marker_opacity"]) < 100
    return bool(round((1 - style.get("line_opacity", 1)) * 100) < 100)


def data_coordinates(
    datasets: dict[str, dict[str, Any]], layer: dict[str, Any]
) -> dict[str, list[Any]]:
    columns = datasets[layer["dataset_id"]]["columns"]
    if layer.get("half_density"):
        from .boxplots import half_density

        return half_density(columns)
    data = {name: list(columns[column]["values"]) for name, column in layer["mappings"].items()}
    if "parameter" in data:
        data["group_id"] = data["parameter"]
    if "dx" in data:
        for dim in "xy":
            data[dim + "_end"] = [
                a + layer["vector_scale"] * d
                for a, d in zip(data[dim], data["d" + dim], strict=True)
            ]
    if (
        "point_dodge" not in layer
        and any(m["type"] == "point" for m in layer["marks"])
        and (
            width := next((m["width_data"] for m in layer["marks"] if m["type"] == "boxplot"), None)
        )
    ):
        from .boxplots import jitter

        values = [
            v
            for ds in datasets.values()
            for v in ds["columns"].get("y", {}).get("values", ())
            if v is not None
        ]
        data["x"] = jitter(
            data["x"], width, data["y"], span=max(values) - min(values) if values else None
        )
    if "category_offset" in layer:
        dim = "y" if layer["mappings"]["y"] == "x" else "x"
        if "condition_name" in layer and any(m["type"] == "line" for m in layer["marks"]):
            # Only the projected path follows category slots. Frozen values stay
            # paired with their increasing source rows, even for a shuffled group.
            order = sorted(range(len(data[dim])), key=data[dim].__getitem__)
            data = {key: [values[i] for i in order] for key, values in data.items()}
        data[dim] = [v + layer["category_offset"] for v in data[dim]]
    return data


def coordinates(ir: dict[str, Any], layer: dict[str, Any]) -> dict[str, list[Any]]:
    data = data_coordinates(ir["datasets"], layer)
    if "point_dodge" in layer:
        if layer["point_dodge"] != "none" and any(m["type"] == "point" for m in layer["marks"]):
            from sciplot_core.plot_layout.beeswarm import project

            project(ir, layer, data)
    elif layer.get("specimens") or {"point", "boxplot"} <= {m["type"] for m in layer["marks"]}:
        from sciplot_core.plot_grammar.boxplots import specimen_positions

        category, value = ("y", "x") if layer["mappings"]["y"] == "x" else ("x", "y")
        data[category] = specimen_positions(ir, layer, data[value])
        if "category_offset" in layer:
            data[category] = [v + layer["category_offset"] for v in data[category]]
    return data


def mark_data_geometry(
    data: dict[str, list[Any]],
    mark: dict[str, Any],
    *,
    display: dict[str, Any] | None = None,
    axis_min=None,
) -> list[Geometry]:
    """The one data-primitive writer for viewport projection and native adapters.

    Error bars and rules intentionally retain the historical paired-presence
    prerequisite. Band polygons independently consume contiguous x/low/high.
    """
    result: list[Geometry] = []
    kind = mark["type"]
    if mark.get("horizontal"):
        original = dict(x=data["y"], y=data["x"])
        if display:
            display = dict(display, x=display["y"], y=display["x"])
        if "x_end" in data:
            original["y_end"] = data["x_end"]
        return [
            Geometry(p.kind, tuple((y, x) for x, y in p.points), p.mark_id)
            for p in mark_data_geometry(
                original, dict(mark, horizontal=False), axis_min=axis_min, display=display
            )
        ]
    if kind == "line" and ("interpolation" in mark or "area_fill" in mark):
        from .line_display import geometry

        return geometry(data, mark, display, axis_min)
    if "parts" in mark:
        return [
            Geometry(
                "path" if kind == "line" else "polygon", tuple(map(tuple, p["points"])), mark["id"]
            )
            for p in mark["parts"]
        ]
    if kind == "polygon" or (
        kind == "line" and data.keys() & {"group_id", "order", "cycle_id", "branch_id"}
    ):
        from .vertices import paths, odd_even

        for _, rings in paths(data, kind == "polygon"):
            if kind == "polygon":
                result.append(
                    Geometry(
                        "polygon",
                        odd_even(rings),
                        mark["id"],
                        rings=tuple(rings) if len(rings) > 1 else (),
                    )
                )
            else:
                result.extend(
                    Geometry("path", tuple(run), mark["id"])
                    for ring in rings
                    for run in _runs(ring)
                    if len(run) >= 2
                )
        if not result:
            raise ValueError("No drawable path.")
        return result
    if kind == "stick":
        from .sticks import stems

        return stems(data, mark)
    if kind == "segment":
        for x, y, u, v in zip(*(data[k] for k in ("x", "y", "x_end", "y_end")), strict=True):
            if None in (x, y, u, v) or (x, y) == (u, v) and not mark.get("paired"):
                raise ValueError("A segment requires two distinct finite endpoints.")
            result.append(Geometry("path", ((x, y), (u, v)), mark["id"]))
        return result
    if kind == "scalar_grid":
        from .scalar_grids import scalar_grid_edges

        left, right = scalar_grid_edges(mark["grid"]["x_values"])
        bottom, top = scalar_grid_edges(mark["grid"]["y_values"])
        return [Geometry("polygon", ((left, bottom), (right, bottom), (right, top), (left, top)))]
    if kind == "band" and "x_low" in data:
        # Construct the same contiguous interval runs, then exchange axes.
        original = dict(x=data["y"], y=data["x"], y_low=data["x_low"], y_high=data["x_high"])
        return [
            Geometry(g.kind, tuple((v, u) for u, v in g.points), g.mark_id)
            for g in mark_data_geometry(original, mark)
        ]
    if kind == "band":
        for run in _runs(zip(data["x"], data["y_low"], data["y_high"], strict=True)):
            if len(run) >= 2:
                result.append(
                    Geometry(
                        "polygon",
                        tuple((x, low) for x, low, _ in run)
                        + tuple((x, high) for x, _, high in reversed(run)),
                        mark.get("id"),
                    )
                )
    elif kind == "boxplot":
        from .boxplots import box_summary

        box = box_summary(mark)
        center, half = mark["position"] + mark.get("category_offset", 0), mark["width_data"] / 2
        rectangle = (
            (center - half, box.q1),
            (center + half, box.q1),
            (center + half, box.q3),
            (center - half, box.q3),
        )
        result.extend(polygon_appearance(rectangle, mark))
        paths = [
            ((center, box.whisker_low), (center, box.q1)),
            ((center, box.q3), (center, box.whisker_high)),
            ((center - half, box.median), (center + half, box.median)),
        ]
        cap = half * mark["style"].get("cap_fraction", 0.5)
        paths.extend(
            ((center - cap, y), (center + cap, y)) for y in (box.whisker_low, box.whisker_high)
        )
        result.extend(Geometry("path", path, mark.get("id")) for path in paths)
    elif kind == "line":
        x, y = data["x"], data["y"]
        if display is not None:
            x, y = display["x"], display["y"]
        result.extend(
            Geometry("path", tuple(run), mark.get("id"))
            for run in _runs(zip(x, y, strict=True))
            if len(run) >= 2
        )
    elif kind == "point":
        # Only presentation can select a painted subset; every paired mark is
        # still part of the measured plot extent and keeps its finite-run offset.
        result.extend(
            Geometry("point", ((x, y),), mark.get("id"), offset)
            for _, offset, _, x, y in measured_pair_runs(data)
        )
    else:
        for index, (x, y) in enumerate(zip(data["x"], data["y"], strict=True)):
            if x is None or y is None:
                continue
            if kind == "bar":
                from .stacked_bars import segment_at

                segment = segment_at(mark, x)
                half, baseline = (
                    mark["width_data"] / 2,
                    segment["base"] if segment else mark["baseline"],
                )
                tip = segment["tip"] if segment else y
                if mark.get("span"):
                    baseline, tip = y, data["y_end"][index]
                    if not baseline < tip:
                        raise ValueError("span_bar requires increasing measured endpoints.")
                result.append(
                    Geometry(
                        "polygon",
                        (
                            (x - half, baseline),
                            (x + half, baseline),
                            (x + half, tip),
                            (x - half, tip),
                        ),
                        mark.get("id"),
                    )
                )
            elif kind == "errorbar":
                for d in "xy":
                    if d + "_low" not in data:
                        continue
                    low, high = data[d + "_low"][index], data[d + "_high"][index]
                    if low is not None and high is not None:
                        points = ((low, y), (high, y)) if d == "x" else ((x, low), (x, high))
                        result.append(Geometry("path", points, mark.get("id"), index, error_axis=d))
            elif kind == "rule":
                result.append(Geometry(mark["orientation"], ((x, y),), mark.get("id")))
            else:  # text anchors
                result.append(Geometry("point", ((x, y),)))
    return result


def layer_geometry(
    layer: dict[str, Any],
    datasets: dict[str, dict[str, Any]],
    *,
    display_curves: dict[str, Any] | None = None,
) -> list[Geometry]:
    data = data_coordinates(datasets, layer)
    if layer["role"] == "media":
        x, w = data["x"]
        y, h = data["y"]
        return [Geometry("polygon", ((x, y), (x, h), (w, h), (w, y)), layer["id"])]
    return [
        item
        for mark in layer["marks"]
        for item in mark_data_geometry(
            data,
            mark,
            display=(display_curves or {}).get(mark["id"], {}).get("curve"),
        )
    ]


def extent_values(geometry: list[Geometry], dimension: str) -> list[float]:
    index = 0 if dimension == "x" else 1
    spanning = "horizontal" if dimension == "x" else "vertical"
    return [point[index] for item in geometry if item.kind != spanning for point in item.points]


def _in_polygon(point: Point, polygon: tuple[Point, ...]) -> bool:
    x, y = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        if (current[1] > y) != (previous[1] > y):
            crossing = current[0] + (y - current[1]) * (previous[0] - current[0]) / (
                previous[1] - current[1]
            )
            if x < crossing:
                inside = not inside
        previous = current
    return inside


def geometry_intersects_box(item: Geometry, box: list[float], *, include_fill: bool = True) -> bool:
    """Test a point/path/filled polygon against [min_x, min_y, max_x, max_y]."""
    x0, y0, x1, y1 = box
    points = item.points
    if item.rings:
        return any(
            geometry_intersects_box(
                Geometry("path", (*ring, ring[0]), stroke_radius=item.stroke_radius), box
            )
            for ring in item.rings
        ) or (include_fill and sum(_in_polygon((x0, y0), ring) for ring in item.rings) % 2 == 1)
    if any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in points):
        return True
    if radius := item.stroke_radius:
        # Compare the uncut centerline to the already graph-clipped target.
        # Reject cheap segment bounds first; retain ink bleeding in at a clip edge.
        return any(
            max(a[0], b[0]) >= x0 - radius
            and min(a[0], b[0]) <= x1 + radius
            and max(a[1], b[1]) >= y0 - radius
            and min(a[1], b[1]) <= y1 + radius
            and segment_box_distance(a, b, box) <= radius
            for a, b in zip(points, points[1:], strict=False)
        )
    if any(clip_segment(a, b, box) is not None for a, b in zip(points, points[1:], strict=False)):
        return True
    return item.kind == "polygon" and (
        clip_segment(points[-1], points[0], box) is not None
        or (include_fill and _in_polygon((x0, y0), points))
    )


def window_intersects(item: Geometry, x_scale: dict[str, Any], y_scale: dict[str, Any]) -> bool:
    """Intersect the geometry after the same axis transform as native drawing."""

    def coordinate(value: float, scale: dict[str, Any]) -> float:
        return math.log10(value) if scale["transform"] == "log" else value

    left, right = (coordinate(value, x_scale) for value in x_scale["domain"])
    bottom, top = (coordinate(value, y_scale) for value in y_scale["domain"])
    if item.kind == "vertical":
        return left <= coordinate(item.points[0][0], x_scale) <= right
    if item.kind == "horizontal":
        return bottom <= coordinate(item.points[0][1], y_scale) <= top
    points = tuple((coordinate(x, x_scale), coordinate(y, y_scale)) for x, y in item.points)
    return geometry_intersects_box(Geometry(item.kind, points), [left, bottom, right, top])
