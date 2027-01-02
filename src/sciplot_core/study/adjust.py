"""Copy-on-write PanelDeclaration transforms. Only new bindings may open a table."""

from sciplot_core.plot_document.errors import at
from sciplot_core.rendering_contract.registry import unified
from sciplot_core.rendering_contract import domains
from copy import deepcopy
from fnmatch import fnmatchcase

from sciplot_core.current import addresses, declaration, figure, panel, view_graph, strokes
from sciplot_core.current.contracts import axis_policy, axis_title, invalid_field
from sciplot_core.current.prepare import only_keys
from sciplot_core.current.service import STYLES
from sciplot_core.rendering_contract.quantities import catalog

FROZEN = "Existing bindings and measured columns are frozen. Use revise or replace."
STYLES_BY_NAME = {k.removeprefix("style."): v for k, v in STYLES.items()}
STYLES_BY_NAME.update(
    {key: (kind, key) for kind, key in STYLES.values() if kind in ("line", "point", "band")}
)
FILL_MARKS = {"bar", "band", "polygon", "boxplot"}
FILL_FIELDS = {"fill_opacity", "fill_color", "border_width_pt", "border_color"}
STICK_FIELDS = {"line_color", "line_width_pt", "line_style"}
INSET_EXAMPLE = (
    ' Example [{"op":"add_binding","id":"aux","binding":{"source":"prepared/new.csv","x":0,"y":1}},'
    '{"op":"add_view","view":{"id":"extra","rule_id":"ordinary_xy","bindings":["aux"],'
    '"placement":{"parent_view":"main","anchor":"auto"}}}]'
)


def operations(edits):
    if isinstance(edits, dict):
        if "target" in edits or "op" in edits:
            edits = [edits]
        else:
            result = []
            for key, value in edits.items():
                address, dot, field = key.partition(".")
                result.append(dict(target=address, set={field: value} if dot else value))
            # A simultaneous exact layer override wins over view and wildcard defaults.
            edits = sorted(
                result, key=lambda op: op["target"].startswith("layer:") and "*" not in op["target"]
            )
    if (
        not isinstance(edits, list)
        or not 1 <= len(edits) <= 100
        or not all(isinstance(op, dict) for op in edits)
    ):
        raise ValueError("Provide 1 to 100 operations or a property dictionary.")
    return edits


def _style_fields(layer):
    """Suggest only properties addressable on the marks in this layer."""
    kinds = {mark["type"] for mark in layer["marks"]}
    fields = {"label", "visible", "z_order"}
    for name, (kind, prop) in STYLES_BY_NAME.items():
        if kind in kinds or ("stick" in kinds and kind == "line" and prop in STICK_FIELDS):
            fields.add(name)
    if kinds & FILL_MARKS:
        fields.update(FILL_FIELDS)
    if any(m["type"] == "bar" and "panel_fraction" in m for m in layer["marks"]):
        fields.add("bar_panel_fraction")
    if "line" in kinds:
        fields.add("line_opacity")
    if "point" in kinds:
        fields.update(("marker_diameter_pt", "marker_line_width_pt", "marker_opacity"))
    if "point_labels" in layer:
        fields.add("label_offsets")
    return ", ".join(sorted(fields))


def style(layer, key, value, binding=None):
    if key in {"visible", "z_order"}:
        layer[key] = value
        return
    if key == "label":
        layer["label"] = layer["legend"]["label"] = value
        return
    if key == "bar_panel_fraction":
        if type(value) not in (int, float) or not 0 < value < 1:
            raise ValueError("Use a positive fractional bar width below 1.")
        for mark in layer["marks"]:
            if mark["type"] == "bar":
                mark.pop("width_policy", None)
                slots = max(1, round(mark["width_data"] / mark["panel_fraction"]))
                mark.update(
                    panel_fraction=value,
                    width_data=min(catalog()["bar_style"]["max_slot_fraction"], slots * value),
                )
                return
    key = key.removeprefix("marks.").removeprefix("style.")
    pen = strokes.ALIASES.get(key, key)
    if pen in strokes.PENS:
        # Direct callers edit an isolated layer without a declaration.
        strokes.apply_layer(layer, [(pen, value, key)], binding, {})
        return
    kind, prop = STYLES_BY_NAME.get(key, (None, None))
    if key in FILL_FIELDS:
        kind = next((m["type"] for m in layer["marks"] if m["type"] in FILL_MARKS), None)
        prop = key
    if key in {"line_opacity", "marker_opacity", "marker", "marker_fill_color"}:
        kind = "line" if key == "line_opacity" else "point"
        prop = key
    if prop == "marker" and isinstance(value, str):
        from sciplot_core.plot_grammar.styles import normalize_marker

        value = normalize_marker(value)
    for mark in layer["marks"]:
        if mark["type"] == "stick" and kind == "line" and prop in STICK_FIELDS:
            mark["style"][prop] = value
            return
        if mark["type"] != kind:
            continue
        if kind == "errorbar" and prop == "line_color":
            mark.pop("auto_contrast", None)
        if prop == "marker_thin_factor":
            mark["style"].pop("marker_density", None)
            if value == "auto":
                mark["style"].update(marker_density="physical", marker_thin_factor=1)
                return
        if (
            binding
            and unified(binding)
            and layer.get("sample_id")
            and prop.endswith("_color")
            and kind != "errorbar"
        ):
            # Keep the user’s explicit highlight distinct from inherited sample ink.
            mark.setdefault("color_overrides", {})[prop] = value
        mark["style"][prop] = value
        return
    allowed = _style_fields(layer)
    error = ValueError(f"No matching mark property {key} on {layer['id']}. Use {allowed}.")
    error.actual = key
    error.expected = allowed.split(", ")
    raise error


def axis_change(ast, axis, key, value):
    scale = next(s for s in ast["scales"] if s["id"] == axis["scale_id"])
    if "coupled_x" in axis:
        if key == "ticks":
            if value == "auto":
                axis["coupled_x"].pop("ticks", None)
            else:
                axis["coupled_x"]["ticks"] = value
            return
        if key == "label":
            axis["coupled_x"]["label"] = axis["label"] = value
            axis.pop("label_lines", None)
            return
        if key in ("limits", "minimum", "maximum", "padding", "phase_range_deg"):
            raise ValueError("Edit the primary x domain for coupled_x.")
    if key == "limits":
        if value == "auto":
            scale["domain_rule"] = {k: dict(mode="auto") for k in ("minimum", "maximum")}
        else:
            view_graph._window([scale], {scale["dimension"]: value})
    elif key in ("minimum", "maximum"):
        if scale["domain_rule"].get("require_extent"):
            raise ValueError("Edit the paired limits together.")
        scale["domain_rule"][key] = (
            dict(mode="auto") if value == "auto" else dict(mode="fixed", value=value)
        )
    elif key in ("padding", "phase_range_deg"):
        axis_policy(scale, key, value)
    elif key == "label":
        axis["label"], runs = axis_title(scale, value)
        axis.pop("label_lines", None)
        axis.pop("label_runs", None)
        if runs:
            axis["label_runs"] = runs
    elif key == "ticks":
        if "tick_labels" in axis:
            raise ValueError("The category tick list belongs to its input table.")
        if value == "auto":
            axis["ticks_mode"] = "automatic"
        elif isinstance(value, list) and value and value == sorted(set(value)):
            axis.update(ticks=value, ticks_mode="fixed")
        else:
            raise ValueError("Use increasing ticks or auto.")
    elif key in {"tick_direction", "grid_lines"}:
        panel.axis_option(axis, key, value)
    elif key in {"visible", "label_visible", "ticks_visible", "tick_labels_visible"}:
        axis[key] = value
    else:
        hint = " Use limits=[low, high], minimum or maximum." if key in {"range", "domain"} else ""
        raise ValueError(f"Unsupported axis property {key}.{hint}")


def _legend(ast, view, visible):
    from sciplot_core.plot_grammar.authoring import view_legend
    from sciplot_core.rendering_contract.native_key_budget import configure_key

    if type(visible) is not bool:
        raise ValueError("Use a boolean legend.")
    name = view["id"]
    guide = addresses.local_legend(ast, name)
    if guide is None:
        if not visible:
            return None
        if any(g.get("scope") == "figure" and g["visible"] for g in ast["guides"].values()):
            raise ValueError("Adjust the existing shared legend first.")
        entries = [
            layer
            for layer in view["layers"]
            if layer["role"] == "measurement"
            and layer.get("visible", True)
            and layer["label"].strip()
        ]
        if not entries:
            raise ValueError("A view legend needs a visible named measurement.")
        key = (
            "legend"
            if (name == "main" or len(ast["views"]) == 1) and "legend" not in ast["guides"]
            else "legend-" + name
        )
        guide = view_legend(view_id="view:" + name)
        guide["id"] = "guide:" + key
        if not any(layer["legend"]["visible"] for layer in entries):
            guide["layer_ids"] = [layer["id"] for layer in entries]
            guide["labels"] = {layer["id"]: layer["label"] for layer in entries}
        ast["guides"][key] = guide
        ast["guide_order"].append(key)
        configure_key(guide, view["layers"], None, len(ast["views"]) == 1)
    guide["visible"] = visible
    return guide


def _pen_edits(fields, path):
    for key, value in fields.items():
        name = key.removeprefix("marks.").removeprefix("style.")
        name = strokes.ALIASES.get(name, name)
        if name in strokes.PENS:
            yield key, (name, value, at(path, key))


def _placement_keys(fields):
    keys = {k.removeprefix("placement.") for k in fields if k.startswith("placement.")}
    if "placement" in fields:
        if not isinstance(fields["placement"], dict):
            raise ValueError("Specify placement as an object.")
        keys.update(fields["placement"])
    if keys & {"resolved_padding_mm", "resolved_anchor"}:
        raise ValueError("The planner owns resolved_anchor and resolved_padding_mm.")
    boxes = keys & {"box", "box_mm"}
    if len(boxes) > 1 or boxes and keys & {"anchor", "size_mm", "padding_mm"}:
        raise ValueError("Choose one inset box or an anchor with optional size_mm and padding_mm.")
    return keys


def assign(ast, target, obj, fields, binding=None, *, path="set", pens=None):
    if not isinstance(fields, dict) or not fields:
        raise ValueError("Supply nonempty properties in set.")
    if target.startswith("view:"):
        supplied = _placement_keys(fields)
        if supplied & {"anchor", "box", "box_mm", "size_mm", "padding_mm"}:
            placement = obj["placement"]
            stale = {"resolved_anchor", "resolved_padding_mm"}
            if supplied & {"box", "box_mm"}:
                stale.update({"box", "box_mm", "anchor", "size_mm", "padding_mm"})
            elif supplied & {"anchor", "size_mm"}:
                stale.update({"box", "box_mm"})
            for key in stale:
                placement.pop(key, None)
    if target.startswith("layer:"):
        local = dict(_pen_edits(fields, path))
        if pens is None:
            pens = local.values()
        if pens:
            strokes.apply_layer(obj, pens, binding, ast.setdefault("preference_origin", {}))
        fields = {key: value for key, value in fields.items() if key not in local}
    for key, value in fields.items():
        first, _, rest = key.partition(".")
        if (
            target.startswith("decoration:")
            and obj["type"] == "peak_callout"
            and key in {"x", "y", "guide", "offset_mm", "target_layer", "text"}
        ):
            obj[key] = value
            continue
        if (
            target.startswith("guide:")
            and obj.get("type") == "legend"
            and obj.get("scope") == "view"
            and key == "columns"
        ):
            # This is legend packing only. Measured columns remain frozen.
            from sciplot_core.rendering_contract.native_key_budget import set_columns

            set_columns(obj, value)
            continue
        if (target.startswith("layer:") and first in {"y", "x_column", "z", "sheet"}) or first in {
            "source",
            "table",
            "x",
            "y_column",
            "binding_id",
            "bindings",
            "dataset_id",
            "mappings",
            "columns",
            "datasets",
            "statistics",
            "sample_id",
            "derived",
        }:
            raise ValueError(FROZEN)
        if target == "panel" and key in ("size", "panel_size"):
            ast["panel_size"] = value
        elif target == "panel" and key == "reference_lines":
            view = ast["views"][0]
            if len(ast["views"]) != 1:
                raise ValueError("Address the decoration inside its view.")
            panel.set_references({"spec": {"views": [view], "rendering_contract": binding}}, value)
            view.setdefault("decorations", [])
        elif target == "panel" and key == "grid":
            only_keys(value, {"row_weights", "column_weights", "gap_x_mm", "gap_y_mm"})
            for k, v in value.items():
                (ast["layout"] if k.endswith("_mm") else ast["grid"])[k] = v
        elif target.startswith("axis:"):
            if "scale" in obj:
                if key == "limits" and value == "auto":
                    obj.pop("limits", None)
                elif key in ("limits", "direction", "scale"):
                    obj[key] = value
                else:
                    raise ValueError("Edit 3D axis limits, direction or scale.")
                continue
            axis_change(ast, obj, key, value)
            if obj["side"] == "left" and key in {
                "ticks_visible",
                "tick_labels_visible",
                "label_visible",
            }:
                field = "y_axis.label_visible" if key == "label_visible" else "y_axis.ticks_visible"
                ast.setdefault("preference_origin", {}).setdefault(target.split(":")[1], {})[
                    field
                ] = "panel"
        elif target.startswith("layer:"):
            if key == "warning_display":
                if value == "default":
                    obj.pop(key, None)
                else:
                    obj[key] = value
                continue
            if first == "label_offsets" and "point_labels" in obj:
                if rest:
                    obj.setdefault(first, {})[rest] = value
                else:
                    obj[first] = value
                continue
            style(obj, key, value, binding)
            if key == "label":
                for guide in ast["guides"].values():
                    if target in guide.get("labels", {}):
                        guide["labels"][target] = value
            field = {
                "label": "label",
                "marker": "point.marker",
                "point.marker": "point.marker",
                "line_opacity": "line.opacity",
                "marker_thin_factor": "marker.thin_factor",
                "point.every": "marker.thin_factor",
                "errorbar.color": "errorbar.color",
                "errorbar.width_pt": "errorbar.width_pt",
                "bar_panel_fraction": "bar_panel_fraction",
                "bar.opacity": "bar.fill_opacity",
                "fill_opacity": "bar.fill_opacity",
            }.get(key.removeprefix("marks.").removeprefix("style."))
            if field:
                ast.setdefault("preference_origin", {}).setdefault(target, {})[field] = "panel"
        elif target.startswith("view:") and key == "legend":
            _legend(ast, obj, value)
        elif target.startswith("view:") and first in {
            "axes",
            "axis_layout",
            "tick_direction",
            "grid_lines",
        }:
            options = value
            for part in reversed(rest.split(".") if rest else []):
                options = {part: options}
            if first in ("tick_direction", "grid_lines"):
                options = {first: value}
            panel.set_presentation(obj, dict(axis_layout=options))
        elif target.startswith("view:") and first in {
            "placement",
            "container",
            "axis_break",
            "waterfall",
            "aspect",
        }:
            if first in ("waterfall", "container"):
                origins = ast.setdefault("preference_origin", {}).setdefault(obj["id"], {})
                if first == "waterfall":
                    origins["offset_fraction"] = "panel"
                elif not rest or rest == "frame_sides":
                    origins["frame_closed"] = origins["inset.frame_closed"] = "panel"
                if first == "container" and (not rest or rest == "background"):
                    origins["inset.background"] = "panel"
            if rest:
                obj.setdefault(first, {})[rest] = value
            elif first == "placement":
                obj[first].update(value)
            elif value is None:
                obj.pop(first, None)
            else:
                obj[first] = value
        elif target.startswith("guide:") and key in {"visible", "location", "order"}:
            if key == "location" and obj.get("type") == "legend" and "view_id" in obj:
                view_id = obj["view_id"].removeprefix("view:")
                ast.setdefault("preference_origin", {}).setdefault(view_id, {})[
                    "legend.location"
                ] = "panel"
                if isinstance(value, str) and value.startswith(("inside-top-", "inside-bottom-")):
                    obj[key] = value.removeprefix("inside-")
                    continue
            if key == "order" and "members" in obj and set(value) == obj["members"].keys():
                labels = {
                    layer["sample_id"]: layer["id"]
                    for v in ast["views"]
                    for layer in v["layers"]
                    if layer["id"] in obj["order"]
                }
                obj[key] = [labels[k] for k in value]
            else:
                obj[key] = value
        elif target.startswith("decoration:") and key not in {"id", "type", "derived"}:
            obj[key] = value
        else:
            hint = ""
            if target.startswith("guide:"):
                choices = ["visible", "location"]
                if obj.get("type") == "legend":
                    choices.append("order")
                    if obj.get("scope") == "view":
                        choices.append("columns")
                hint = f" Choose from {choices}."
            raise ValueError(f"Unknown property {target}.{key}." + hint)


def zoom_component(ast, raw, placement):
    """Derive an inset solely from an accepted view, including offline measurements."""
    only_keys(raw, {"id", "zoom", "axes", "axis_layout", "container", "ticks"})
    zoom = raw["zoom"]
    if not isinstance(zoom, dict) or not {"view", "x", "y"} <= zoom.keys():
        raise ValueError("Use zoom with view, x and y intervals.")
    only_keys(zoom, {"view", "x", "y", "callout"})
    parent = zoom["view"]
    name = view_graph._id(raw["id"])
    source = next((v for v in ast["views"] if v["id"] == parent), None)
    if (
        not source
        or placement.get("parent_view") != parent
        or source.keys() & {"coordinate", "media", "axis_break", "waterfall", "record_plot"}
    ):
        raise ValueError(
            "Choose an existing unbroken Cartesian view and matching placement.parent_view."
        )
    child = deepcopy(source)
    child.update(
        id=name,
        zoom_of="view:" + parent,
        placement=dict(placement, kind="inset"),
        decorations=[],
        panel_label=None,
    )
    for k in ("highlights", "vector_key", "callout"):
        child.pop(k, None)
    callout = zoom.get("callout", "none")
    if callout not in ("none", "box", "corners"):
        raise ValueError("Use zoom.callout none, box or corners.")
    if callout != "none":
        child["callout"] = callout
    if "continuous" in child:
        child["continuous"]["colorbar_visible"] = False
    if "bubble" in child:
        child["bubble"]["visible"] = False
    axes = child["axes"]
    axes.pop("top", None)
    scales = []
    ticks = raw.get("ticks", {})
    if not isinstance(ticks, dict) or ticks.keys() - {"x", "y"}:
        raise ValueError("Specify tick lists by axis x or y.")
    for dim in "xy":
        axis = axes[dim]
        scale = deepcopy(next(s for s in ast["scales"] if s["id"] == axis["scale_id"]))
        scale["id"] = f"scale:{name}:{dim}"
        scales.append(scale)
        axis.update(
            id=f"axis:{name}:{dim}",
            scale_id=scale["id"],
            label_visible=False,
            ticks_mode="automatic",
        )
        axis.pop("tick_labels", None)
        if dim in ticks:
            axis.update(ticks=ticks[dim], ticks_mode="fixed")
        for layer in child["layers"]:
            layer[dim + "_scale"] = scale["id"]
    view_graph._window(scales, {d: zoom[d] for d in "xy"})
    panel.set_presentation(
        child, dict(raw, axis_layout=raw.get("axes", raw.get("axis_layout", {})))
    )
    # Copy ownership at the same instant as the marks. Later edits address just
    # one view. Axes, placement and the parent's legend are not copied settings.
    from .preferences import MARK_STYLE

    inherited = ast.get("preference_origin", {})
    origins = {}
    fields = MARK_STYLE.keys() | {"marks", "marker.thin_factor", "bar_panel_fraction"}
    styles = {k: v for k, v in inherited.get(parent, {}).items() if k in fields}
    if styles:
        origins[name] = styles
    for layer in child["layers"]:
        previous = layer["id"]
        addresses.name_layer(layer, f"layer:{name}:" + previous.split(":", 2)[2])
        if previous in inherited:
            origins[layer["id"]] = deepcopy(inherited[previous])
        layer["legend"]["visible"] = False
    result = dict(views=[child], scales=scales, guides={}, guide_order=[])
    if origins:
        result["preference_origin"] = origins
    return result


def component(study, doc, fig, raw, pending, cache):
    """Bind only the explicit new source subset, without reopening accepted measurements."""
    from .proposals import inputs

    view = deepcopy(raw)
    placement = view.pop("placement", {})
    if not isinstance(placement, dict):
        raise ValueError("Specify placement as an object.")
    if {"resolved_padding_mm", "resolved_anchor"} & placement.keys():
        raise ValueError("The planner owns resolved_anchor and resolved_padding_mm.")
    if "zoom" in view:
        return zoom_component(fig["declaration"], view, placement)
    keys = view.get("bindings") or [entry["binding_id"] for entry in view.get("layers", [])]
    if not keys or any(key not in pending for key in keys):
        raise ValueError(
            f"add_view.view.bindings {keys!r}: declare each new source with add_binding first."
            + INSET_EXAMPLE
        )
    options = {k: deepcopy(pending[k]) for k in keys}
    inputs(study, options)
    profiles = {
        k: {
            p: v
            for p, v in item.items()
            if p in {"color", "bar_fill", "legend_label", "category_label"}
        }
        for k, item in fig["sample_contract"].items()
    }
    req = dict(
        name=fig["name"],
        panel_size=fig["declaration"]["panel_size"],
        views=[view],
        bindings=options,
        samples=profiles,
    )
    from sciplot_core.rendering_contract.quantities import catalog

    name = view.get("rule_id")
    fetch = name and name not in catalog()["rules"] and name != "geometry"
    req, pens = strokes.separate(req)
    with domains.using(doc, local=fetch):
        bound, _ = view_graph.bind_views(
            declaration.normalize_panel(req, {"contract": fig["spec"]["rendering_contract"]}),
            doc,
            cache,
        )
        domains.freeze(doc, bound)
        if "domain_contracts" in bound:
            fig.setdefault("domain_contracts", {}).update(bound["domain_contracts"])
    bound["spec"]["layout"].update(width_mm=bound["fixed_width_mm"], height_mm=bound["height_mm"])
    strokes.apply(bound, pens)
    ast = declaration.bind_declaration(bound)
    for field in ("datasets", "bindings", "statistics"):
        if bound[field].keys() & fig[field].keys():
            raise ValueError(FROZEN)
        fig[field].update(bound[field])
    fig["sources"].extend(bound["sources"])
    for k, v in bound["sample_contract"].items():
        fig["sample_contract"].setdefault(k, v)
    result = ast["views"][0]
    if "parent_view" in placement:
        result["placement"] = {**placement, "kind": "inset"}
    else:
        result["placement"].update(placement)
    for key in keys:
        pending.pop(key)
    return ast


def structure(ast, fig):
    """Resolve membership and ownership after insertions and removals."""
    views = {v["id"]: v for v in ast["views"]}
    if not views or len(views) != len(ast["views"]):
        raise ValueError("Each panel needs one or more uniquely named views.")
    live = set()
    cells = []
    scales = set()
    for v in views.values():
        if not v["layers"]:
            raise ValueError("Remove the view instead of its last layer.")
        live.update(entry["dataset_id"] for entry in v["layers"])
        v["bindings"] = list(
            dict.fromkeys(view_graph.binding_key(layer["binding_id"]) for layer in v["layers"])
        )
        scales.update(a["scale_id"] for a in v["axes"].values())
        pos = v["placement"]
        if pos["kind"] == "root":
            cells.append(pos)
        elif pos["parent_view"] not in views:
            raise ValueError("Remove dependent insets before their parent.")
    if not cells:
        raise ValueError("Keep a root view.")
    keys = {view_graph.binding_key(k) for k in live}
    for k in ("datasets", "statistics", "bindings"):
        fig[k] = {
            name: value for name, value in fig[k].items() if view_graph.binding_key(name) in keys
        }
    fig["sources"] = [s for s in fig["sources"] if s["dataset_id"] in fig["datasets"]]
    ast["scales"] = [s for s in ast["scales"] if s["id"] in scales]
    ast["share_scales"] = [g for g in ast["share_scales"] if set(g["views"]) <= views.keys()]
    shared = False
    for key, guide in list(ast["guides"].items()):
        if guide.get("scope") == "figure":
            shared = True
            members = {}
            for v in views.values():
                for layer in v["layers"]:
                    if (
                        layer.get("visible", True)
                        and layer["role"] != "media"
                        and not any(m["type"] == "scalar_grid" for m in layer["marks"])
                    ):
                        members.setdefault(layer.get("sample_id"), []).append(layer["id"])
            guide["members"] = members
        elif guide.get("view_id", "")[5:] not in views:
            del ast["guides"][key]
            if key in ast["guide_order"]:
                ast["guide_order"].remove(key)
    grid = view_graph.grid_layout(
        {k: dict(v, id="view:" + k) for k, v in views.items()},
        cells,
        ast["guides"].values(),
        {},
        shared,
    )
    for k in ("row_weights", "column_weights"):
        if len(grid[k]) == len(ast["grid"][k]):
            grid[k] = ast["grid"][k]
    ast["grid"] = grid
    fig["rule_id"] = ast["views"][0]["rule_id"] if len(views) == 1 else "multi_view"


@domains.scoped("doc")
def apply(study, doc, base, edits, cache):
    """Do not mutate a stored declaration or expose provisional bindings on failure."""
    fig = deepcopy(base)
    ast = fig["declaration"]
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    pending = {}
    binding_ops = {}
    authorized = set()
    structural = False
    steps = operations(deepcopy(edits))
    # A property dictionary is simultaneous, unlike an ordered operation list.
    grouped = {}
    if isinstance(edits, dict) and not ({"target", "op"} & edits.keys()):
        placements = {}
        for i, step in enumerate(steps):
            if step["target"].startswith("view:") and isinstance(step["set"], dict):
                placements.setdefault(step["target"], {}).update(step["set"])
            if step["target"].startswith("layer:") and isinstance(step["set"], dict):
                items = grouped.setdefault(step["target"], [])
                items.extend(pen for _, pen in _pen_edits(step["set"], f"ops[{i}].set"))

        for fields in placements.values():
            _placement_keys(fields)

    def insert(raw, part):
        prefix = f"ops[{step_index}].{part}"
        nested = "views[0].layers[0]" if part == "layer" else "views[0]"
        try:
            return component(study, doc, fig, raw, pending, cache)
        except ValueError as exc:
            exc.input_field = prefix
            for issue in getattr(exc, "issues", []):
                for prop in ("field", "related_path"):
                    if prop not in issue:
                        continue
                    field = issue[prop]
                    if field.startswith(nested):
                        issue[prop] = prefix + field[len(nested) :]
                    elif field.startswith("bindings"):
                        for name, index in binding_ops.items():
                            path = at("bindings", name)
                            if field == path or field.startswith(path + "."):
                                issue[prop] = f"ops[{index}].binding" + field[len(path) :]
                                break
                    elif issue.get("binding_id") in binding_ops:
                        issue[prop] = f"ops[{binding_ops[issue['binding_id']]}].binding." + field
                    else:
                        issue[prop] = prefix + "." + field
            raise

    for step_index, op in enumerate(steps):
        action = op.get("op", "set")
        target = op.get("target", "")
        objects = addresses.catalog(ast)
        if not isinstance(target, str):
            raise ValueError(f'ops[{step_index}].target must be an address, e.g. "axis:main:x".')
        if action == "add_binding":
            if "id" not in op:
                raise ValueError(
                    f"ops[{step_index}].id is required for add_binding." + INSET_EXAMPLE
                )
            key = view_graph._id(op["id"])
            if key in pending or key in fig["bindings"]:
                raise ValueError(FROZEN)
            if "binding" not in op:
                raise ValueError(
                    f"ops[{step_index}].binding is required for add_binding." + INSET_EXAMPLE
                )
            pending[key] = op["binding"]
            binding_ops[key] = step_index
            authorized.add("binding:" + key)
        elif action == "add_view":
            if "view" not in op:
                raise ValueError(
                    f"ops[{step_index}].view is required for add_view." + INSET_EXAMPLE
                )
            new = insert(op["view"], "view")
            if "preference_origin" in new:
                ast.setdefault("preference_origin", {}).update(new["preference_origin"])
            ast["views"].extend(new["views"])
            ast["scales"].extend(new["scales"])
            ast["guides"].update(new["guides"])
            ast["guide_order"].extend(new["guide_order"])
            authorized.add("view:" + new["views"][0]["id"])
            structural = True
        elif action in ("remove_view", "remove_layer", "remove_decoration"):
            expected = action.removeprefix("remove_")
            if target not in objects or not target.startswith(expected + ":"):
                raise ValueError("Unknown removal target.")
            view = objects["view:" + target.split(":")[1]]
            items = ast["views"] if expected == "view" else view[expected + "s"]
            items.remove(objects[target])
            origins = ast.get("preference_origin", {})
            if expected == "view":
                origins.pop(view["id"], None)
                for layer in view["layers"]:
                    origins.pop(layer["id"], None)
            elif expected == "layer":
                origins.pop(target, None)
            authorized.add(target)
            structural = True
        elif action in ("add_decoration", "add_layer"):
            if target not in objects or not target.startswith("view:"):
                raise ValueError(
                    f"ops[{step_index}].target must address an existing view for {action}. "
                    'Use target="view:main" or another exact view from sciplot_panel_inspect. '
                    "For add_layer put id and binding_id inside layer."
                )
            view = objects[target]
            if action == "add_decoration":
                item = op["decoration"]
                view["decorations"].append(item)
                addresses.decorations(view)
                authorized.add(f"decoration:{view['id']}:{item['id']}")
            else:
                item = op["layer"]
                key = item["binding_id"]
                path = f"ops[{step_index}].layer"
                pens = [row[-3:] for row in strokes.mark_pens(item, path)]
                if key in pending:
                    incoming = {
                        k: v for k, v in item.items() if k not in {"set", "visible", "z_order"}
                    }
                    if view["rule_id"] != "geometry":
                        incoming.setdefault("marks", view["layers"][0]["marks"][0]["type"])
                    raw = dict(id=view["id"], rule_id=view["rule_id"], layers=[incoming])
                    part = insert(raw, "layer")
                    layer = part["views"][0]["layers"][0]
                    inherited = part.get("preference_origin", {})
                    for scale in part["scales"]:
                        dim = scale["dimension"]
                        other = next(
                            s for s in ast["scales"] if s["id"] == view["axes"][dim]["scale_id"]
                        )
                        if any(scale[k] != other[k] for k in ("quantity", "unit", "transform")):
                            raise ValueError("New layer does not match the existing axes.")
                        layer[dim + "_scale"] = other["id"]
                else:
                    layer = deepcopy(
                        next(
                            (entry for entry in view["layers"] if entry["binding_id"] == key), None
                        )
                    )
                    if layer is None:
                        raise ValueError("Supply a new binding or a binding from this view.")
                    inherited = ast.get("preference_origin", {})
                    only_keys(
                        item,
                        {
                            "binding_id",
                            "id",
                            "visible",
                            "z_order",
                            "marks",
                            "set",
                            "warning_display",
                        },
                    )
                    if "warning_display" in item:
                        layer["warning_display"] = item["warning_display"]
                    if "marks" in item:
                        # A copied binding keeps its accepted channels and mark roles.
                        kind, styles = view_graph._xy_marks(item["marks"], path + ".marks")
                        expected = [
                            m["type"] for m in layer["marks"] if m["type"] in ("line", "point")
                        ]
                        requested = ["line", "point"] if kind == "point_line" else [kind]
                        if requested != expected:
                            raise invalid_field(
                                path + ".marks",
                                "Keep the copied marks or add a new binding.",
                                kind,
                                expected,
                            )
                        view_graph._apply_marks(layer, styles, fig["spec"]["rendering_contract"])
                ident = f"layer:{view['id']}:" + view_graph._id(item.get("id", key))
                if ident in objects:
                    raise ValueError("Duplicate layer address.")
                # The compiler sorts implicit measurement slots (z == index) by
                # luminance. A local insertion must not renumber accepted neighbours.
                top = max(entry["z_order"] for entry in view["layers"]) + 1
                if top == len(view["layers"]):
                    top += 1
                if layer["id"] in inherited:
                    ast.setdefault("preference_origin", {})[ident] = deepcopy(
                        inherited[layer["id"]]
                    )
                addresses.name_layer(layer, ident)
                layer.update(
                    z_order=item.get("z_order", top),
                    visible=item.get("visible", True),
                )
                if "set" in item:
                    if pens and isinstance(item["set"], dict):
                        pens.extend(p for _, p in _pen_edits(item["set"], path + ".set"))
                    assign(
                        ast,
                        ident,
                        layer,
                        item["set"],
                        fig["spec"]["rendering_contract"],
                        path=path + ".set",
                        pens=pens or None,
                    )
                elif pens:
                    strokes.apply_layer(
                        layer,
                        pens,
                        fig["spec"]["rendering_contract"],
                        ast.setdefault("preference_origin", {}),
                    )
                view["layers"].append(layer)
                authorized.add(ident)
                structural = True
        elif action in ("set", "update_decoration"):
            if target.startswith(("binding:", "dataset:")):
                raise ValueError(FROZEN)
            if (
                target == "guide:legend"
                and target not in objects
                and isinstance(op.get("set"), dict)
                and ({"visible", "location"} & op["set"].keys())
            ):
                view = objects.get("view:main") or (
                    ast["views"][0] if len(ast["views"]) == 1 else None
                )
                if view is None:
                    raise ValueError("Specify view:<id>.legend for the desired view.")
                guide = _legend(ast, view, op["set"].get("visible", True))
                if guide is None:
                    continue
                target = guide["id"]
                objects[target] = guide
            matches = [
                k
                for k in objects
                if k == target
                or target.startswith("layer:")
                and "*" in target
                and fnmatchcase(k, target)
            ]
            if "where" in op:
                where = op["where"]
                only_keys(where, {"sample_id", "condition", "statistic_role"})
                if not where or not target.startswith("layer:"):
                    raise ValueError("Use a layer target and a nonempty where filter.")
                selected = []
                for key in matches:
                    src = sources.get(objects[key].get("dataset_id"), {})
                    facts = {**src.get("link", {}), **src}
                    if where.items() <= facts.items():
                        selected.append(key)
                if not selected:
                    raise ValueError(f"No layers match {target} and {where}.")
                matches = selected
            if not matches:
                from difflib import get_close_matches

                nearest = get_close_matches(target, objects, n=1, cutoff=0.4)
                example = nearest[0] if nearest else next(iter(objects))
                raise invalid_field(
                    f"ops[{step_index}].target",
                    f"Unknown target {target!r} in ops[{step_index}].target. Read sciplot_panel_inspect targets. "
                    f'Example {{"target":"{example}"}}',
                    target,
                    nearest or [example],
                )
            pens = grouped.get(target)
            if pens:
                grouped[target] = []
            for key in matches:
                try:
                    fields = op["set"]
                    if (
                        key.startswith("view:")
                        and isinstance(fields, dict)
                        and "condition_labels" in fields
                    ):
                        from sciplot_core.current.paper_style import label_conditions

                        view = objects[key]
                        guide = addresses.local_legend(ast, view["id"])
                        if not guide:
                            raise ValueError("condition_labels requires a local legend.")
                        authorized.update(
                            label_conditions(guide, view, sources, fields["condition_labels"])
                        )
                        authorized.add(guide["id"])
                        fields = {k: v for k, v in fields.items() if k != "condition_labels"}
                        if not fields:
                            continue
                    assign(
                        ast,
                        key,
                        objects[key],
                        fields,
                        fig["spec"]["rendering_contract"],
                        path=f"ops[{step_index}].set",
                        pens=pens,
                    )
                except ValueError as exc:
                    exc.input_target = key
                    exc.input_field = f"ops[{step_index}].set"
                    raise
                authorized.add(key)
                structural |= key.startswith("layer:") and "visible" in op["set"]
        else:
            raise ValueError("Unknown adjust operation. Use revise or replace to rebind data.")
    if pending:
        raise ValueError("Each added binding must belong to a new layer or view.")
    if structural:
        structure(ast, fig)
    spec = base["spec"]
    fig["spec"] = declaration.compile_declaration(ast, fig["datasets"], spec["rendering_contract"])
    if "resources" in spec:
        fig["spec"]["resources"] = spec["resources"]
    if "panel" in authorized and any(
        {"size", "panel_size"} & op.get("set", {}).keys()
        for op in steps
        if op.get("target") == "panel"
    ):
        panel.set_size(fig, ast["panel_size"])
    if structural:
        domains.freeze(doc, fig)
    figure.fit(fig)
    if fig == base:
        raise ValueError("No change to review.")
    fig["revision"] += 1
    return fig, authorized
