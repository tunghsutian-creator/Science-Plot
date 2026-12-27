"""Bind numeric visual channels to a single per-view scale and guide."""

from sciplot_core.plot_grammar.continuous import (
    COLOR_OPTIONS,
    SIZE_OPTIONS,
    extent,
    increasing,
    refreshed_size,
    size_key,
    values,
)
from sciplot_core.policy.visual_identity import field_palette


def extract(item, bindings):
    """Gather inline settings before the usual rule or primitive validation."""
    opts = {}
    channels = set()
    for entry in item.get("layers", []):
        if not isinstance(entry, dict) or entry.get("binding_id") not in bindings:
            continue
        raw = bindings[entry["binding_id"]]
        if not isinstance(raw, dict):
            continue
        mapping = entry.get("mappings", raw.get("columns", raw))
        if isinstance(mapping, dict):
            channels.update(mapping.keys() & {"color", "size"})
        for source in (entry, *entry.get("marks", [])):
            if isinstance(source, dict) and source.get("type") != "contour":
                for key in source.keys() & (COLOR_OPTIONS | SIZE_OPTIONS):
                    if key in opts and opts[key] != source[key]:
                        raise ValueError(f"Declare one {key} per view.")
                    opts[key] = source.pop(key)
    if not channels and not opts:
        return None
    for key in item.keys() & (COLOR_OPTIONS | SIZE_OPTIONS):
        opts.setdefault(key, item.pop(key))
    if (
        opts.keys() & SIZE_OPTIONS
        and "size" not in channels
        or opts.keys() & COLOR_OPTIONS
        and "color" not in channels
    ):
        raise ValueError("Bind each configured color or size channel.")
    return opts


def bind(view, datasets, options):
    if "contour" in view:
        raise ValueError("Use a single scalar scale in a view.")
    if any("color" in layer["mappings"] for layer in view["layers"]):
        title, lo, hi = values(view, datasets, "color")
        bounds = increasing(options.get("color_range", extent(lo, hi)), "color_range")
        if type(options.get("colorbar_visible", True)) is not bool:
            raise ValueError("Use a boolean colorbar_visible.")
        field = view["continuous"] = dict(
            title=title,
            color_range=bounds,
            automatic_color_range="color_range" not in options,
            field_palette=field_palette(options.get("field_palette", "viridis")),
        )
        if not options.get("colorbar_visible", True):
            field["colorbar_visible"] = False
        if "color_scale_id" in options:
            from .view_graph import _id

            field["color_scale_id"] = _id(options["color_scale_id"])
    if any("size" in layer["mappings"] for layer in view["layers"]):
        view["bubble"] = size_key(options, *values(view, datasets, "size"))
    for layer in view["layers"]:
        if layer["mappings"].keys() & {"color", "size"}:
            if not any(mark["type"] == "point" for mark in layer["marks"]):
                raise ValueError("Bind color and size to point marks.")


def refresh(view, datasets):
    if field := view.get("continuous"):
        _, lo, hi = values(view, datasets, "color")
        if field["automatic_color_range"]:
            field["color_range"] = extent(lo, hi)
    if key := view.get("bubble"):
        view["bubble"] = refreshed_size(key, *values(view, datasets, "size"))
