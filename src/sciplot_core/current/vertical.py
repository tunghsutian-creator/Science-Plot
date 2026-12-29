"""Lower a companion curve to physical axes without altering frozen table columns."""

from .contracts import quantity
from .panel import set_presentation

SWAP = {
    "x_end": "y_end",
    "y_end": "x_end",
    "x": "y",
    "y": "x",
    "x_low": "y_low",
    "x_high": "y_high",
    "y_low": "x_low",
    "y_high": "x_high",
}


def options(item):
    orientation = item.pop("orientation", "horizontal")
    if orientation == "horizontal_bars":
        if item.get("rule_id") != "categorical" and not item.get("stack_bars"):
            raise ValueError("Use horizontal_bars for categorical marks.")
        return item.pop("axis_layout", {}), {}, True
    if orientation not in ("horizontal", "vertical"):
        raise ValueError("Use orientation horizontal or vertical.")
    if orientation == "horizontal":
        return None
    if item.keys() & {"zoom", "coordinate", "kind"}:
        raise ValueError(
            "Vertical orientation requires a Cartesian curve. A zoom inherits its parent."
        )
    # Labels, units of padding and transform overrides are specified on paper.
    layout = item.pop("axis_layout", {})
    directions = {}
    for dim in "xy":
        config = layout.get(dim, {})
        alternate = layout.get("bottom" if dim == "x" else "left", {})
        for source, key in (
            (item, dim + "_direction"),
            (config, "direction"),
            (alternate, "direction"),
        ):
            if key in source:
                if dim in directions or source[key] not in ("ascending", "descending"):
                    raise ValueError("Specify ascending or descending once per physical axis.")
                directions[dim] = source.pop(key)
        if "label" in config:
            item[dim + "_label"] = config.pop("label")
    for suffix in ("_label", "_scale", "_padding"):
        pair = {SWAP[d] + suffix: item.pop(d + suffix) for d in "xy" if d + suffix in item}
        item.update(pair)
    return layout, directions, False


def project(view, scales, settings):
    layout, directions, bars = settings
    if bars:
        if scales[0]["quantity"] != "category" or any(
            m["type"] not in ("bar", "errorbar", "point", "segment", "stick")
            for layer in view["layers"]
            for m in layer["marks"]
        ):
            raise ValueError("Choose categorical responses for horizontal bars.")
        for layer in view["layers"]:
            for mark in layer["marks"]:
                if (
                    mark["type"] == "point"
                    and layer.get("specimens")
                    and "palette_slot" not in layer
                ):
                    layer.setdefault("point_dodge", "none")
                if mark["type"] in ("bar", "stick"):
                    mark["horizontal"] = True
    elif (
        view.keys() & {"coordinate", "media", "display_stack", "contour"}
        or any(
            m["type"] not in {"point", "line", "band", "errorbar", "bar"}
            for layer in view["layers"]
            for m in layer["marks"]
        )
        or any(s["quantity"] == "category" for s in scales)
    ):
        raise ValueError(
            "Vertical orientation requires a Cartesian curve with points or intervals."
        )
    if not bars:
        for layer in view["layers"]:
            for mark in layer["marks"]:
                if mark["type"] == "bar" or mark.keys() & {"area_fill", "interpolation"}:
                    mark["horizontal"] = True
    view["orientation"] = "horizontal_bars" if bars else "vertical"
    view["axes"].reverse()
    scales.reverse()
    for d, axis, scale in zip("xy", view["axes"], scales, strict=True):
        scale.update(id="scale:" + d, dimension=d, direction=directions.get(d, scale["direction"]))
        axis.update(id="axis:" + d, side="bottom" if d == "x" else "left", scale_id=scale["id"])
        if d == "x" and ("Endo " in axis["label"] or "Exo " in axis["label"]):
            up, down = ("←", "→") if scale["direction"] == "descending" else ("→", "←")
            axis["label"] = (
                axis["label"]
                .replace("Endo ↑", "Endo " + up)
                .replace("Endo ↓", "Endo " + down)
                .replace("Exo up", "Exo " + up)
                .replace("Exo down", "Exo " + down)
            )
    for layer in view["layers"]:
        for field in ("mappings", "mapping_semantics"):
            layer[field] = {SWAP.get(k, k): v for k, v in layer[field].items()}
    set_presentation(view, dict(axis_layout=layout))


def align_domain(owners, axes, lookup):
    """A scalar grid owns its cell edges. Only an automatic companion can adopt them."""
    if not any(v.get("orientation") == "vertical" for v in owners):
        return
    pairs = [(v, lookup[a["scale_id"]]) for v, a in zip(owners, axes, strict=True)]
    fixed = next(
        (
            s
            for v, s in pairs
            if any(m["type"] == "scalar_grid" for layer in v["layers"] for m in layer["marks"])
        ),
        None,
    )
    shared = next((s["quantity"] for v, s in pairs if v["rule_id"] != "geometry"), None)
    for view, scale in pairs:
        if (
            shared
            and view["rule_id"] == "geometry"
            and quantity("ordinary_xy", scale["quantity"]) == quantity("ordinary_xy", shared)
        ):
            scale["quantity"] = shared
            for layer in view["layers"]:
                layer["mapping_semantics"]["y"] = shared
        if fixed is None:
            continue
        if view.get("orientation") == "vertical" and scale["domain_rule"] == {
            "minimum": {"mode": "auto"},
            "maximum": {"mode": "auto"},
        }:
            scale.update(domain_rule=fixed["domain_rule"].copy(), domain=list(fixed["domain"]))
