"""Publication QA from the actual native text renderer, with no global residue."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from importlib import import_module
from itertools import chain
from math import isclose
from typing import TYPE_CHECKING, Any, TypedDict, Unpack
from weakref import ref

from sciplot_core.plot_backends.figure_marks import coordinates, fraction, mark_path
from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_backends.managed import NativeCategoryOmission
from sciplot_core.plot_backends.native_primitives import NATIVE_MEASUREMENT_DPI
from sciplot_core.plot_grammar.mark_geometry import (
    Geometry,
    Point,
    mark_data_geometry,
    polygon_appearance,
    visible_mark,
)
from sciplot_core.plot_layout.decorations import PT_MM
from sciplot_core.style_values import physical_size_points


if TYPE_CHECKING:
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QPainter


class _MarkerOptions(TypedDict, total=False):
    markername: str
    markersize: float
    scaling: object
    clip: QRectF | None
    cmap: object
    colorvals: object
    scaleline: bool
    equalarea: bool


_PATH_MARKS = {"polygon", "stick", "segment", "line", "bar", "band", "errorbar", "boxplot"}
_NATIVE_MARKS = _PATH_MARKS | {"point"}


def _check_profile_ticks(nodes, observations, result):
    """Veusz can suppress text without removing a tick from the document."""
    missing = {}
    for node in nodes:
        if node["type"] != "axis" or "axis_target" not in node:
            continue
        settings = node["settings"]
        if settings["hide"] or settings["TickLabels/hide"]:
            continue
        expected = len(settings["MajorTicks/manualTicks"])
        painted = sum(row["semantic_id"] == node["semantic_id"] for row in observations)
        if not settings["Label/hide"] and settings["label"]:
            painted -= 1
        if painted < expected:
            key = (node["view_id"], node["axis_target"], expected)
            missing.setdefault(key, {})[node["semantic_id"]] = max(0, painted)
    for (view_id, axis, expected), actual in missing.items():
        message = (
            f"Fewer than {expected} x labels fit per profile. Choose fewer ticks or a wider panel."
        )
        result["hard"].append(
            dict(
                code="tick_labels_omitted",
                semantic_id=axis,
                role="tick_label",
                view_id=view_id,
                actual=actual,
                expected=expected,
                message=message,
                suggestion=message,
            )
        )
        result["status"] = "failed"


def native_publication_qa(
    ir: dict[str, Any], loaded: Any, *, watch: dict[str, list[int]] | None = None
) -> dict[str, Any]:
    """Optionally reconcile requested zero-based XY samples with the native QA paint pass."""
    from sciplot_core.plot_layout import native_publication_qa as check

    nodes = drawing_plan(ir)
    metadata = {node["path"]: node for node in nodes if "semantic_id" in node}
    observations: list[dict[str, Any]] = []
    from collections import Counter
    from .native_primitives import _text

    expected_labels = {
        a["id"]: Counter(_text(t) for t in a["tick_labels"])
        for view in ir["views"]
        for a in view["axes"]
        if not view["layers"][0].get("facet")
        and a["decorations_visible"]
        and a.get("tick_labels_visible", True)
        and a.get("tick_notation") == "labels"
    }
    utils: Any = import_module("veusz.utils")
    original = utils.Renderer
    live_renderers: list[Any] = []
    dpi = NATIVE_MEASUREMENT_DPI
    physical = {}
    occurrences = {}
    watched_views = set()
    for view in ir["views"]:
        if watch and any(layer["id"] in watch for layer in view["layers"]):
            watched_views.add(view["id"])
        selected = [
            (layer, mark)
            for layer in view["layers"]
            for mark in layer["marks"]
            if layer.get("visible", True)
            and mark["style"].get("marker_density") == "physical"
            and visible_mark("point", mark["style"])
        ]
        if not selected:
            continue
        selection = physical_marker_occurrence(ir, view)
        occurrences[view["id"]] = selection
        for layer, mark in selected:
            path = mark_path(view["id"], layer["id"], mark["id"])
            physical[path] = (
                view["id"],
                [
                    (glyph.x_mm, glyph.y_mm)
                    for glyph in selection.glyphs
                    if glyph.representative.mark_id == mark["id"]
                ],
            )
    painted: dict[str, list[tuple[float, float]]] = {}
    records: dict[str, tuple[bool, int | None]] = {}
    original_markers = utils.plotMarkers if physical or watched_views else None

    def observed_markers(
        painter: QPainter,
        xs: Iterable[float],
        ys: Iterable[float],
        *args: object,
        **kwargs: Unpack[_MarkerOptions],
    ) -> object:
        result = original_markers(painter, xs, ys, *args, **kwargs)
        widget = getattr(painter, "widget", None)
        path = widget.path if widget is not None else ""
        watching = metadata.get(path, {}).get("view_id") in watched_views
        if watching:
            # One point widget per native mark. The cumulative record count
            # includes all finite runs and detects suppressed duplicate paths.
            count = getattr(painter.device(), "drawItemCount", None)
            records[path] = kwargs.get("equalarea", False), count() if count else None
        if path in physical or watching:
            clip = kwargs.get("clip")
            factor = 25.4 / dpi
            painted.setdefault(path, []).extend(
                (float(x) * factor, float(y) * factor)
                for x, y in zip(xs, ys, strict=True)
                if clip is None
                or (clip.left() <= x <= clip.right() and clip.top() <= y <= clip.bottom())
            )
        return result

    def factory(*args: Any, **kwargs: Any) -> Any:
        renderer = original(*args, **kwargs)
        # Veusz sometimes calls Renderer(...).render() inline.  Keep that
        # temporary alive through painting without a renderer -> self cycle.
        live_renderers.append(renderer)
        painter = args[0]
        widget = getattr(painter, "widget", None)
        path = widget.path if widget is not None else ""
        meta = metadata.get(path)
        # Renderers retain their Qt painter.  An instance override that closes
        # over the renderer (or one of its bound methods) forms a cycle and can
        # postpone painter destruction until a later garbage-collection pass.
        renderer_ref = ref(renderer)
        render = type(renderer).render

        def measured() -> Any:
            live_renderer = renderer_ref()
            if live_renderer is None:
                raise RuntimeError("The native text renderer expired before measurement.")
            result = render(live_renderer)
            if meta is not None:
                bounds = live_renderer.getBounds()
                factor = 25.4 / dpi
                record: dict[str, Any] = {
                    key: meta[key]
                    for key in ("semantic_id", "role", "view_id", "allowed_bounds_mm")
                    if key in meta
                }
                record["bounds_mm"] = [
                    float(bounds[0]) * factor,
                    float(bounds[1]) * factor,
                    float(bounds[2] - bounds[0]) * factor,
                    float(bounds[3] - bounds[1]) * factor,
                ]
                record["text"] = str(args[4] if len(args) > 4 else kwargs.get("text", ""))
                if meta.get("iso_label"):
                    tight = live_renderer.getTightBounds()
                    record["rotated_mm"] = [
                        tight.cx * factor,
                        tight.cy * factor,
                        tight.xw * factor,
                        tight.yw * factor,
                        tight.angle,
                    ]
                observations.append(record)
                if record["semantic_id"] in expected_labels:
                    text = args[4] if len(args) > 4 else kwargs["text"]
                    expected_labels[record["semantic_id"]][text] -= 1
            return result

        renderer.render = measured
        return renderer

    try:
        utils.Renderer = factory
        if original_markers is not None:
            utils.plotMarkers = observed_markers
        helper = import_module("veusz.document").PaintHelper(
            loaded, loaded.pageSize(0, dpi=(dpi, dpi), integer=False), dpi=(dpi, dpi)
        )
        loaded.paintTo(helper, 0)
    finally:
        utils.Renderer = original
        if original_markers is not None:
            utils.plotMarkers = original_markers
        live_renderers.clear()
    for axis, counts in expected_labels.items():
        if missing := list(counts.elements()):
            raise NativeCategoryOmission(axis, missing, ir["ir_hash"])
    expected_ids = sorted(
        {
            node["semantic_id"]
            for node in nodes
            if node["type"] in {"label", "axis", "key", "colorbar"} and "semantic_id" in node
        }
    )
    scales = {scale["id"]: scale for scale in ir["scales"]}
    points: list[dict[str, float | str]] = []
    adaptive_counts: dict[str, int] = {}
    for path, (view_id, wanted) in physical.items():
        actual = painted.get(path, [])
        if len(actual) != len(wanted) or any(
            not isclose(a, b, abs_tol=0.12)
            for observed, predicted in zip(sorted(actual), sorted(wanted), strict=True)
            for a, b in zip(observed, predicted, strict=True)
        ):
            raise ValueError(
                "The native painter's physical marker centers do not match the approved occurrence."
            )
        adaptive_counts[view_id] = adaptive_counts.get(view_id, 0) + len(actual)
        points.extend({"view_id": view_id, "x_mm": x, "y_mm": y} for x, y in actual)
    panels = {panel["view_id"]: panel for panel in ir["layout"].get("panels", ())}
    drawn_marks: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    bound = ir.get("rendering_contract") is not None
    native_marks = _NATIVE_MARKS | {"rule"}
    has_targets = any(item["role"] in {"annotation", "legend"} for item in observations)
    for view in ir["views"] if has_targets else ():
        if view.get("coordinate", {}).get("kind") == "cartesian_3d":
            continue
        panel = panels[view["id"]]
        x0, y0, width, height = panel["plot_mm"]
        for layer in view["layers"]:
            if layer["role"] == "media" or not layer.get("visible", True):
                continue
            # Anchors position text. They are not painted data points.
            if all(m["type"] == "text" for m in layer["marks"]):
                continue
            marks = (
                [mark for mark in layer["marks"] if mark["type"] in native_marks] if bound else []
            )
            if marks:
                for mark in marks:
                    kind = mark["type"]
                    style = mark["style"]
                    if not visible_mark(kind, style):
                        continue
                    if "matrix_plot" in view or "record_plot" in view:
                        drawn_marks[mark["id"]] = layer, mark
                        continue
                    if kind == "point" and style.get("marker_density") == "physical":
                        continue  # already checked on the actual painter
                    if kind == "point":
                        points.extend(
                            _native_marker_centers(
                                ir,
                                view["id"],
                                layer,
                                scales,
                                panel["plot_mm"],
                                style["marker_thin_factor"],
                            )
                        )
                    else:
                        drawn_marks[mark["id"]] = layer, mark
                continue
            vertices = _displayed_vertices(ir, layer)
            for x, y in vertices:
                if x is not None and y is not None:
                    points.append(
                        {
                            "view_id": view["id"],
                            "x_mm": x0 + fraction(x, scales[layer["x_scale"]]) * width,
                            "y_mm": y0 + (1 - fraction(y, scales[layer["y_scale"]])) * height,
                        }
                    )
    geometry, patterned = _native_mark_geometry(ir, nodes, scales, panels, drawn_marks)
    result: dict[str, Any] = check(
        ir["layout"],
        observations,
        expected_text_ids=expected_ids,
        data_points=points,
        **({"data_geometry": geometry} if geometry else {}),
    )
    _check_profile_ticks(nodes, observations, result)
    from .key_layout import audit_keys

    from .figure_marks import graph_path
    from .figure_audit import check_aspect

    for view in ir["views"]:
        if "aspect" in view:
            graph = loaded.resolveWidgetPath(None, graph_path(view["id"]))
            lft, top, right, bottom = helper.widgetBounds(graph)
            bleed = panels[view["id"]].get("bleed_mm", 0)
            measured = check_aspect(
                view,
                scales,
                (right - lft) * 25.4 / dpi - 2 * bleed,
                (bottom - top) * 25.4 / dpi - 2 * bleed,
            )
            result.setdefault("equal_aspect", []).append(measured)
    if result["soft"]:
        _response_conflicts(ir, result, panels, observations, geometry)
    audit_keys(ir, nodes, loaded, helper, dpi, result, observations)
    from .bar_ink import audit_bars

    audit_bars(ir, result)
    from .stacked_bars import audit as audit_stacks

    audit_stacks(nodes, observations, result)
    from .key_layout import Ink
    from sciplot_core.plot_layout.publication import measure_views

    parents = {p["parent_view"] for p in panels.values() if "parent_view" in p}
    ink = {
        v["id"]: Ink(ir, v, panels[v["id"]]["plot_mm"]) for v in ir["views"] if v["id"] in parents
    }
    measure_views(ir, result, observations, ink)
    if any("callout" in v for v in ir["views"]):
        from .view_lines import audit

        audit(nodes, observations, result, ink)
    spectral_clearance(ir, result, observations, panels)
    from .point_labels import audit as audit_labels

    audit_labels(ir, result, observations, panels, nodes, loaded)
    if any(v.get("coordinate", {}).get("kind") == "cartesian_3d" for v in ir["views"]):
        from .spatial import verify_labels

        verify_labels(ir, observations, result)
    if any(
        "mirror_side" in v
        or "facet_strip" in v
        or "matrix_plot" in v
        or "record_plot" in v
        or "pathway" in v
        or "radial_scaling" in v.get("coordinate", {})
        for v in ir["views"]
    ):
        from .vector_path import verify_captions

        verify_captions(nodes, observations, result)
    if patterned:
        result["limitations"].append("Dashed and dotted line stroke collisions are not assessed.")
    if occurrences:
        result["physical_markers"] = {}
        for view_id, selection in occurrences.items():
            shared = [
                len(glyph.observations) for glyph in selection.glyphs if len(glyph.observations) > 1
            ]
            result["physical_markers"][view_id] = {
                "status": "verified",
                "counts": selection.counts,
                "adaptive_painted": adaptive_counts[view_id],
                "coincident_glyphs": len(shared),
                "coincident_observations": sum(shared),
                "unavoidable_collisions": list(selection.collisions),
            }
    if watch is not None:
        from .observed_marks import watched_points
        from .observed_geometry import observe_regions

        result["watched"], result["observed_counts"] = watched_points(
            ir, watch, occurrences, painted, records
        )
        result["regions"] = observe_regions(ir, nodes, helper, dpi, watch, result["watched"])
    result["observations"] = observations
    result["renderer"] = "veusz.native-text-bounds"
    result["dpi"] = dpi
    return result


def _native_marker_centers(
    ir: dict[str, Any],
    view: str,
    layer: dict[str, Any],
    scales: dict[str, Any],
    plot: list[float],
    stride: int,
) -> Iterator[dict[str, Any]]:
    from sciplot_core.plot_grammar.marker_selection import paired_marker_centers

    for center in paired_marker_centers(
        coordinates(ir, layer),
        scales[layer["x_scale"]],
        scales[layer["y_scale"]],
        plot,
        stride=stride,
    ):
        yield {"view_id": view, "x_mm": center.x_mm, "y_mm": center.y_mm}


def _native_mark_geometry(
    ir: dict[str, Any],
    nodes: list[dict[str, Any]],
    scales: dict[str, Any],
    panels: dict[str, Any],
    drawn_marks: dict[str, tuple[dict[str, Any], dict[str, Any]]],
) -> tuple[dict[str, list[Geometry]], bool]:
    """Project lowered shapes and exact native XY operand runs, never the raw centers alone."""
    result: dict[str, list[Geometry]] = {}
    patterned = False
    for node in nodes if drawn_marks else ():
        identity = node.get("semantic_id")
        if identity not in drawn_marks:
            continue
        layer, mark = drawn_marks[identity]
        view = node["view_id"]
        px, py, width, height = panels[view]["plot_mm"]
        settings = node["settings"]
        x_scale, y_scale = scales[layer["x_scale"]], scales[layer["y_scale"]]

        stroke_radius = 0.0
        if node["type"] == "scipath":
            import json
            from .vector_path import outline

            spec = json.loads(settings["geometry"])
            result.setdefault(view, []).append(
                Geometry(
                    "polygon" if spec["fill"] else "path",
                    tuple(map(tuple, outline(spec))),
                    identity,
                    stroke_radius=spec["width"] * PT_MM / 2,
                )
            )
            continue
        if node["type"] == "xy" and mark["type"] in {"polygon", "bar"}:
            stroke_radius = physical_size_points(settings["PlotLine/width"]) * PT_MM / 2
            parts = [
                Geometry(
                    "path", tuple(zip(settings["xData"], settings["yData"], strict=True)), identity
                )
            ]
        elif node["type"] == "xy":
            if settings.get("PlotLine/style", "solid") != "solid":
                patterned = True
                continue  # Native dash phase is not predicted by centerline QA.
            stroke_radius = physical_size_points(settings["PlotLine/width"]) * PT_MM / 2
            # Native XY references the sealed display arrays, or original paired
            # arrays when there is no display-only transformation.
            columns = ir["datasets"][layer["dataset_id"]]["columns"]
            paired = {role: columns[layer["mappings"][role]]["values"] for role in ("x", "y")}
            display = ir.get("display_curves", {}).get(identity, {}).get("curve")
            if isinstance(settings["xData"], list):
                mark = {
                    k: v
                    for k, v in mark.items()
                    if k not in ("parts", "interpolation", "area_fill")
                }
                display = None
                paired = {"x": settings["xData"], "y": settings["yData"]}
            parts = mark_data_geometry(paired, mark, display=display)
        elif node["type"] == "boxplot":
            parts = mark_data_geometry(coordinates(ir, layer), mark)
        elif node["type"] == "line":
            if mark["type"] in {"segment", "stick", "rule"}:
                stroke_radius = physical_size_points(settings["Line/width"]) * PT_MM / 2
            points: tuple[Point, ...] = (
                (settings["xPos"][0], settings["yPos"][0]),
                (settings["xPos2"][0], settings["yPos2"][0]),
            )
            parts = [Geometry("path", points, identity)]
        else:
            if settings["Fill/transparency"] == 100 and settings["Line/hide"]:
                continue  # A transparent bar's native polygon has no drawn border.
            points = tuple(zip(settings["xPos"], settings["yPos"], strict=True))
            parts = (
                [Geometry("polygon", points, identity)]
                if mark["type"] in {"errorbar", "segment", "line"}
                else polygon_appearance(points, mark)
            )

        for part in parts:
            if settings.get("positioning") == "relative":
                physical = tuple((px + x * width, py + (1 - y) * height) for x, y in part.points)
            else:
                physical = tuple(
                    (px + fraction(x, x_scale) * width, py + (1 - fraction(y, y_scale)) * height)
                    for x, y in part.points
                )
            result.setdefault(view, []).append(
                Geometry(part.kind, physical, identity, stroke_radius=stroke_radius)
            )
    return result, patterned


def _displayed_vertices(ir: dict[str, Any], layer: dict[str, Any]) -> Iterator[tuple[Any, Any]]:
    """Text collision checks consume the exact line arrays used by native lowering."""
    display = ir.get("display_curves", {})
    curves = [display[mark["id"]]["curve"] for mark in layer["marks"] if mark["id"] in display]
    if curves:
        return chain.from_iterable(zip(curve["x"], curve["y"], strict=True) for curve in curves)
    data = coordinates(ir, layer)
    if "z" in data:
        return (
            (x, y) for x, y, z in zip(data["x"], data["y"], data["z"], strict=True) if z is not None
        )
    if "y" in data:
        return zip(data["x"], data["y"], strict=True)
    # Validated band-only layers have bounds, not a center curve.
    return (
        point
        for mark in layer["marks"]
        for geometry in mark_data_geometry(data, mark)
        for point in geometry.points
    )


def spectral_clearance(ir, report, observations, panels):
    """Test the measured 720 dpi labels against real display paths, labels and leaders."""
    from .key_layout import Ink
    from sciplot_core.plot_layout.publication import _rectangle_gap
    from sciplot_core.foundation.rectangle_geometry import segment_box_distance

    pairs = []
    for view in ir["views"]:
        key = view["id"]
        prefix = f"decoration:{key[5:].partition(':segment:')[0]}:"
        targets = {prefix + k for k in view.get("peak_callouts", {})}
        if view.get("reference_track"):
            targets.add(view["layers"][0]["id"])
        if not targets:
            continue
        ink = Ink(ir, view, panels[key]["plot_mm"])
        marks = list(ink.per_mark())
        for text in observations:
            identity = text["semantic_id"]
            if identity not in targets or text.get("view_id") != key:
                continue
            bounds = text["bounds_mm"]
            x, y, w, h = bounds
            gaps = [(other, shape.gaps(bounds)[1]) for other, shape in marks]
            gaps.extend(
                (other["semantic_id"], _rectangle_gap(bounds, other["bounds_mm"]))
                for other in observations
                if other["semantic_id"] != identity and other.get("view_id") == key
            )
            for name, plan in view.get("peak_callouts", {}).items():
                if prefix + name != identity:
                    distance = (
                        segment_box_distance(*plan["leader_mm"], [x, y, x + w, y + h]) - 0.3 * PT_MM
                    )
                    gaps.append((prefix + name + ":guide", distance))
            for other, gap in gaps:
                row = dict(
                    semantic_id=identity,
                    other_id=other,
                    gap_mm=round(gap, 6),
                    threshold_mm=ink.gap,
                    deficit_mm=round(max(0, ink.gap - gap), 6),
                )
                pairs.append(row)
                if gap < ink.gap:
                    report["hard"].append(dict(code="spectral_clearance", view_id=key, **row))
                    report["status"] = "failed"
    if pairs:
        report["measurement"]["spectral_clearance"] = pairs
        report["checks"].append("spectral_clearance")


def _response_conflicts(ir, report, panels, observations, geometry):
    """Require space for an actual mark under a measured in-frame legend or bracket."""
    for issue in report["soft"]:
        if issue["code"] != "text_data_collision" or not issue.get("overlapping_mark_ids"):
            continue
        label = next((t for t in observations if t["semantic_id"] == issue["semantic_id"]), None)
        if not label or label.get("view_id") not in panels:
            continue
        owner = label["view_id"]
        view = next(v for v in ir["views"] if v["id"] == owner)
        if "coordinate" in view or "display_stack" in view:
            continue
        if label["role"] != "legend" and not any(
            d["type"] in ("bracket", "peak_callout") and d["id"] in label["semantic_id"]
            for d in view.get("decorations", ())
        ):
            continue
        frame = panels[owner]["plot_mm"]
        x, y, w, h = label["bounds_mm"]
        for layer in view["layers"]:
            ids = {m["id"] for m in layer["marks"] if m["type"] in ("bar", "errorbar", "line")}
            hit = ids.intersection(issue["overlapping_mark_ids"])
            if not hit:
                continue
            horizontal = view.get("orientation") == "horizontal_bars"
            i = 0 if horizontal else 1
            start, span = (x, w) if horizontal else (y, h)
            if start < frame[i] - 0.3 or start + span > frame[i] + frame[i + 2] + 0.3:
                continue
            low = start + span / 2 < frame[i] + frame[i + 2] / 2
            if low == horizontal and "bar" in {m["type"] for m in layer["marks"]}:
                continue
            values = [p[i] for g in geometry[owner] if g.mark_id in hit for p in g.points]
            deficit = start + span - min(values) if low else max(values) - start
            if deficit <= 0:
                continue
            report["hard"].append(
                dict(
                    code="response_clearance",
                    view_id=owner,
                    semantic_id=label["semantic_id"],
                    other_id=sorted(hit)[0],
                    scale_id=layer["xy"[i] + "_scale"],
                    edge=(("left", "right"), ("top", "bottom"))[i][not low],
                    deficit_mm=round(deficit + 0.45, 6),
                )
            )
            report["status"] = "failed"
