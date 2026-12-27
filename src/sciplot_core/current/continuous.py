"""Bind numeric visual channels to a single per-view scale and guide."""

from sciplot_core.plot_grammar.continuous import (
    COLOR_OPTIONS,
    SIZE_OPTIONS,
    extent,
    increasing,
    numeric,
    refreshed_size,
    size_key,
    values,
)
from sciplot_core.policy.visual_identity import field_palette


def extract(item, bindings):
    """Gather inline settings before the usual rule or primitive validation."""
    opts = {}
    channels = {"color"} if "matrix_plot" in item else set()
    coord = item.get("coordinate")
    if isinstance(coord, dict) and "surface_binding" in coord:
        channels.add("color")
    if isinstance(coord, dict) and coord.get("color_by") == (
        "y" if coord.get("waterfall_curtain") else "z"
    ):
        channels.add("color")
    assigned = {}
    for entry in item.get("layers", []):
        if not isinstance(entry, dict) or entry.get("binding_id") not in bindings:
            continue
        raw = bindings[entry["binding_id"]]
        if not isinstance(raw, dict):
            continue
        mapping = entry.get("mappings", raw.get("columns", raw))
        if isinstance(mapping, dict):
            channels.update(mapping.keys() & {"color", "size"})
            if "parameter" in mapping or "color_value" in raw:
                if "color" in mapping or "parameter" in mapping and "color_value" in raw:
                    raise ValueError("Choose one parameter or path color.")
                channels.add("color")
                if "color_value" in raw:
                    assigned[entry["binding_id"]] = raw["color_value"]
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
    if assigned:
        opts["assigned"] = assigned
    if "color" in channels and (
        "layers" not in item
        or all(
            isinstance(m, str) and m == "line" or isinstance(m, dict) and m.get("type") == "line"
            for layer in item["layers"]
            for m in layer.get("marks", [])
        )
    ):
        item["legend"] = False
        if item.get("marks") is None and item.get("rule_id") not in (None, "geometry"):
            item["marks"] = "line"
    return opts


def bind(view, datasets, options):
    if "contour" in view:
        raise ValueError("Use a single scalar scale in a view.")
    assigned = options.get("assigned", {})
    metadata = {}
    if assigned:
        from sciplot_core.rendering_contract.quantities import canonical_unit

        q = options.get("color_quantity")
        if (
            not isinstance(q, str)
            or not q.strip()
            or not isinstance(options.get("color_unit", ""), str)
        ):
            raise ValueError("Declare color_quantity and the unit of the curve parameter.")
        metadata = dict(color_quantity=q, color_unit=canonical_unit(options.get("color_unit", "")))
        view["continuous"] = metadata
        for layer in view["layers"]:
            value = assigned.get(layer["binding_id"])
            if value == "header":
                value = from_header(
                    datasets[layer["dataset_id"]]["columns"]["y"]["label"], metadata["color_unit"]
                )
            if not numeric(value):
                raise ValueError("Supply a numeric color_value per curve.")
            layer["color_value"] = value
    if assigned or any(
        {"parameter", "color"} & layer["mappings"].keys() for layer in view["layers"]
    ):
        title, lo, hi = values(view, datasets, "color")
        scale = options.get("color_scale", "linear")
        if scale not in ("linear", "log"):
            raise ValueError("Choose linear or log color_scale.")
        if scale == "log":
            metadata["color_scale"] = scale
        bounds = increasing(options.get("color_range", extent(lo, hi, scale)), "color_range")
        if type(options.get("colorbar_visible", True)) is not bool:
            raise ValueError("Use a boolean colorbar_visible.")
        field = view["continuous"] = dict(
            **metadata,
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
        kinds = {m["type"] for m in layer["marks"]}
        mappings = layer["mappings"]
        if (
            "size" in mappings
            and "point" not in kinds
            and view.get("coordinate", {}).get("kind") != "cartesian_3d"
        ):
            raise ValueError("Size requires a point mark.")
        if "color" in mappings and not kinds & {"point", "line", "segment"}:
            raise ValueError("Map color to a point, line, or segment.")
        if "parameter" in mappings or "color_value" in layer:
            if kinds != {"line"}:
                raise ValueError("A parameter family requires line marks.")
            layer["legend"]["visible"] = False
        if "line" in kinds and (
            "parameter" in mappings or "color" in mappings or "color_value" in layer
        ):
            layer["legend"]["visible"] = False
            if any(m.keys() & {"interpolation", "area_fill"} for m in layer["marks"]):
                raise ValueError("Use linear paths for continuous line color.")


def refresh(view, datasets):
    if field := view.get("continuous"):
        _, lo, hi = values(view, datasets, "color")
        if field["automatic_color_range"]:
            field["color_range"] = extent(lo, hi, field.get("color_scale", "linear"))
    if key := view.get("bubble"):
        view["bubble"] = refreshed_size(key, *values(view, datasets, "size"))


def normalize_fields(req):
    """Expand compact numeric family and quiver requests before general binding."""
    if req.get("rule_id") == "quiver" or req.get("marks") == "quiver":
        from .prepare import COLUMNS

        fields = COLUMNS | {"x1", "y1", "dx", "dy"}
        mapping = {k: req.pop(k) for k in req.keys() & {"x", "y", "color", "x1", "y1", "dx", "dy"}}
        raw = {k: req.pop(k) for k in req.keys() & fields}
        raw["columns"] = mapping
        mark = dict(type="segment", arrow="end")
        for k in ("head_length_mm", "head_width_mm", "style", "arrow"):
            if k in req:
                mark[k] = req.pop(k)
        req.pop("rule_id", None)
        req.pop("marks", None)
        panel = {"name", "min_width_mm", "panel_size", "script"}
        view = {k: req.pop(k) for k in req.keys() - panel}
        req.update(
            bindings=dict(vectors=raw),
            views=[dict(view, id="main", layers=[dict(binding_id="vectors", marks=[mark])])],
        )
    if req.get("rule_id") == "ordinary_xy" and isinstance(req.get("y"), list):
        if "series" in req or "color_quantity" not in req or len(req["y"]) < 2:
            raise ValueError(
                "Use series or a y list with numeric parameter headers and color_quantity."
            )
        req["series"] = [dict(y=v, color_value="header") for v in req.pop("y")]
    for owner in [req, *req.get("views", [])] if isinstance(req.get("views", []), list) else [req]:
        if not isinstance(owner, dict):
            continue
        if owner.get("color_by") == "cycle":
            owner.pop("color_by")
            for mapping in [
                owner,
                *(
                    entry.get("mappings", {})
                    for entry in owner.get("layers", [])
                    if isinstance(entry, dict)
                ),
                *[
                    req["bindings"][k]
                    for k in owner.get("bindings", [])
                    if isinstance(k, str) and k in req.get("bindings", {})
                ],
            ]:
                if "cycle" in mapping or "cycle_id" in mapping:
                    if "parameter" in mapping:
                        raise ValueError("Choose a single numeric parameter.")
                    mapping["parameter"] = mapping.pop(
                        "cycle" if "cycle" in mapping else "cycle_id"
                    )
            if "parameter" not in owner and "views" not in req and not owner.get("layers"):
                raise ValueError("Bind a numeric cycle column.")
        if (
            "parameter" in owner
            or isinstance(owner.get("series"), list)
            and any(isinstance(s, dict) and "color_value" in s for s in owner["series"])
        ):
            owner.setdefault("marks", "line")


def from_header(name, unit):
    import re
    from sciplot_core.rendering_contract.quantities import canonical_unit

    numbers = re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?", name)
    if len(numbers) != 1:
        raise ValueError("Use one numeric parameter per y header or declare explicit color_value.")
    after = name.partition(numbers[0])[2].strip(" ()[]")
    if after and canonical_unit(after) != unit:
        raise ValueError("The numeric header must match color_unit.")
    return float(numbers[0])


def vectors(view, datasets, scale, key):
    """One component unit displaces scale coordinate units on two equal physical axes."""
    layers = [
        layer for layer in view["layers"] if any(m["type"] == "segment" for m in layer["marks"])
    ]
    if not layers or not numeric(scale) or scale <= 0 or view.get("aspect", "equal") != "equal":
        raise ValueError("A vector_scale must be positive on an equal-aspect vector field.")
    view["aspect"] = "equal"
    for layer in layers:
        m = layer["mappings"]
        cols = datasets[layer["dataset_id"]]["columns"]
        if cols["x"]["unit"] != cols["y"]["unit"]:
            raise ValueError("A calibrated vector key needs matching coordinate units.")
        if "dx" in m or "dy" in m:
            if (
                not {"dx", "dy"} <= m.keys()
                or {"x_end", "y_end"} & m.keys()
                or cols["dx"]["unit"] != cols["dy"]["unit"]
            ):
                raise ValueError("Choose paired dx/dy in common units or x1/y1 endpoints.")
            if any(v is None for role in ("x", "y", "dx", "dy") for v in cols[role]["values"]):
                raise ValueError("Supply finite vector coordinates and components.")
            layer["vector_scale"] = scale
        elif not {"x_end", "y_end"} <= m.keys() or scale != 1:
            raise ValueError("Use vector_scale only with measured dx and dy.")
        for mark in layer["marks"]:
            if mark["type"] == "segment":
                mark.setdefault("arrow", "end")
    if key is not None:
        from .prepare import only_keys

        only_keys(key, {"length", "label", "location"})
        if (
            not numeric(key.get("length"))
            or key["length"] <= 0
            or not isinstance(key.get("label"), str)
            or not key["label"].strip()
            or key.get("location", "top-right")
            not in ("top-right", "top-left", "top-center", "bottom-left", "bottom-right")
        ):
            raise ValueError(
                "Specify vector_key with positive length, label and a corner location."
            )
        view["vector_key"] = {"location": "top-right", **key}
