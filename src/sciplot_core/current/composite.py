"""Translate layer shorthand once. Only bindings, views and grid declarations leave this module."""

from copy import deepcopy
from . import intervals
from .prepare import only_keys
from sciplot_core.plot_grammar.continuous import COLOR_OPTIONS, SIZE_OPTIONS


def desugar_composite(req):
    dims = {"cartesian": ("x", "y"), "ternary": ("a", "b", "c"), "polar": ("theta", "r")}
    mode = req.get("coordinate", "cartesian")
    if mode not in dims:
        raise ValueError("Unknown coordinate system.")
    channels = dims[mode]
    common = {
        "source",
        "sheet",
        "label",
        "sample_id",
        "specimen_id",
        "sample_row",
        "unit_row",
        "sha256",
        "x_unit",
        "y_unit",
        "z_unit",
        "series_role",
        "raw_y",
        "y_quantity",
    }
    view_fields = (
        COLOR_OPTIONS
        | SIZE_OPTIONS
        | {
            "legend",
            "legend_columns",
            "container",
            "axis_layout",
            "axes",
            "field_palette",
            "x_scale",
            "y_scale",
            "x_label",
            "y_label",
            "waterfall",
            "axis_break",
        }
    )
    only_keys(
        req,
        common
        | view_fields
        | set(channels)
        | {
            "rule_id",
            "layers",
            "name",
            "panel_size",
            "script",
            "inset",
            "stack",
            "coordinate",
            "labels",
            "label_orientation",
            "polar",
        },
    )
    stack = req.get("stack")
    if stack and ("axis_break" in req or "inset" in req):
        raise ValueError("Declare simultaneous splits explicitly in views.")
    layers = []
    bindings = {}
    closed = []
    decorations = []
    # A box and its density or point overlays share category positions.
    for item in req["layers"]:
        if item["type"] == "bar" and {"low", "high"} <= item.keys() and "y" not in item:
            item["type"] = "span_bar"
    categorical = any(item["type"] in ("box", "span_bar") for item in req["layers"])
    for item in req["layers"]:
        kind = item["type"]
        if kind in ("rule", "region", "annotation", "bracket", "iso_line"):
            decorations.append(deepcopy(item))
            continue
        extra = {
            "polygon": {"group", "opacity", "low", "high"},
            "contour": {"z", "levels", "color_range", "triangles", "z_label"},
            "box": {"boxes"},
            "span_bar": {"low", "high", "endpoint_labels"},
            "line": COLOR_OPTIONS
            | {"parameter", "color", "closed", "area_fill", "interpolation", "style"},
            "scatter": COLOR_OPTIONS
            | SIZE_OPTIONS
            | {
                "color",
                "size",
                "text",
                "reference",
                "marker",
                "point_labels",
                "label_offsets",
                "style",
            },
            "band": {"low", "high"},
            "errorbar": {"low", "high", *intervals.CHANNELS, *intervals.DEFINITIONS},
        }
        if kind not in {*extra, "scatter", "fit", "bar"}:
            raise ValueError(f"Unknown layer type: {kind}")
        only_keys(
            item,
            common
            | set(channels)
            | {"type", "id", "binding_id", "derived"}
            | extra.get(kind, set()),
        )
        key = item.get("binding_id", f"source:{len(layers)}")
        if key in bindings:
            raise ValueError("Use distinct binding IDs.")
        values = {**req, **item}
        raw = {k: values[k] for k in common | {"derived"} if k in values}
        if mode == "cartesian":
            raw.update(
                x_quantity="category" if categorical else "abscissa",
                y_quantity=raw.get("y_quantity", "ordinate"),
            )
        mapping = {k: values[k] for k in channels if k in values}
        if kind == "span_bar":
            if mode != "cartesian" or "y" in item or not {"low", "high"} <= item.keys():
                raise ValueError("Bind low and high on span_bar.")
            mapping.update(y=item["low"], y_end=item["high"])
        if kind == "polygon" and ("low" in item or "high" in item):
            if not {"low", "high"} <= item.keys():
                raise ValueError("Specify both envelope limits.")
            mapping.update(y=item["low"], upper=item["high"])
        if not set(channels) <= mapping.keys():
            raise ValueError(f"Bind {channels} directly.")
        if kind == "errorbar":
            raw.update({k: item[k] for k in intervals.DEFINITIONS & item.keys()})
            mapping.update({k: item[k] for k in intervals.CHANNELS & item.keys()})
        if kind == "band" or kind == "errorbar" and item.keys() & {"low", "high"}:
            if mapping.keys() & {"y_low", "y_high", "y_err"}:
                raise ValueError("Declare the Y interval once.")
            if not {"low", "high"} <= item.keys():
                raise ValueError("Specify low and high columns.")
            mapping.update(y_low=item["low"], y_high=item["high"])
        mark = dict(type={"scatter": "point", "fit": "line"}.get(kind, kind))
        if kind == "span_bar":
            mark.update(endpoint_labels=item.get("endpoint_labels", "none"))
        if kind == "line":
            mark.update(
                {k: item[k] for k in extra[kind] - {"closed", "color", "parameter"} if k in item}
            )
            mapping.update({k: item[k] for k in ("color", "parameter") if k in item})
        if kind == "scatter":
            mapping.update(
                {k: item[k] for k in ("text", "reference", "color", "size") if k in item}
            )
            mark.update({k: item[k] for k in COLOR_OPTIONS | SIZE_OPTIONS if k in item})
            raw.update(
                {k: item[k] for k in ("marker", "point_labels", "label_offsets") if k in item}
            )
            if "style" in item:
                mark["style"] = item["style"]
        if kind == "fit":
            raw["series_role"] = "fit"
        if raw.get("series_role") in ("fit", "fit_component"):
            mark.update(style=dict(line_style="dashed"))
        if kind == "contour":
            if "z" not in item:
                raise ValueError("Bind z on contour.")
            mapping["z"] = item["z"]
            mark.update({k: item[k] for k in extra[kind] - {"z"} if k in item})
        if kind == "polygon":
            if "group" in item:
                mapping["group_id"] = item["group"]
            if "opacity" in item:
                mark["style"] = dict(fill_opacity=item["opacity"])
        if kind == "box":
            mark["boxes"] = item["boxes"]
        if item.get("closed"):
            closed.append(key)
        raw["columns"] = mapping
        bindings[key] = raw
        layers.append(
            dict(binding_id=key, marks=[mark], **({"id": item["id"]} if "id" in item else {}))
        )
    if not layers:
        raise ValueError("A composite needs data layers.")
    ids = list(bindings)

    def resolve(refs):
        if any(type(k) is int and not 1 <= k <= len(ids) for k in refs):
            raise ValueError("Layer numbers start at one.")
        return [ids[k - 1] if type(k) is int else k for k in refs]

    observations = [
        k
        for k, b in bindings.items()
        if "derived" not in b and b.get("series_role", "data") == "data"
    ]
    for item in [*bindings.values(), *decorations]:
        if "derived" in item:
            item["derived"] = dict(item["derived"], inputs=resolve(item["derived"]["inputs"]))
        elif (item.get("type") == "bracket" or item.get("series_role") == "fit") and observations:
            item["derived"] = dict(method=item.get("type", "fit"), inputs=observations)
    view = {k: req[k] for k in view_fields if k in req}
    view.update(id="main", layers=layers)
    if mode != "cartesian":
        coord = {"kind": mode, **req.get("polar", {})}
        coord.update({k: req[k] for k in ("labels", "label_orientation") if k in req})
        if mode == "polar" and closed:
            coord.setdefault("wrap", "negative")
        view["coordinate"] = coord
    if closed:
        view["closed_lines"] = closed
    if decorations:
        view["decorations"] = decorations
    view.setdefault(
        "legend",
        len(layers) > 1
        and mode == "cartesian"
        and not decorations
        and not any(k in req for k in ("stack", "inset", "axis_break", "waterfall"))
        and not any(
            m["type"] in ("contour", "polygon") for entry in layers for m in entry["marks"]
        ),
    )
    out = dict(
        bindings=bindings,
        views=[view],
        name=req.get("name", "Figure"),
        script=req.get("script"),
        panel_size=req.get(
            "panel_size", "120x112.5" if stack and stack.get("share") == "x" else "120x55"
        ),
    )
    if stack:
        only_keys(stack, {"share", "facets"})
        facets = stack["facets"]
        groups = [resolve(f["layers"]) for f in facets]
        if len(groups) < 2 or sorted(k for group in groups for k in group) != sorted(ids):
            raise ValueError("Partition all bindings into disjoint facets.")
        out["stack"] = dict(share=stack["share"], weights=[f.get("weight", 1) for f in facets])
        out["views"] = []
        for i, (facet, keys) in enumerate(zip(facets, groups, strict=True)):
            only_keys(facet, {"layers", "label", "weight"})
            part = dict(view, id=f"facet{i}", layers=[layers[ids.index(k)] for k in keys])
            if "label" in facet:
                part["y_label" if stack["share"] == "x" else "x_label"] = facet["label"]
            out["views"].append(part)
    if "inset" in req:
        inset = req["inset"]
        only_keys(inset, {"x", "y", "position", "box", "highlight", "container"})
        if "box" in inset and "position" in inset:
            raise ValueError("Choose box or position.")
        placement = dict(parent_view="main", margins_mm=[9, 2, 3, 6])
        if "box" in inset:
            placement.update(box=inset["box"])
        else:
            placement.update(
                anchor=inset.get("position", "top-right"), size_mm=[30, 16], padding_mm=2.6
            )
        out["views"].append(
            dict(
                id="main-zoom",
                zoom=dict(
                    view="main", x=inset["x"], y=inset["y"], highlight=inset.get("highlight", True)
                ),
                placement=placement,
                container=inset.get("container", {}),
            )
        )
    return out
