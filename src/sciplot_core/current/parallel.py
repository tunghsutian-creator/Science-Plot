"""Resolve physical axis selectors once, preserving units and original headings."""

from sciplot_core.rendering_contract.quantities import canonical_unit, header
from .prepare import only_keys
from .tables import index_for


def settings(view):
    axes = view.pop("axes", None)
    if not isinstance(axes, list) or not 4 <= len(axes) <= 12:
        raise ValueError("Declare 4 to 12 ordered physical axes.")
    selected = view.pop("highlight_samples", [])
    if (
        not isinstance(selected, list)
        or not all(isinstance(s, str) and s.strip() for s in selected)
        or len(set(selected)) != len(selected)
    ):
        raise ValueError("List distinct highlight_samples.")
    mapping = {"x": view.pop("sample_id", 0)}
    series = []
    for i, axis in enumerate(axes):
        only_keys(axis, {"name", "column", "unit", "scale", "limits", "direction"})
        if "column" not in axis:
            raise ValueError("Supply a column per physical axis.")
        key = "y" if i == 0 else f"metric{i + 1}"
        mapping[key] = axis["column"]
        series.append(
            {"limits": "auto", "direction": "ascending", "scale": "linear", **axis, "column": key}
        )
    if "color" in view and "color_by" in view:
        raise ValueError("Choose one target column.")
    for key in ("color_by", "color"):
        if key in view:
            mapping["color"] = view.pop(key)
    if "color" not in mapping and "field_palette" in view:
        raise ValueError("Choose the measured color_by column for field_palette.")
    return mapping, dict(kind="parallel_coordinates", axes=series, highlight_samples=selected)


def columns(headers, mapping, options):
    ids = {k: index_for(headers, v) for k, v in mapping.items()}
    axes = []
    for axis in options["axes"]:
        name, unit = header(headers[ids[axis["column"]]])
        spec = {"name": name, "unit": unit or "", **axis}
        if (
            not isinstance(spec["name"], str)
            or not spec["name"].strip()
            or not isinstance(spec["unit"], str)
        ):
            raise ValueError("Supply an axis name and unit string.")
        spec["unit"] = canonical_unit(spec["unit"])
        if unit and canonical_unit(unit) != spec["unit"]:
            raise ValueError(f"Conflicting unit for {name}.")
        axes.append(spec)
    return ids, {"x"}, dict(options, axes=axes)
