"""Publication QA from the actual native text renderer, with no global residue."""

from collections.abc import Iterator
from importlib import import_module
from itertools import chain
from typing import Any
from weakref import ref

from sciplot_core.plot_backends.figure_marks import coordinates, fraction
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.mark_geometry import Geometry, Point, band_appearance, mark_data_geometry, visible_mark
from sciplot_core.rendering_contract.registry import CURRENT_HOUSE_CONTRACT_ID


def native_publication_qa(ir: dict[str, Any], loaded: Any) -> dict[str, Any]:
    from sciplot_core.plot_layout import native_publication_qa as check

    nodes = drawing_plan(ir)
    metadata = {node["path"]: node for node in nodes if "semantic_id" in node}
    observations: list[dict[str, Any]] = []
    utils: Any = import_module("veusz.utils")
    original = utils.Renderer
    live_renderers: list[Any] = []
    dpi = 150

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
                record: dict[str, Any] = {key: meta[key] for key in ("semantic_id", "role", "view_id", "allowed_bounds_mm") if key in meta}
                record["bounds_mm"] = [float(bounds[0]) * factor, float(bounds[1]) * factor,
                                       float(bounds[2] - bounds[0]) * factor, float(bounds[3] - bounds[1]) * factor]
                observations.append(record)
            return result
        renderer.render = measured
        return renderer

    try:
        utils.Renderer = factory
        helper = import_module("veusz.document").PaintHelper(loaded, loaded.pageSize(0, dpi=(dpi, dpi), integer=False), dpi=(dpi, dpi))
        loaded.paintTo(helper, 0)
    finally:
        utils.Renderer = original
        live_renderers.clear()
    expected_ids = sorted({node["semantic_id"] for node in nodes if node["type"] in {"label", "axis", "key", "colorbar"} and "semantic_id" in node})
    scales = {scale["id"]: scale for scale in ir["scales"]}
    points = []
    panels = {panel["view_id"]: panel for panel in ir["layout"].get("panels", ())}
    uncertainty: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    current = ir.get("rendering_contract", {}).get("contract_id") == CURRENT_HOUSE_CONTRACT_ID
    for view in ir["views"]:
        panel = panels[view["id"]]
        x0, y0, width, height = panel["plot_mm"]
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            marks = [mark for mark in layer["marks"] if mark["type"] in {"band", "errorbar"}] if current else []
            if marks:
                uncertainty.update({mark["id"]: (layer, mark) for mark in marks if visible_mark(mark["type"], mark["style"])})
                if all(mark["type"] in {"band", "errorbar"} for mark in layer["marks"]):
                    continue  # A center channel is not a drawn point by itself.
            for x, y in _displayed_vertices(ir, layer):
                if x is not None and y is not None:
                    points.append({"view_id": view["id"], "x_mm": x0 + fraction(x, scales[layer["x_scale"]]) * width,
                                   "y_mm": y0 + (1 - fraction(y, scales[layer["y_scale"]])) * height})
    geometry = _native_uncertainty_geometry(nodes, scales, panels, uncertainty)
    result: dict[str, Any] = check(ir["layout"], observations, expected_text_ids=expected_ids, data_points=points,
                                   **({"data_geometry": geometry} if geometry else {}))
    result["observations"] = observations
    result["renderer"] = "veusz.native-text-bounds"
    result["dpi"] = dpi
    return result


def _native_uncertainty_geometry(nodes: list[dict[str, Any]], scales: dict[str, Any], panels: dict[str, Any],
                                 uncertainty: dict[str, tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, list[Geometry]]:
    """Use the actual lowered native operands, including cap scale and width."""
    result: dict[str, list[Geometry]] = {}
    for node in nodes if uncertainty else ():
        identity = node.get("semantic_id")
        if identity not in uncertainty:
            continue
        layer, mark = uncertainty[identity]
        view = node["view_id"]
        px, py, width, height = panels[view]["plot_mm"]
        settings = node["settings"]
        points: tuple[Point, ...]
        if mark["type"] == "errorbar":
            kind = "path"
            points = ((settings["xPos"][0], settings["yPos"][0]), (settings["xPos2"][0], settings["yPos2"][0]))
        else:
            kind = "polygon"
            points = tuple(zip(settings["xPos"], settings["yPos"], strict=True))
        if settings["positioning"] == "axes":
            x_scale, y_scale = scales[layer["x_scale"]], scales[layer["y_scale"]]
            points = tuple((fraction(x, x_scale), fraction(y, y_scale)) for x, y in points)
        physical = tuple((px + x * width, py + (1 - y) * height) for x, y in points)
        result.setdefault(view, []).append(
            band_appearance(physical, mark) if kind == "polygon" else Geometry(kind, physical, identity))
    return result

def _displayed_vertices(ir: dict[str, Any], layer: dict[str, Any]) -> Iterator[tuple[Any, Any]]:
    """Text collision checks consume the exact line arrays used by native lowering."""
    display = ir.get("display_curves", {})
    curves = [display[mark["id"]]["curve"] for mark in layer["marks"] if mark["id"] in display]
    if curves:
        return chain.from_iterable(zip(curve["x"], curve["y"], strict=True) for curve in curves)
    data = coordinates(ir, layer)
    if "z" in data:
        return ((x, y) for x, y, z in zip(data["x"], data["y"], data["z"], strict=True) if z is not None)
    if "y" in data:
        return zip(data["x"], data["y"], strict=True)
    # Validated band-only layers have bounds, not a center curve.
    return (point for mark in layer["marks"] for geometry in mark_data_geometry(data, mark) for point in geometry.points)
