"""Lower 3D shorthand to the ordinary named-binding graph before tables are read."""

from .prepare import only_keys
from sciplot_core.rendering_contract.quantities import canonical_unit, header, unit_suffix

RULES = {
    "scatter_3d": "point",
    "trajectory_3d": "line",
    "line_3d": "line",
    "waterfall_3d": "line",
    "bar_3d": "point",
    "surface_3d": "surface_3d",
}
SOLID_OPTIONS = {"waterfall_curtain", "fill_opacity", "color_by", "z_base", "bar_3d"}
SURFACE_OPTIONS = {"mesh_width_pt", "floor_contour", "drop_lines"}
SOURCE = {
    "matrix",
    "source",
    "sheet",
    "table",
    "unit_row",
    "sample_row",
    "sha256",
    "sample_id",
    "specimen_id",
    "label",
    "derived",
    "x_unit",
    "y_unit",
    "z_unit",
    "y_value",
    "x_quantity",
    "y_quantity",
}
CHANNELS = {"x", "y", "z", "color", "size"}


def normalize(req, contract=None):
    if "views" not in req:
        panel = {"name", "script", "panel_size", "min_width_mm", "bindings", "samples"}
        req["views"] = [dict(id="main", **{k: req.pop(k) for k in list(req) if k not in panel})]
    if "min_width_mm" not in req:
        req.setdefault("panel_size", "90x55")
    bindings = req.setdefault("bindings", {})
    for view in req["views"]:
        if not spatial(view):
            continue
        rule = view.pop("rule_id", "geometry")
        if rule not in (*RULES, "geometry"):
            raise ValueError("Choose a cartesian_3d rule.")
        view["rule_id"] = "geometry"
        coord = view.setdefault("coordinate", {"kind": "cartesian_3d"})
        if not isinstance(coord, dict) or coord.get("kind") != "cartesian_3d":
            raise ValueError("3D marks require cartesian_3d coordinates.")
        for key in (
            "camera",
            "box_aspect",
            "wall_projections",
            "limits",
            "axes",
            *SOLID_OPTIONS,
            *SURFACE_OPTIONS,
        ):
            if key in view:
                if key in coord:
                    raise ValueError(f"Declare {key} once.")
                coord[key] = view.pop(key)
        for d in "xyz":
            for opt in ("scale", "direction", "label", "quantity"):
                key = d + "_" + opt
                if key in view:
                    coord.setdefault("axes", {}).setdefault(d, {})[opt] = view.pop(key)
        defaults = view.pop("marks", RULES.get(rule))
        if rule == "waterfall_3d":
            coord.setdefault("waterfall_curtain", True)
        if rule == "bar_3d" or defaults == "bar_3d":
            coord["bar_3d"] = True
        defaults = defaults or ("line" if coord.get("waterfall_curtain") else "point")
        if "layers" not in view:
            if "bindings" in view:
                view["layers"] = [dict(binding_id=k) for k in view.pop("bindings")]
            else:
                raw = {
                    k: view.pop(k)
                    for k in list(view)
                    if k in SOURCE | CHANNELS | {"style", "binding_id"}
                }
                layers = view["layers"] = []
                for i, series in enumerate(view.pop("series", [{}])):
                    item = {**raw, **series}
                    if coord.get("waterfall_curtain") and "y" not in item and "y_value" not in item:
                        sample = item.pop("sample", item.get("sample_id", item.get("label")))
                        if sample is not None:
                            item["y_value"] = sample
                    if "y_value" in item and "z" not in item and "y" in item:
                        item["z"] = item.pop("y")
                    key = item.pop("binding_id", view["id"] + str(i + 1))
                    if key in bindings:
                        raise ValueError("Use unique 3D bindings.")
                    layer = dict(binding_id=key, marks=item.pop("marks", defaults))
                    if "style" in item:
                        layer["style"] = item.pop("style")
                    bindings[key] = item
                    layers.append(layer)
        if "points" in view:
            points = dict(view.pop("points"))
            key = points.pop("binding_id", view["id"] + "_samples")
            if key in bindings:
                raise ValueError("Use a distinct sample binding.")
            overlay = dict(binding_id=key, marks="point")
            for opt in ("drop_lines", "style"):
                if opt in points:
                    overlay[opt] = points.pop(opt)
            view["layers"].append(overlay)
            bindings[key] = points
        for layer in view["layers"]:
            key = layer["binding_id"]
            raw = bindings[key]
            if "y_value" in layer:
                raw["y_value"] = layer.pop("y_value")
            if "columns" not in raw and "mappings" not in layer:
                raw["columns"] = {k: raw.pop(k) for k in list(raw) if k in CHANNELS}
            mapping = layer.get("mappings", raw.get("columns"))
            only_keys(mapping, CHANNELS)
            if "matrix" in raw:
                from .surface import matrix_labels

                matrix_labels(raw, coord, mapping)
            elif "y_value" in raw:
                if not coord.get("waterfall_curtain") or set(mapping) != {"x", "z"}:
                    raise ValueError("For a wide spectrum bind x, z and one y_value.")
                axis = coord.get("axes", {}).get("y", coord.get("y", {}))
                if "unit" in axis:
                    raw.setdefault("y_unit", axis["unit"])
                raw.setdefault(
                    "y_quantity",
                    axis.get(
                        "quantity", "Sample" if isinstance(raw["y_value"], str) else "Parameter"
                    ),
                )
            elif not set("xyz") <= mapping.keys():
                raise ValueError("Bind distinct x, y and z measurement columns.")
            kinds = layer.get("marks", defaults)
            style = layer.pop("style", {})
            layer["marks"] = [
                dict(type=k, style=style.copy()) if isinstance(k, str) else k
                for k in (kinds if isinstance(kinds, list) else [kinds])
            ]
            if "drop_lines" in layer:
                layer["marks"][0]["drop_lines"] = layer.pop("drop_lines")
            for mark in layer["marks"]:
                if mark["type"] == "surface_3d":
                    if "surface_binding" in coord:
                        raise ValueError("Use one rectangular surface per view.")
                    coord["surface_binding"] = key
                    mark["type"] = "point"
                elif "matrix" in raw:
                    raise ValueError("Matrix coordinates require surface_3d.")
                if mark["type"] == "bar_3d":
                    coord["bar_3d"] = True
                    mark["type"] = "point"
                for option in (SOLID_OPTIONS | SURFACE_OPTIONS) & mark.keys():
                    val = mark.pop(option)
                    if coord.setdefault(option, val) != val:
                        raise ValueError(f"Use one {option} per 3D view.")
            if any(
                m["type"] not in ("line", "point") or m.keys() - {"type", "style"}
                for m in layer["marks"]
            ):
                raise ValueError("Use 3D point or line marks.")
        if "surface_binding" in coord or SURFACE_OPTIONS & coord.keys() or rule == "surface_3d":
            from .surface import normalize_surface

            normalize_surface(view, bindings, contract)
        if SOLID_OPTIONS & coord.keys():
            from .spatial_factors import normalize_solid

            normalize_solid(view, bindings)
        view.setdefault("legend", False)


def spatial(view):
    return isinstance(view, dict) and (
        str(view.get("rule_id")) in RULES
        or view.get("marks") in ("bar_3d", ["bar_3d"], "surface_3d", ["surface_3d"])
        or (
            isinstance(view.get("coordinate"), dict)
            and view["coordinate"].get("kind") == "cartesian_3d"
        )
    )


def setup(coord, data):
    from sciplot_core.plot_grammar.spatial import camera, domains

    only_keys(
        coord,
        {
            "kind",
            "camera",
            "axes",
            "box_aspect",
            "limits",
            "wall_projections",
            *SOLID_OPTIONS,
            *SURFACE_OPTIONS,
            "surface_binding",
            *"xyz",
        },
    )
    axes = coord.setdefault("axes", {})
    limits = coord.pop("limits", {})
    only_keys(axes, set("xyz"))
    only_keys(limits, set("xyz"))
    for d in "xyz":
        col = data[coord.get("surface_binding", next(iter(data)))]["columns"][d]
        axis = axes.setdefault(d, coord.pop(d, {}))
        only_keys(axis, {"quantity", "unit", "label", "scale", "direction", "limits", "categories"})
        name = axis.setdefault("quantity", header(col["label"])[0])
        axis.setdefault("unit", col["unit"])
        axis.setdefault("label", name + unit_suffix(axis["unit"]))
        label_unit = header(axis["label"])[1]
        if label_unit and canonical_unit(label_unit) != canonical_unit(axis["unit"]):
            raise ValueError(f"3D {d} axis label unit disagrees with the measurement.")
        axis.setdefault("scale", "linear")
        axis.setdefault("direction", "ascending")
        if d in limits:
            axis["limits"] = limits[d]
    coord.setdefault("box_aspect", [1.0, 1.0, 0.78])
    coord.setdefault("camera", "isometric")
    walls = coord.setdefault("wall_projections", {})
    only_keys(walls, {"xy", "xz", "yz", "drop_lines"})
    if not all(isinstance(flag, bool) for flag in walls.values()):
        raise ValueError("Use boolean wall_projections.")
    camera(coord)
    domains(coord, list(data.values()))
