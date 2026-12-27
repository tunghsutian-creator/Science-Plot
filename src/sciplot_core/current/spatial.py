"""Lower 3D shorthand to the ordinary named-binding graph before tables are read."""

from .prepare import only_keys
from sciplot_core.rendering_contract.quantities import canonical_unit, header, unit_suffix

RULES = {"scatter_3d": "point", "trajectory_3d": "line", "line_3d": "line"}
SOURCE = {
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
    "x_quantity",
    "y_quantity",
}
CHANNELS = {"x", "y", "z", "color", "size"}


def normalize(req):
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
        if coord.get("kind") != "cartesian_3d":
            raise ValueError("3D marks require cartesian_3d coordinates.")
        for key in ("camera", "box_aspect", "wall_projections", "limits", "axes"):
            if key in view:
                if key in coord:
                    raise ValueError(f"Declare {key} once.")
                coord[key] = view.pop(key)
        for d in "xyz":
            for opt in ("scale", "direction", "label", "quantity"):
                key = d + "_" + opt
                if key in view:
                    coord.setdefault("axes", {}).setdefault(d, {})[opt] = view.pop(key)
        defaults = view.pop("marks", RULES.get(rule, "point"))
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
                    key = item.pop("binding_id", view["id"] + str(i + 1))
                    if key in bindings:
                        raise ValueError("Use unique 3D bindings.")
                    layer = dict(binding_id=key, marks=item.pop("marks", defaults))
                    if "style" in item:
                        layer["style"] = item.pop("style")
                    bindings[key] = item
                    layers.append(layer)
        for layer in view["layers"]:
            key = layer["binding_id"]
            raw = bindings[key]
            if "columns" not in raw and "mappings" not in layer:
                raw["columns"] = {k: raw.pop(k) for k in list(raw) if k in CHANNELS}
            mapping = layer.get("mappings", raw.get("columns"))
            only_keys(mapping, CHANNELS)
            if not set("xyz") <= mapping.keys():
                raise ValueError("Bind distinct x, y and z measurement columns.")
            kinds = layer.get("marks", defaults)
            style = layer.pop("style", {})
            layer["marks"] = [
                dict(type=k, style=style.copy()) if isinstance(k, str) else k
                for k in (kinds if isinstance(kinds, list) else [kinds])
            ]
            if any(
                m["type"] not in ("line", "point") or m.keys() - {"type", "style"}
                for m in layer["marks"]
            ):
                raise ValueError("Use 3D point or line marks.")
        view.setdefault("legend", False)


def spatial(view):
    return isinstance(view, dict) and (
        str(view.get("rule_id")) in RULES
        or (
            isinstance(view.get("coordinate"), dict)
            and view["coordinate"].get("kind") == "cartesian_3d"
        )
    )


def setup(coord, data):
    from sciplot_core.plot_grammar.spatial import camera, domains

    only_keys(coord, {"kind", "camera", "axes", "box_aspect", "limits", "wall_projections", *"xyz"})
    axes = coord.setdefault("axes", {})
    limits = coord.pop("limits", {})
    only_keys(axes, set("xyz"))
    only_keys(limits, set("xyz"))
    for d in "xyz":
        col = next(iter(data.values()))["columns"][d]
        axis = axes.setdefault(d, coord.pop(d, {}))
        only_keys(axis, {"quantity", "unit", "label", "scale", "direction", "limits"})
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
