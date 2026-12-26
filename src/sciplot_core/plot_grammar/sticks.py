"""Independent baseline-to-peak paths and compact reference lanes."""

from copy import deepcopy


def stems(data, mark):
    from .mark_geometry import Geometry

    base = mark["base"]
    result = []
    for x, y in zip(data["x"], data["y"], strict=True):
        if x is None or y is None:
            raise ValueError("A stick needs a measured position and intensity.")
        result.append(Geometry("path", ((x, base), (x, y)), mark["id"]))
    return result


def stick(options):
    if isinstance(options, str):
        options = dict(type=options)
    if (
        not isinstance(options, dict)
        or options.get("type") != "stick"
        or options.keys() - {"type", "base", "style"}
    ):
        raise ValueError("Use a stick mark with base and optional line style.")
    return dict(
        type="stick", base=options.get("base", 0.0), style=deepcopy(options.get("style", {}))
    )


def _tracks(item):
    keys = item.keys() & {"reference_tracks", "reference_sticks"}
    if not keys:
        return []
    if len(keys) > 1:
        raise ValueError("Declare reference_tracks only once.")
    items = item.pop(keys.pop())
    return items if isinstance(items, list) else [items]


def expand_tracks(req):
    """Desugar before binding. The reference is a real input with a private y scale."""
    views = req["views"]
    extra = _tracks(req)
    if not extra and not any({"reference_tracks", "reference_sticks"} & v.keys() for v in views):
        return
    roots = [v for v in views if "parent_view" not in v.get("placement", {})]
    if not roots:
        raise ValueError("Reference tracks require a Cartesian root view.")
    owner = next((v for v in roots if v["id"] == "main"), roots[0])
    grid = req.setdefault("grid", {})
    grid["gap_y_mm"] = 0
    rows = {}
    groups = req["share_scales"]
    bindings = req["bindings"]
    measured = {k for v in views for k in v.get("bindings", [])}
    measured.update(
        e["binding_id"] for v in views for e in v.get("layers", []) if "binding_id" in e
    )
    ordered = []
    for view in views:
        ordered.append(view)
        cards = _tracks(view) + (extra if view is owner else [])
        if not cards:
            continue
        if view not in roots or "coordinate" in view or "asset_id" in view:
            raise ValueError("Reference tracks require a Cartesian root view.")
        pos = view.get("placement", {})
        row = pos.get("row", roots.index(view))
        if pos.get("row_span", 1) != 1:
            raise ValueError("Place reference tracks below a single grid row.")
        rows[row] = max(len(cards), rows.get(row, 0))
        names = [view["id"]]
        for i, card in enumerate(cards, 1):
            item = dict(binding_id=card) if isinstance(card, str) else deepcopy(card)
            if not isinstance(item, dict):
                raise ValueError("Use a reference binding ID or a card source.")
            name = item.pop("id", f"ref{row + 1}-{pos.get('column', 0) + 1}-{i}")
            key = item.pop("binding_id", name)
            mark = stick(dict(type="stick", base=item.pop("base", 0), style=item.pop("style", {})))
            if key in bindings and item.keys() & {"source", "table"}:
                raise ValueError(f"Duplicate reference binding {key}.")
            if key in measured and bindings.get(key, {}).get("series_role") != "reference":
                raise ValueError(f"Use a separate reference binding for {key}.")
            raw = bindings.setdefault(key, {})
            raw.update(item)
            if raw.setdefault("series_role", "reference") != "reference":
                raise ValueError(f"{key} must have series_role=reference.")
            raw.setdefault("label", key)
            raw.setdefault("x", 0)
            raw.setdefault("y", 1)
            lane = dict(
                id=name,
                reference_track=True,
                legend=False,
                axis_layout=dict(
                    y=dict(
                        ticks_visible=False,
                        tick_labels_visible=False,
                        label_visible=False,
                        minor_ticks_visible=False,
                    )
                ),
                placement=dict(
                    row=row, column=pos.get("column", 0), column_span=pos.get("column_span", 1)
                ),
                rule_id=view.get("rule_id", "geometry"),
            )
            if lane["rule_id"] == "geometry":
                mapping = {d: raw.pop(d) for d in "xy"}
                lane.update(layers=[dict(binding_id=key, mappings=mapping, marks=[mark])])
            else:
                lane.update(bindings=[key], marks=mark, stack=False)
            for field in ("limits", "ticks"):
                if "x" in view.get(field, {}):
                    lane[field] = {"x": deepcopy(view[field]["x"])}
            for field in ("x_scale", "x_padding", "x_label"):
                if field in view:
                    lane[field] = view[field]
            names.append(name)
            ordered.append(lane)
        groups.append(dict(axis="x", views=names, align=True))
    count = max(
        v.get("placement", {}).get("row", i) + v.get("placement", {}).get("row_span", 1)
        for i, v in enumerate(roots)
    )
    stack = req.get("stack", {})
    weights = stack.pop("weights", grid.get("row_weights", [1] * count))
    if len(weights) != count or stack.get("share", "x") != "x":
        raise ValueError("Reference tracks share x and need one weight per original row.")
    expanded = []
    start = {}
    for row, weight in enumerate(weights):
        start[row] = len(expanded)
        expanded.extend([weight] + [0.32 * weight] * rows.get(row, 0))
    grid["row_weights"] = expanded
    for i, v in enumerate(roots):
        pos = v.setdefault("placement", {})
        pos["row"] = start[pos.get("row", i)]
    offset = 0
    for v in ordered:
        if v.get("reference_track"):
            offset += 1
            pos = v["placement"]
            pos["row"] = start[pos["row"]] + offset
        else:
            offset = 0
    req["views"] = ordered
