"""Pair real spectra or categorical responses without reflecting the data."""

from .prepare import COLUMNS, only_keys


def expand(req):
    config = req.pop("mirror")
    if not isinstance(config, dict) or config.get("axis") not in ("x", "y"):
        raise ValueError("Mirror axis must be x or y.")
    wings = config["axis"] == "x"
    halves = ("left", "right") if wings else ("top", "bottom")
    only_keys(config, {"axis", *halves})
    rule = req.pop("rule_id", "categorical" if wings else "ordinary_xy")
    if rule == "mirror_plot":
        rule = "categorical" if wings else "ordinary_xy"
    if wings and rule != "categorical":
        raise ValueError("Mirror wings require categorical bars.")
    defaults = {k: req.pop(k) for k in list(req) if k in COLUMNS | {"table"}}
    options = {
        k: req.pop(k)
        for k in (
            "marks",
            "x_scale",
            "x_label",
            "y_label",
            "limits",
            "ticks",
            "line_width_pt",
            "bar_panel_fraction",
        )
        if k in req
    }
    only_keys(req, {"name", "panel_size", "min_width_mm", "script", "bindings", "samples"})
    if "min_width_mm" not in req:
        req.setdefault("panel_size", "150x75" if wings else "120x85")
    bindings = req.setdefault("bindings", {})
    views = req["views"] = []
    hidden = dict(ticks_visible=False, tick_labels_visible=False, label_visible=False)
    for i, side in enumerate(halves):
        items = config.get(side)
        if not isinstance(items, list):
            items = [items]
        if not items or wings and len(items) != 1:
            raise ValueError(f"Supply data for mirror {side}.")
        keys = []
        style = dict(options)
        style.setdefault("marks", "bar" if wings else "line")
        for j, item in enumerate(items):
            if isinstance(item, str) and item in bindings:
                keys.append(item)
                continue
            if not isinstance(item, dict):
                raise ValueError(f"Supply a binding for mirror {side}.")
            raw = {**defaults, **item}
            for k in ("marks", "y_label", "x_label", "line_width_pt"):
                if k in raw:
                    style[k] = raw.pop(k)
            key = raw.pop("binding_id", side + str(j + 1))
            if key in bindings or raw.get("series_role", "data") != "data":
                raise ValueError("Use distinct measured mirror bindings.")
            if len(items) > 1:
                raw.setdefault("label", str(raw.get("sample_id", key)))
            keys.append(key)
            bindings[key] = raw
        if style["marks"] not in (("bar",) if wings else ("line", "point", "point_line", "stick")):
            raise ValueError("Use Cartesian spectra or horizontal categorical bars.")
        if wings:
            style.update(
                orientation="horizontal_bars",
                axes=dict(y=hidden),
                container=dict(frame_sides=dict(left=bool(i), right=not i)),
            )
            style.setdefault("bar_panel_fraction", 0.12)
        elif i == 0:
            style["axes"] = dict(x=hidden)
        views.append(
            dict(
                id=side,
                mirror_side=side,
                bindings=keys,
                rule_id=rule,
                **style,
                placement=dict(row=0 if wings else i, column=i if wings else 0),
            )
        )
    req.update(
        grid=dict(weight_basis="plot", gap_x_mm=0, gap_y_mm=0),
        share_scales=[dict(axis="y" if wings else "x", views=list(halves), align=True)],
    )


def orient(view, scales):
    side = view["mirror_side"]
    dim = "x" if side in ("left", "right") else "y"
    axis = next(s for s in scales if s["dimension"] == dim)
    minimum = axis["domain_rule"]["minimum"]
    if axis["transform"] != "linear" or minimum.get("value", 0) != 0:
        raise ValueError("Mirror responses require a linear zero baseline.")
    axis["direction"] = "descending" if side in ("bottom", "left") else "ascending"
    axis["domain_rule"]["minimum"] = dict(mode="fixed", value=0)


def corridor(spec):
    """Freeze a physical lane from actual font advances, before the grid is fitted."""
    from sciplot_core.plot_backends.managed import Renderer
    from sciplot_core.rendering_contract import contract_value

    labels = spec["views"][0]["axes"][1]["tick_labels"]
    binding = spec["rendering_contract"]
    font = contract_value("font.family", binding)
    size = (
        spec["theme"]["project"]
        .get("axis", {})
        .get("tick_font_size_pt", contract_value("font.size_pt", binding))
    )
    with Renderer() as worker:
        width = worker.label_width(labels, font, size)
    spec["layout"]["gap_x_mm"] = width + 4.0


def validate(fig):
    """Preserve the two halves, sample order and raw response through rebind and replay."""
    spec = fig["spec"]
    pair = spec["views"]
    sides = [v.get("mirror_side") for v in pair]
    if sides not in (["left", "right"], ["top", "bottom"]):
        raise ValueError("Mirror needs both ordered half views.")
    wings = sides[0] == "left"
    index = int(wings)
    common = pair[0]["axes"][index]
    scales = {s["id"]: s for s in spec["scales"]}
    sources = {s["binding_id"]: s for s in fig["sources"]}
    for view in pair:
        if view["axes"][index]["scale_id"] != common["scale_id"]:
            raise ValueError("The mirror halves must share their independent axis.")
        for layer in view["layers"]:
            if wings:
                labels = view["axes"][1].get("tick_labels")
                if (
                    view.get("orientation") != "horizontal_bars"
                    or labels != common.get("tick_labels")
                    or labels != sources[layer["binding_id"]].get("categories")
                ):
                    raise ValueError("Both mirror wings must match the ordered central categories.")
            dim = "x" if wings else "y"
            scale = scales[layer[dim + "_scale"]]
            response = fig["datasets"][layer["dataset_id"]]["columns"][layer["mappings"][dim]][
                "values"
            ]
            if (
                any(v is None or v < 0 for v in response)
                or scale["transform"] != "linear"
                or scale["domain_rule"]["minimum"].get("value") != 0
                or scale["direction"]
                != ("descending" if view["mirror_side"] in ("bottom", "left") else "ascending")
            ):
                raise ValueError(
                    "Mirror responses must be nonnegative with the declared zero baseline and direction."
                )
