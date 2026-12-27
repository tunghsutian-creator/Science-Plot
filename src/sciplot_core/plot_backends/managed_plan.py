"""Bind the supplied FigureSpec datasets and drawing plan exactly once."""

from typing import Any

from .native_primitives import native_datasets
from .figure_plan import drawing_plan, validate_figure_capabilities as validate_capabilities

__all__ = ["validate_capabilities", "apply_plan", "native_datasets"]


def apply_plan(interface: Any, ir: dict[str, Any]) -> None:
    for name, values in native_datasets(ir).items():
        interface.SetData(name, values)
    if ir.get("scalar_grids"):
        from sciplot_core.plot_backends.scalar_grid import bind_scalar_grids

        bind_scalar_grids(interface, ir)
    if any("surface_binding" in v.get("coordinate", {}) for v in ir["views"]):
        from .surface import tables

        for name, data, coords, _ in tables(ir):
            interface.SetData2D(name, data, **coords)
    palettes = {}
    for view in ir["views"]:
        if "continuous" in view:
            palette = view["continuous"]["field_palette"]
            palettes[palette["sha256"]] = palette["colors"]
    if palettes:
        from sciplot_core.scalar_visual import opaque_color_to_veusz_rgba

        for digest, colors in palettes.items():
            interface.AddCustom(
                "colormap",
                "field_" + digest,
                [opaque_color_to_veusz_rgba(c) for c in colors],
                mode="replace",
            )
    nodes = drawing_plan(ir)
    for node in nodes:
        path = node["path"]
        if path != "/":
            parent, name = path.rsplit("/", 1)
            interface.To(parent or "/")
            interface.Add(node["type"], name=name, autoadd=False)
        interface.To(path)
        for setting, value in node["settings"].items():
            try:
                interface.Set(setting, value)
            except Exception as exc:
                raise ValueError(
                    f"Unsupported managed native setting {path}/{setting}: {value!r}"
                ) from exc

    if any(n["type"] == "key" for n in nodes):
        from .house_guides import fit_scored_keys

        fit_scored_keys(interface, ir, nodes)
