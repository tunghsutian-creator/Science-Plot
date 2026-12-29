"""Lower shorthand and explicit polar layers onto the same frozen measurement graph."""

from sciplot_core.rendering_contract.registry import ink
from math import isfinite
from sciplot_core.rendering_contract.quantities import header
from .prepare import only_keys

RULES = ("orientation_rose", "rose_sector", "polar_bar")
COORD = (
    "span_deg",
    "start_deg",
    "domain_deg",
    "unit",
    "origin_deg",
    "clockwise",
    "position",
    "radial_scaling",
    "inner_radius",
    "radius",
    "width_deg",
)
CHANNELS = {"theta", "theta_low", "theta_high", "r", "width_deg", "x", "y"}


def requested(view):
    if not isinstance(view, dict):
        return False
    if view.get("rule_id") in RULES or view.get("marks") in RULES:
        return True
    return isinstance(view.get("coordinate"), dict) and any(
        (m.get("type") if isinstance(m, dict) else m) in RULES
        for layer in view.get("layers", [])
        if isinstance(layer, dict) and isinstance(layer.get("marks"), list)
        for m in layer["marks"]
    )


def normalize(req, contract=None):
    if "views" not in req:
        panel = {"name", "panel_size", "min_width_mm", "script", "bindings", "samples"}
        req["views"] = [dict(id="main", **{k: req.pop(k) for k in list(req) if k not in panel})]
    if "min_width_mm" not in req:
        req.setdefault("panel_size", "90x55")
    bindings = req.setdefault("bindings", {})
    for view in req["views"]:
        if not requested(view):
            continue
        rule = view.pop("rule_id", "geometry")
        mark = view.pop("marks", rule)
        if rule not in (*RULES, "geometry", "ordinary_xy"):
            raise ValueError("Use the orientation_rose or polar_bar rule.")
        view["rule_id"] = "geometry"
        coord = view.setdefault("coordinate", {})
        if not isinstance(coord, dict) or coord.setdefault("kind", "polar") != "polar":
            raise ValueError("Rose sectors require polar coordinates.")
        for k in COORD:
            if k in view:
                if k in coord:
                    raise ValueError(f"Declare {k} only once.")
                coord[k] = view.pop(k)
        if coord.get("unit") == "°":
            coord["unit"] = "deg"
        if "domain_deg" in coord:
            domain = coord.pop("domain_deg")
            if (
                not isinstance(domain, list)
                or len(domain) != 2
                or any(type(v) not in (float, int) for v in domain)
            ):
                raise ValueError("Declare two angular bounds in degrees.")
            start, end = domain
            if (
                coord.setdefault("start_deg", start) != start
                or coord.setdefault("span_deg", end - start) != end - start
            ):
                raise ValueError("Angular domain and span do not agree.")
        coord.setdefault("span_deg", 360)
        if coord["span_deg"] in (180, 360):
            coord["span_deg"] = int(coord["span_deg"])
        coord.setdefault("position", "grouped")
        coord.setdefault("inner_radius", 0)
        coord.setdefault("origin_deg", 0)
        coord["auto_radius"] = "radius" not in coord
        width_column = None
        if isinstance(coord.get("width_deg"), str):
            width_column = coord.pop("width_deg")
        if "layers" not in view:
            raw = {
                k: view.pop(k)
                for k in list(view)
                if k
                in CHANNELS
                | {
                    "source",
                    "sheet",
                    "table",
                    "sha256",
                    "derived",
                    "label",
                    "sample_id",
                    "unit_row",
                    "sample_row",
                    "style",
                    "binding_id",
                }
            }
            if isinstance(raw.get("r"), list):
                if "series" in view:
                    raise ValueError("Use either a list of response columns or series.")
                view["series"] = [dict(r=c) for c in raw.pop("r")]
            items = view.pop("series", [{}])
            layers = view["layers"] = []
            for i, series in enumerate(items, 1):
                item = {**raw, **series}
                key = item.pop("binding_id", f"{view['id']}{i}")
                if key in bindings:
                    raise ValueError("Use unique sector binding IDs.")
                style = item.pop("style", {})
                item["columns"] = {k: item.pop(k) for k in list(item) if k in CHANNELS}
                bindings[key] = item
                layers.append(dict(binding_id=key, marks=[dict(type=mark, style=style)]))
        opacity = view.pop("fill_opacity", 0.34)
        for layer in view["layers"]:
            raw = bindings[layer["binding_id"]]
            marks = layer.pop("marks", [mark])
            if not isinstance(marks, list) or len(marks) != 1:
                raise ValueError("Use one sector mark per polar layer.")
            entry = marks[0] if isinstance(marks[0], dict) else dict(type=marks[0])
            only_keys(entry, {"type", "style", "width_deg", "fill_opacity"})
            if entry["type"] not in RULES:
                raise ValueError("Use sector marks on all layers.")
            coord.setdefault("radial_scaling", "linear" if entry["type"] == "polar_bar" else "area")
            if (
                "width_deg" in entry
                and coord.setdefault("width_deg", entry["width_deg"]) != entry["width_deg"]
            ):
                raise ValueError("Conflicting sector widths.")
            m = layer.pop("mappings", raw.get("columns", {}))
            only_keys(m, CHANNELS)
            if width_column is not None:
                m["width_deg"] = width_column
            if "theta_low" in m or "theta_high" in m:
                if (
                    not {"theta_low", "theta_high"} <= m.keys()
                    or m.keys() & {"x", "theta", "width_deg"}
                    or "width_deg" in coord
                ):
                    raise ValueError("Bind either both angular edges or a centre with width.")
                m["x"] = m.pop("theta_low")
            if "width_deg" in m:
                if "width_deg" in coord:
                    raise ValueError("Choose constant or measured angular widths.")
                m["sector_width"] = m.pop("width_deg")
            raw["columns"] = m
            raw.setdefault("x_quantity", "Angle")
            if len(view["layers"]) > 1:
                raw.setdefault("y_quantity", "Response")
            response = m.get("r", m.get("y"))
            if isinstance(response, str):
                raw.setdefault("label", header(response)[0])
            style = dict(entry.get("style", {}))
            if "fill_color" in style:
                style["line_color"] = style.pop("fill_color")
            amount = style.pop("fill_opacity", entry.get("fill_opacity", opacity))
            if not (type(amount) in (int, float) and 0 < amount <= 0.45):
                raise ValueError("Sector opacity must be positive and at most 0.45.")
            style.update(
                line_width_pt=ink(contract, "guide.line_width_pt", 0.45), line_opacity=amount
            )
            layer["marks"] = [dict(type="line", style=style)]
        coord["sector_legend"] = view.pop("legend", len(view["layers"]) > 1)


def setup(coord, layers, data):
    from sciplot_core.plot_grammar.sectors import partition

    if coord["span_deg"] not in (180, 360) or coord["position"] not in ("stacked", "grouped"):
        raise ValueError("Choose 180° or 360° and stacked or grouped sectors.")
    if coord["radial_scaling"] not in ("linear", "area") or coord["unit"] not in ("deg", "rad"):
        raise ValueError("Use linear or area radial scaling and degrees or radians.")
    for k in ("origin_deg", "start_deg", "inner_radius", "radius", "width_deg"):
        if k in coord and (type(coord[k]) not in (float, int) or not isfinite(coord[k])):
            raise ValueError(f"Specify a finite numeric {k}.")
    if not 0 <= coord["inner_radius"] < 1:
        raise ValueError("Use an inner radius fraction in [0,1).")
    negative = any(
        v is not None and v < 0 for ds in data.values() for v in ds["columns"]["x"]["values"]
    )
    coord.setdefault("start_deg", -coord["span_deg"] / 2 if negative else 0)
    coord["origin_deg"] %= 360
    for layer in layers:
        if layer["label"] == layer["binding_id"]:
            name = header(data[layer["dataset_id"]]["columns"]["y"]["label"])[0]
            layer["label"] = layer["legend"]["label"] = name
    partition(dict(coordinate=coord, layers=layers), data, refresh=True)
