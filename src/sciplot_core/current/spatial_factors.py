"""Ordered sample axes and explicit constant parameters for prepared XYZ tables."""

from math import isfinite

from .prepare import _metadata
from .tables import snapshot, index_for
from sciplot_core.plot_grammar.continuous import COLOR_OPTIONS


def normalize_solid(view, bindings):
    coord = view["coordinate"]
    curtain = coord.get("waterfall_curtain", False)
    bars = coord.get("bar_3d", False)
    if type(curtain) is not bool or type(bars) is not bool or curtain == bars:
        raise ValueError("Choose one type of solid, waterfall_curtain or bar_3d.")
    if coord.get("wall_projections"):
        raise ValueError("Use wall projections with points or trajectories.")
    expected = "line" if curtain else "point"
    for layer in view["layers"]:
        raw = bindings[layer["binding_id"]]
        fields = layer.get("mappings", raw.get("columns"))
        if set(fields) & {"color", "size"} or [m["type"] for m in layer["marks"]] != [expected]:
            raise ValueError("Use one solid per binding with color_by and three coordinates.")
    if curtain:
        coord.setdefault("camera", "spectra_oblique")
        coord.setdefault("fill_opacity", 0.30)
    else:
        coord.setdefault("z_base", 0)
        if "fill_opacity" in coord:
            raise ValueError("Bar faces require opaque fill.")
    continuous = "y" if curtain else "z"
    mode = coord.setdefault(
        "color_by", continuous if COLOR_OPTIONS & view.keys() else ("sample" if curtain else "y")
    )
    if mode not in (("sample", "y") if curtain else ("x", "y", "z")):
        raise ValueError("Use sample or y for curtains and x, y or z for bars.")
    if mode != continuous and COLOR_OPTIONS & view.keys():
        raise ValueError("Use a continuous physical channel for a field palette.")


def factor(raw):
    if type(raw) not in (float, int, str) or not str(raw).strip():
        raise ValueError("Missing X or Y factor.")
    try:
        value = float(raw)
    except ValueError:
        return str(raw).strip()
    if not isfinite(value):
        raise ValueError("Use finite factors.")
    return value


def prepare(options, bindings, cache):
    """Resolve a shared ordered dictionary once. Reuse it on every frozen rebind."""
    coord = options["coordinate"]
    for d in "xy" if coord.get("bar_3d") else "y":
        values = []
        for layer in options["layers"]:
            raw = bindings[layer["binding_id"]]
            if d == "y" and "y_value" in raw:
                values.append(raw["y_value"])
                continue
            table = snapshot(raw["source"], raw.get("sheet"), cache)
            mapping = layer.get("mappings", raw.get("columns"))
            indices = {role: index_for(table.headers, col) for role, col in mapping.items()}
            start, *_ = _metadata(table, indices, raw)
            values.extend(row[indices[d]] for row in table.rows[start:])
        axis = coord.setdefault("axes", {}).setdefault(d, coord.pop(d, {}))
        cats = axis.get("categories")
        text = {isinstance(factor(value), str) for value in values}
        if cats is None and True not in text:
            continue
        if cats is None and len(text) > 1:
            raise ValueError("Declare ordered categories for mixed numeric and text factors.")
        names = list(dict.fromkeys(str(v).strip() for v in values))
        if cats is None:
            cats = axis["categories"] = names
        if not isinstance(cats, list) or sorted(cats) != sorted(names):
            raise ValueError("Declare each observed category exactly once.")
        if coord.get("waterfall_curtain") and coord["color_by"] == "y":
            raise ValueError("Continuous Y color requires a numeric parameter.")
        for layer in options["layers"]:
            raw = bindings[layer["binding_id"]]
            if raw.setdefault("factor_labels", {}).setdefault(d, cats) != cats:
                raise ValueError("Use one category order per binding.")


def encode(items, role, raw, labels, unit):
    if role not in raw.get("factor_labels", {}):
        return [float(factor(v)) for v in items]
    if unit:
        raise ValueError("Categorical factors cannot carry physical units.")
    names = labels[role] = raw["factor_labels"][role]
    lookup = {name: i for i, name in enumerate(names)}
    try:
        return [lookup[str(v).strip()] for v in items]
    except KeyError as exc:
        raise ValueError(f"Unknown {role} factor on rebind.") from exc
