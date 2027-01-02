"""Resolve authored pens against real marks. The v4 mark owns the value, not its source."""

from math import isclose
from sys import float_info

from sciplot_core.plot_document.errors import at
from sciplot_core.rendering_contract import contract_value
from sciplot_core.rendering_contract.projection import marker_radius
from .contracts import invalid_field

POINT = {"marker_diameter_pt", "marker_size_pt", "marker_line_width_pt"}
PENS = POINT | {"line_width_pt"}
SIZE = {"marker.size_pt", "marker_diameter_pt"}
ALIASES = {
    "line.width_pt": "line_width_pt",
    "point.size_pt": "marker_size_pt",
    "marker.size_pt": "marker_size_pt",
}

UNSUPPORTED = {
    "mesh_width_pt",
    "border_width_pt",
    "major_tick_width_pt",
    "minor_tick_width_pt",
    "median_width_pt",
    "stroke_pt",
    "errorbar.width_pt",
    *ALIASES,
}


def owns(fields, key):
    return fields.get(key) == "panel" or key in SIZE and any(fields.get(k) == "panel" for k in SIZE)


def _reject(path, value, expected, message, **context):
    raise invalid_field(path, message, value, expected, **context)


def _number(key, value, path):
    zero = key == "marker_line_width_pt"
    if (
        type(value) not in (float, int)
        or not 0 <= value <= float_info.max
        or (value == 0 and not zero)
    ):
        expected = "finite >= 0 pt" if zero else "finite > 0 pt"
        _reject(path, value, expected, f"Use {expected} for {key}.")


def _take(pens, obj, path, view, binding=None, kind=None):
    if not isinstance(obj, dict):
        return
    for key in list(obj):
        if key in PENS:
            field = at(path, key)
            value = obj[key]
            _number(key, value, field)
            allowed = ("line", "stick") if key == "line_width_pt" else ("point",)
            if kind is not None and kind not in allowed:
                _reject(field, kind, allowed, f"Set {key} on a matching mark.")
            pens.append((view, binding, kind, key, obj.pop(key), field))
        elif key in UNSUPPORTED:
            if (
                kind in ("polygon", "band")
                and key == "border_width_pt"
                and type(obj[key]) in (int, float)
                and obj[key] == 0
            ):
                continue
            _reject(
                at(path, key),
                key,
                "matching line or point style",
                f"Stroke weights: {key} is unavailable on this object. Use a supported mark style.",
            )


def mark_pens(obj, path, view=None, binding=None):
    """Detach pen values from a copied request before binding or copying a layer."""
    pens = []
    items = obj.get("marks")
    if not isinstance(items, (list, dict)):
        return pens
    copied = []
    for i, raw in enumerate(items if isinstance(items, list) else [items]):
        if not isinstance(raw, dict) or not isinstance(raw.get("style"), dict):
            copied.append(raw)
            continue
        mark = dict(raw, style=dict(raw["style"]))
        prefix = at(path, "marks") + (f"[{i}]" if isinstance(items, list) else "")
        _take(pens, mark["style"], prefix + ".style", view, binding, mark.get("type"))
        copied.append(mark)
    obj["marks"] = copied if isinstance(items, list) else copied[0]
    return pens


def separate(req):
    """Keep only authored choices until binding supplies stable addresses, roles and actual ink."""
    pens = []
    # Copy only containers that hold display fields. Data tables and provenance stay untouched.
    req = dict(req)

    def objects(obj, key):
        if isinstance(obj.get(key), list):
            obj[key] = [dict(row) if isinstance(row, dict) else row for row in obj[key]]
            for i, row in enumerate(obj[key]):
                if isinstance(row, dict):
                    yield i, row

    def check_axes(obj, path):
        for field in ("axis_layout", "axes"):
            axes = obj.get(field)
            if not isinstance(axes, dict):
                continue
            for dim, axis in axes.items():
                if isinstance(axis, dict):
                    _take(pens, axis, at(at(path, field), dim), None, kind="axis")

    check_axes(req, "")
    _take(pens, req, "", None)
    for i, series in objects(req, "series"):
        _take(pens, series, f"series[{i}]", "main", series.get("binding_id", f"source:{i}"))
    if "views" not in req:
        pens.extend(mark_pens(req, "", None))
    for i, view in objects(req, "views"):
        path = f"views[{i}]"
        name = view.get("id")
        check_axes(view, path)
        _take(pens, view, path, name)
        pens.extend(mark_pens(view, path, name))
        for j, entry in objects(view, "layers"):
            pens.extend(mark_pens(entry, f"{path}.layers[{j}]", name, entry.get("binding_id")))
    return req, pens


def apply_layer(layer, fields, contract, origins):
    """Apply simultaneous edits in physical order. Diameter includes the final outline."""
    styles = {m["type"]: m["style"] for m in layer["marks"]}
    explicit = {}
    dest = origins.setdefault(layer["id"], {})
    fields = sorted(fields, key=lambda row: row[0] == "marker_diameter_pt")
    # A later outline edit must keep an explicitly sized point at its authored outer diameter.
    if dest.get("marker_diameter_pt") == "panel" and "point" in styles:
        changes = {key: path for key, _, path in fields}
        if "marker_line_width_pt" in changes and not changes.keys() & {
            "marker_size_pt",
            "marker_diameter_pt",
        }:
            point = styles["point"]
            edge = point.get(
                "marker_line_width_pt", contract_value("marker.line_width_pt", contract)
            )
            diameter = 2 * point["marker_size_pt"] + edge
            fields.append(("marker_diameter_pt", diameter, changes["marker_line_width_pt"]))
    for key, requested, path in fields:
        value = requested
        _number(key, value, path)
        style = styles.get("point") if key in POINT else styles.get("line", styles.get("stick"))
        if style is None:
            _reject(
                path,
                value,
                list(styles),
                f"No matching mark property {key} on {layer['id']}.",
                target=layer["id"],
            )
        if key == "marker_diameter_pt":
            try:
                value = marker_radius(value, style, contract)
            except ValueError as exc:
                _reject(
                    path, value, "greater than marker stroke (pt)", str(exc), target=layer["id"]
                )
        prop = "marker_size_pt" if key == "marker_diameter_pt" else key
        if prop in explicit and not isclose(style[prop], value, rel_tol=1e-12):
            _reject(
                path,
                requested,
                {prop: style[prop]},
                f"Conflicting {prop} settings. Supply one value.",
                code="conflicting_fields",
                related_path=explicit[prop],
            )
        style[prop] = value
        if (
            key in POINT
            and "marker_size_pt" in style
            and not (
                0
                < 2 * style["marker_size_pt"] + style.get("marker_line_width_pt", 0)
                <= float_info.max
            )
        ):
            _reject(path, requested, "finite outer diameter", "Use a finite marker diameter.")
        explicit[prop] = path
        name = "marker.size_pt" if key == "marker_size_pt" else key
        if name in SIZE:
            for old in SIZE - {name}:
                dest.pop(old, None)
        dest[name] = "panel"


def apply(fig, pens, *, creating=False):
    if not pens:
        return
    spec = fig["spec"]
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    origins = fig.setdefault("declaration", {}).setdefault("preference_origin", {})
    # Binding copies zoom children before authored pens have been resolved.
    # Include those copies only at creation, never on a later local override.
    views = {}
    for view in spec["views"]:
        names = {view["id"].removeprefix("view:")}
        if creating and "zoom_of" in view:
            names.update(views[view["zoom_of"]])
        views[view["id"]] = names
    selected = {}
    for name, binding, kind, key, value, path in pens:
        by_role = {}
        for view in spec["views"]:
            if name is not None and name not in views[view["id"]]:
                continue
            for layer in view["layers"]:
                if binding is not None and layer["binding_id"] != binding:
                    continue
                kinds = {m["type"] for m in layer["marks"]}
                if kind is not None and kind not in kinds:
                    continue
                if not kinds.intersection({"point"} if key in POINT else {"line", "stick"}):
                    continue
                role = sources.get(layer["dataset_id"], {}).get("series_role", layer["role"])
                by_role.setdefault(role, []).append(layer)
        if not by_role:
            _reject(
                path,
                value,
                "point" if key in POINT else "line",
                f"No matching mark for {key}. Select a series or layer with that mark.",
            )
        if len(by_role) == 1:
            targets = next(iter(by_role.values()))
        elif binding is None and "measurement" in by_role:
            # A broad default must not restyle fits, baselines or references.
            targets = by_role["measurement"]
        else:
            _reject(
                path,
                value,
                {role: [layer["id"] for layer in layers] for role, layers in by_role.items()},
                f"Multiple roles match {key}. Set it on the intended series or layer marks[].style.",
            )
        for layer in targets:
            scope = (name is not None) + (binding is not None)
            fields = selected.setdefault(layer["id"], (layer, {}))[1]
            prop = "marker_size_pt" if key == "marker_diameter_pt" else key
            if prop not in fields or fields[prop][0] < scope:
                fields[prop] = (scope, [])
            if fields[prop][0] == scope:
                fields[prop][1].append((key, value, path))
    for layer, fields in selected.values():
        apply_layer(
            layer,
            [row for _, items in fields.values() for row in items],
            spec["rendering_contract"],
            origins,
        )
