"""Project pinned house values into backend-neutral grammar style names."""

from copy import deepcopy
from typing import Any

from .registry import _style_source, contract_value, unified

STYLE_PROPERTIES: dict[str, dict[str, str]] = {
    "line": {
        "line_width_pt": "line.width_pt",
        "line_opacity": "line.opacity",
        "line_join": "line.join",
    },
    "point": {
        "marker_size_pt": "marker.size_pt",
        "marker_opacity": "marker.opacity",
        "marker_line_width_pt": "marker.line_width_pt",
        "marker_thin_factor": "marker.thin_factor",
    },
    "axis": {
        "line_width_pt": "axis.line_width_pt",
        "tick_length_pt": "axis.major_tick_length_pt",
        "major_tick_width_pt": "axis.major_tick_width_pt",
        "minor_tick_width_pt": "axis.minor_tick_width_pt",
        "minor_tick_length_pt": "axis.minor_tick_length_pt",
        "label_padding_pt": "axis.label_padding_pt",
        "tick_label_padding_pt": "axis.x_tick_label_padding_pt",
        "minor_tick_count": "axis.linear_minor_tick_count",
        "tick_color": "axis.tick_color",
        "grid_visible": "axis.grid_visible",
        "minor_grid_visible": "axis.minor_grid_visible",
        "minor_ticks_visible": "axis.minor_ticks_visible",
    },
    "legend": {
        "font_size_pt": "legend.font_size_pt",
        "color": "legend.color",
        "key_length_mm": "legend.key_length_mm",
        "margin_size": "legend.margin_font_fraction",
        "frame_visible": "legend.frame_visible",
    },
    "text": {"align_h": "text.align_h", "align_v": "text.align_v"},
    "annotation": {"align_h": "text.align_h", "align_v": "text.align_v"},
    "rule": {"line_width_pt": "line.width_pt"},
    "errorbar": {
        "line_width_pt": "errorbar.line_width_pt",
        "cap_width_pt": "errorbar.adapter_cap_width_pt",
    },
    "polygon": {"fill_opacity": "fill.opacity", "border_width_pt": "line.width_pt"},
    "bar": {"border_width_pt": "bar.border_width_pt"},
    "boxplot": {"line_width_pt": "line.width_pt", "line_color": "foreground.color"},
    "scalar_grid": {},
    "band": {
        key: "band." + key
        for key in ("fill_color", "fill_opacity", "border_color", "border_width_pt")
    },
}
_FONT = {
    "font_family": "font.family",
    "font_size_pt": "font.size_pt",
    "font_weight": "font.weight",
    "color": "foreground.color",
}


def validate_polygon_opacity(value, binding):
    maximum = contract_value("fill.maximum_opacity", binding)
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ValueError(
            f"Polygon fill_opacity must be between 0 and fill.maximum_opacity ({maximum:g})."
        )


def resolved_style_defaults(
    kind: str, series_index: int = 0, *, binding: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Only extracted values; unspecified channels are never invented here."""
    return {
        key: item["value"]
        for key, item in style_provenance(kind, series_index, binding=binding).items()
    }


def style_provenance(
    kind: str,
    series_index: int = 0,
    *,
    binding: dict[str, Any] | None = None,
    statistical: bool = False,
) -> dict[str, dict[str, Any]]:
    kind = {"segment": "rule", "stick": "rule"}.get(kind, kind)
    if series_index < 0:
        raise ValueError("Series style ordinal cannot be negative.")
    # Read the immutable contract once and copy only the properties in this style.
    contract = _style_source(binding)
    properties = contract["properties"]
    keys = {
        **(_FONT if kind in {"axis", "legend", "text", "annotation"} else {}),
        **STYLE_PROPERTIES[kind],
    }
    if unified(contract):
        if kind == "rule":
            keys["line_width_pt"] = "guide.line_width_pt"
        elif kind == "polygon":
            keys["border_width_pt"] = "guide.line_width_pt"
        elif kind == "boxplot":
            keys["border_width_pt"] = "box.border_width_pt"
    if kind == "point":
        keys["marker_size_pt"] = "marker.diameter_pt"
    if kind == "boxplot":
        keys.update(
            line_width_pt="box.median_width_pt" if unified(contract) else "errorbar.line_width_pt",
            cap_fraction="box.cap_fraction",
        )
    result = {
        key: {
            "value": deepcopy(properties[path]),
            "contract_property": path,
            "contract_id": contract["contract_id"],
            "content_hash": contract["content_hash"],
        }
        for key, path in keys.items()
    }

    def select(
        field: str, path: str, *, index: int | None = None, translate: dict[Any, Any] | None = None
    ) -> None:
        value = properties[path]
        if index is not None:
            value = value[index % len(value)]
        if translate:
            value = translate[value]
        result[field] = {
            "value": deepcopy(value),
            "contract_property": path,
            "contract_id": contract["contract_id"],
            "content_hash": contract["content_hash"],
        }

    if kind in {"line", "rule", "errorbar"}:
        select("line_color", "palette.colors", index=series_index)
    if kind in {"line", "rule"}:
        select("line_style", "line.style_sequence", index=series_index)
    if kind == "point":
        radius = result["marker_size_pt"]
        radius["value"] = (radius["value"] - result["marker_line_width_pt"]["value"]) / 2
        select("marker_color", "palette.colors", index=series_index)
        select("marker", "marker.sequence", index=series_index)
    if kind == "polygon":
        for channel in ("fill_color", "border_color"):
            select(channel, "palette.colors", index=series_index)
    if kind == "bar":
        color = properties["palette.colors"][series_index % len(properties["palette.colors"])]
        select("fill_color", "bar.fill_colors")
        result["fill_color"]["value"] = result["fill_color"]["value"][color]
        select("border_color", "bar.border_colors")
        result["border_color"]["value"] = result["border_color"]["value"][color]
        select("fill_opacity", "bar.fill_transparency")
        result["fill_opacity"]["value"] = (100 - result["fill_opacity"]["value"]) / 100
    if unified(contract) and (kind == "boxplot" or (kind == "bar" and statistical)):
        select("border_color", "palette.colors", index=series_index)
        if kind == "boxplot":
            select("line_color", "palette.colors", index=series_index)
            select("fill_color", "box.fill_tint")
            fill = result["fill_color"]
            fill["value"] = tint(result["border_color"]["value"], fill["value"])
    if kind == "axis":
        select("tick_direction", "axis.outer_ticks", translate={True: "out", False: "in"})
        if properties["axis.x_tick_label_padding_pt"] != properties["axis.y_tick_label_padding_pt"]:
            raise ValueError(
                "Axis-specific padding must be represented explicitly before this contract can compile."
            )
    return result


resolved_style_provenance = style_provenance


def marker_radius(diameter, style, binding):
    """Measure the native radius to the center of the pen."""
    from math import isfinite

    stroke = style.get("marker_line_width_pt", contract_value("marker.line_width_pt", binding))
    if type(diameter) not in (int, float) or not isfinite(diameter) or diameter <= stroke:
        raise ValueError("marker_diameter_pt must be finite and exceed the marker stroke.")
    return (diameter - stroke) / 2


def specimen_style(binding):
    """MarkerSize is the radius inside the centered edge."""
    from .registry import render_value

    stroke = render_value("specimen.stroke_pt", binding)
    key = "specimen.diameter_pt" if unified(binding) else "marker.diameter_pt"
    return dict(
        marker="circle",
        marker_line_width_pt=stroke,
        marker_size_pt=(render_value(key, binding) - stroke) / 2,
    )


def tint(color, amount):
    return "#" + "".join(f"{round(v + (255 - v) * amount):02x}" for v in bytes.fromhex(color[1:]))
