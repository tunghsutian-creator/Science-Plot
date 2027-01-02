"""Panel authoring, binding and pure, file-independent FigureSpec lowering."""

from copy import deepcopy
from typing import Any

from sciplot_core.plot_document.errors import DocumentError, at

from . import addresses
from .contracts import AXIS_INPUTS, rule_for, unit_unreported
from .prepare import COLUMNS, only_keys
from .panel import panel_size

PanelDeclaration = dict[str, Any]
PANEL_FIELDS = {"name", "panel_size", "min_width_mm", "script", "samples"}
OBSERVATIONS = {"source", "sheet", "sha256", "condition", "specimen_id", "sample_id", "value"}


def _joint(req):
    """Expand the three prepared series into ordinary grid views before binding."""
    from sciplot_core.plot_grammar.continuous import COLOR_OPTIONS, numeric

    only_keys(req, PANEL_FIELDS | {"joint_plot"})
    parts = req.pop("joint_plot")
    only_keys(parts, {"main", "top", "right", "marginal_ratio", "gap_mm"})
    ratio = parts.get("marginal_ratio", 0.24)
    gap = parts.get("gap_mm", 1.4)
    if not numeric(ratio) or not 0 < ratio < 1 or not numeric(gap) or gap < 0:
        raise ValueError("Choose a marginal_ratio between zero and one and a nonnegative gap_mm.")
    if "min_width_mm" not in req:
        req.setdefault("panel_size", "90x85")
    bindings = req["bindings"] = {}
    views = req["views"] = []
    for key, row, column in (("main", 1, 0), ("top", 0, 0), ("right", 1, 1)):
        part = parts.get(key)
        if not isinstance(part, dict) or not {"source", "x", "y"} <= part.keys():
            raise ValueError(f"Bind source, x and y for the {key} view.")
        main = key == "main"
        kind = part.pop("marks", "point" if main else "line")
        if kind not in (("point", "line") if main else ("bar", "line")):
            raise ValueError(
                "Use points or lines for the main view and lines or bars for the margins. "
                "For filled lines use marks='line' with area_fill=true."
            )
        channels = ("x", "y", "color") if main else ("x", "y")
        raw = bindings[key] = {
            k: part.pop(k)
            for k in (
                "source",
                "sheet",
                "sha256",
                "label",
                "derived",
                "x_unit",
                "y_unit",
                "x_quantity",
                "y_quantity",
                "sample_id",
                "specimen_id",
            )
            if k in part
        }
        raw["columns"] = {k: part.pop(k) for k in channels if k in part}
        mark = dict(type=kind)
        if kind == "bar":
            raw["bin_centers"] = True
        elif "style" in part:
            mark["style"] = part.pop("style")
        if kind == "line":
            for prop in ("area_fill", "interpolation"):
                if prop in part:
                    mark[prop] = part.pop(prop)
            if not main and mark.get("area_fill") is True:
                mark["area_fill"] = dict(baseline=0)
        view = dict(
            id=key,
            rule_id="geometry",
            placement=dict(row=row, column=column),
            layers=[dict(binding_id=key, marks=[mark])],
        )
        views.append(view)
        if main:
            legend = part.pop("legend", False)
            if type(legend) is not bool:
                raise ValueError("Use a boolean main legend.")
            if legend:
                sid = raw.setdefault("sample_id", raw.get("label", "main"))
                req.setdefault("samples", {}).setdefault(
                    sid, dict(legend_label=raw.get("label", sid))
                )
                req["shared_legend"] = dict(cell=dict(row=0, column=1))
            only_keys(part, COLOR_OPTIONS | {"x_label", "y_label", "ticks", "panel_label"})
        else:
            if "shared_legend" in req:
                raw.setdefault("sample_id", bindings["main"]["sample_id"])
            raw["zero_y"] = True
            dim = "x" if key == "top" else "y"
            view["axes"] = {
                dim: dict(ticks_visible=False, tick_labels_visible=False, label_visible=False)
            }
            if key == "right":
                view["orientation"] = "vertical"
            only_keys(part, {"x_label", "y_label", "ticks"})
        view.update(part)
    req["grid"] = dict(
        row_weights=[ratio, 1],
        column_weights=[1, ratio],
        gap_x_mm=gap,
        gap_y_mm=gap,
        weight_basis="plot",
    )
    req["share_scales"] = [
        dict(axis="x", views=["main", "top"], align=True),
        dict(axis="y", views=["main", "right"], align=True),
    ]


def _merge_channels(raw, mapping, target, location, *, origins=None):
    """Merge declared selectors only. Never choose one of two conflicting measurements."""
    from .contracts import invalid_field

    if not isinstance(mapping, dict):
        raise invalid_field(
            location, "Use named channel mappings.", type(mapping).__name__, "object"
        )
    issues = []
    for key, value in mapping.items():
        field = at(location, key)
        if key not in COLUMNS or key in {"binding_id", "source", "sheet", "sha256", "series_role"}:
            raise invalid_field(field, "Use measured column roles in mappings.", key, ["x", "y"])
        if key in raw and (type(value) is not type(raw[key]) or value != raw[key]):
            issues.append(
                dict(
                    code="conflicting_fields",
                    field=field,
                    related_path=(origins or {}).get(key, at(target, key)),
                    actual=value,
                    expected=raw[key],
                    message=f"Conflicting {key} selectors. Choose one column.",
                )
            )
        else:
            if key not in raw and origins is not None:
                origins[key] = field
            raw[key] = value
    if issues:
        raise DocumentError("invalid_request", issues[0]["message"], issues=issues)


def direct_mappings(req):
    """Resolve shorthand before planning checks for missing columns."""
    if "views" in req or "schema_version" in req:
        return req
    series = req.get("series")
    if "mappings" not in req and not (
        isinstance(series, list)
        and any(isinstance(entry, dict) and "mappings" in entry for entry in series)
    ):
        return req
    req = deepcopy(req)

    def merge(entry, prefix):
        if isinstance(entry, dict) and "mappings" in entry:
            _merge_channels(entry, entry.pop("mappings"), prefix, at(prefix, "mappings"))

    merge(req, "")
    if isinstance(series, list):
        for i, entry in enumerate(req["series"]):
            merge(entry, f"series[{i}]")
    return req


def _layer_channels(req):
    """Resolve each use independently. One binding cannot select two sets of rows/columns."""
    from .contracts import invalid_field

    bindings = req["bindings"]
    paths = {}
    for key, raw in bindings.items():
        if "mappings" in raw:
            root = at("bindings", key)
            _merge_channels(
                raw,
                raw.pop("mappings"),
                root,
                root + ".mappings",
                origins=paths.setdefault(key, {}),
            )
    uses = {}
    geometric = set()
    for i, view in enumerate(req["views"]):
        geometry = view.get("rule_id", "geometry") == "geometry"
        if "layers" not in view:
            for j, key in enumerate(view.get("bindings", [])):
                if isinstance(key, str):
                    uses.setdefault(key, []).append((None, f"views[{i}].bindings[{j}]"))
            continue
        for j, entry in enumerate(view["layers"]):
            key = entry["binding_id"]
            here = f"views[{i}].layers[{j}]"
            mapping = entry.get("mappings", {})
            for channel in ("cycle", "branch"):
                if channel in mapping:
                    if channel + "_id" in mapping:
                        raise invalid_field(
                            here + ".mappings." + channel,
                            f"Declare {channel} only once.",
                            channel,
                            channel + "_id",
                            related_path=here + ".mappings." + channel + "_id",
                        )
                    mapping[channel + "_id"] = mapping.pop(channel)
            # Coordinate systems own their mapping vocabulary (e.g. spoke/value).
            # A specialist rule on that view does not turn it into an x/y selector.
            if (geometry or view.get("coordinate")) and "marks" in entry:
                if isinstance(entry["marks"], (str, dict)):
                    entry["marks"] = [entry["marks"]]
                if entry["marks"] == ["point_line"]:
                    entry["marks"] = ["line", "point"]
                if (
                    not view.get("coordinate")
                    and all(
                        (m.get("type") if isinstance(m, dict) else m) in ("line", "point")
                        for m in entry["marks"]
                    )
                    and bindings[key].keys() & {"x", "y"}
                ):
                    raw = bindings[key]
                    columns = dict(raw.get("columns", {}))
                    root = at("bindings", key)
                    _merge_channels(
                        columns,
                        {k: raw[k] for k in ("x", "y") if k in raw},
                        root + ".columns",
                        root,
                    )
                    _merge_channels(columns, mapping, root, here + ".mappings")
                    entry["mappings"] = columns
                    geometric.add(key)
                continue
            uses.setdefault(key, []).append((entry, here))

    for key in geometric:
        if key in uses:
            raise invalid_field(
                at("bindings", key),
                "Use distinct binding IDs for different measurement rules.",
                key,
                "one rule per ID",
            )
        for dim in "xy":
            bindings[key].pop(dim, None)
    for key, entries in uses.items():
        if not any(entry and "mappings" in entry for entry, _ in entries):
            continue
        root = at("bindings", key)
        raw = bindings[key]
        selectors = dict(raw)
        origins = paths.get(key, {})
        for entry, here in entries:
            if entry is not None:
                _merge_channels(
                    selectors, entry.get("mappings", {}), root, here + ".mappings", origins=origins
                )
        for entry, here in entries:
            mapping = entry.pop("mappings", {}) if entry is not None else {}
            for channel in selectors:
                if channel not in raw and channel not in mapping:
                    raise invalid_field(
                        here,
                        "Put shared columns on the binding or use distinct binding IDs.",
                        key,
                        "one selection per ID",
                        related_path=origins[channel],
                    )
        bindings[key] = selectors


def _statistics(req):
    """Split shorthand once. The same binding adapter handles explicit views."""
    from .prepare import STAT_FIELDS, binding_object

    binding_object(req)
    key = req.pop("binding_id", "observations")
    fields = STAT_FIELDS | OBSERVATIONS | {"density", "x", "y"}
    raw = {k: req.pop(k) for k in fields if k in req}
    top = {k: req.pop(k) for k in PANEL_FIELDS if k in req}
    req.setdefault("rule_id", "categorical")
    return dict(top, bindings={key: raw}, views=[dict(req, id="main", bindings=[key])])


def _view_inputs(view, bindings, cache):
    """Store measurement facts once per source. Display choices stay local to a view."""
    from .prepare import statistical_request

    fields = {k: view.pop(k) for k in AXIS_INPUTS if k in view}
    for key in view.get("bindings", []):
        if key not in bindings:
            continue
        raw = bindings[key]
        if (
            view.get("rule_id") == "categorical"
            and len(view["bindings"]) == 1
            and not view.get("implicit_series")
            and "source" in raw
            and not raw.keys() & {"summary", "replicates"}
            and statistical_request({**raw, **view}, cache)
        ):
            columns = {k: raw.pop(k) for k in OBSERVATIONS if k in raw}
            for axis, role in (("x", "sample_id"), ("y", "value")):
                if axis in raw:
                    value = raw.pop(axis)
                    if columns.setdefault(role, value) != value:
                        raise ValueError(f"Conflicting {axis} and {role} for binding {key}.")
            raw["replicates"] = columns
        for attr, value in fields.items():
            if attr in raw and raw[attr] != value:
                raise ValueError(f"Conflicting {attr} for binding {key}.")
            raw[attr] = value
        if raw.keys() & {"replicates", "summary"}:
            if "order" in view and len(view["bindings"]) == 1:
                order = view.pop("order")
                if raw.setdefault("order", order) != order:
                    raise ValueError(f"Conflicting sample orders for binding {key}.")
            # Only the response is measured in a categorical statistics binding.
            unit_unreported(raw, "x")
            unit_unreported(raw, "y")
            for attr in AXIS_INPUTS - {"unit_unreported"}:
                if attr not in raw:
                    continue
                value = raw.pop(attr)
                if attr.startswith("y_"):
                    target = attr[2:]
                    if raw.setdefault(target, value) != value:
                        raise ValueError(f"Conflicting {target} for binding {key}.")
        elif "x_replicates" in raw and "unit_unreported" in raw:
            raw["y_unit_unreported"] = unit_unreported(raw, "y")
            del raw["unit_unreported"]


def check_views(views, bindings):
    """Collect independent declaration errors before expanding any layer."""
    issues = []

    def invalid(field, actual, expected, repair, **context):
        issues.append(
            dict(
                field=field,
                actual=actual,
                expected=expected,
                repair=repair,
                message=repair,
                **context,
            )
        )

    for i, view in enumerate(views):
        prefix = f"views[{i}]"
        if not isinstance(view, dict):
            invalid(prefix, type(view).__name__, "object", "Supply a view object.")
            continue
        for j, item in enumerate(view.get("decorations") or []):
            if (
                isinstance(item, dict)
                and "type" not in item
                and item.get("kind") not in ("region", "span")
            ):
                field = f"{prefix}.decorations[{j}]"
                identified = item.get("kind") == "annotation"
                expected = {"type": "annotation"} if identified else "type"
                if (
                    identified
                    and "at" not in item
                    and all(type(item.get(k)) in (int, float) for k in ("x", "y"))
                ):
                    expected["at"] = [item["x"], item["y"]]
                invalid(
                    field,
                    list(item),
                    expected,
                    "Use type instead of kind. Supply annotation coordinates as at=[x,y]."
                    if identified
                    else 'Set decorations[].type, e.g. "bracket" with x1, x2, y and text, or "peak_callout" with x, y and text.',
                )
        if "axes" in view and "axis_layout" in view and view["axes"] != view["axis_layout"]:
            invalid(
                prefix + ".axis_layout",
                "conflicting axes",
                "one axis definition",
                "Resolve the conflict and supply axes or axis_layout once.",
                code="conflicting_fields",
                related_path=prefix + ".axes",
            )
        if not isinstance(view.get("id"), str) or not view["id"]:
            invalid(
                prefix + ".id", view.get("id"), "short identifier", "Give the view a distinct id."
            )
        if "layers" not in view:
            if "bindings" in view and not isinstance(view["bindings"], list):
                invalid(
                    prefix + ".bindings",
                    type(view["bindings"]).__name__,
                    "array",
                    "Reference binding IDs with a list.",
                )
            if "bindings" not in view and "zoom" not in view and view.get("kind") != "media_view":
                invalid(
                    prefix + ".bindings", None, list(bindings), "Declare view bindings explicitly."
                )
            continue
        if "bindings" in view or not isinstance(view["layers"], list):
            invalid(
                prefix + ".layers",
                "bindings and layers" if "bindings" in view else type(view["layers"]).__name__,
                "array of layers",
                "Declare either layers or a list of binding IDs.",
                **({"related_path": prefix + ".bindings"} if "bindings" in view else {}),
            )
            continue
        for j, layer in enumerate(view["layers"]):
            location = f"{prefix}.layers[{j}]"
            key = layer.get("binding_id") if isinstance(layer, dict) else None
            if not isinstance(key, str) or key not in bindings:
                invalid(
                    location + ".binding_id",
                    key,
                    list(bindings),
                    "Select a declared binding_id for each layer.",
                )
            if not isinstance(layer, dict):
                continue
            if "style" in layer:
                invalid(
                    location + ".style",
                    "layer style",
                    "marks[].style",
                    'Place style inside each marks item, e.g. {"type":"line","style":{"line_color":"#334455"}}.',
                )
            if "mappings" in layer and not isinstance(layer["mappings"], dict):
                invalid(
                    location + ".mappings",
                    type(layer["mappings"]).__name__,
                    "object",
                    "Use named channel mappings.",
                )
    if issues:
        raise DocumentError("invalid_request", issues[0]["message"], issues=issues)


def normalize_panel(raw_req, paper_context, preferences=None, *, cache=None) -> PanelDeclaration:
    """Desugar to a nonempty graph. Input dictionaries and paper policy stay immutable."""
    from .composite import desugar_composite
    from .linked import expand, profiles, register
    from .link_options import normalize_legend
    from .tables import Table

    from .coupled_axes import DUAL_Y

    from sciplot_core.plot_grammar.stacked_bars import expand_columns

    from .categories import normalize

    from .prepare import named_bindings, statistical_request

    named_bindings(raw_req.get("bindings", {}))
    contract = paper_context.get("contract")
    req = expand_columns(deepcopy(direct_mappings(raw_req)))
    if statistical_request(req, cache):
        req = _statistics(req)
    from sciplot_core.rendering_contract.registry import unified

    if contract and unified(contract) and "schema_version" not in req:
        from .samples import normalize_request

        normalize_request(req)
    if isinstance(req.get("facet"), dict) or req.keys() & {"facet_grid", "facet_wrap"}:
        from .facets import expand as expand_facets

        expand_facets(req, {} if cache is None else cache)

    def drawings():
        yield req
        if isinstance(req.get("views"), list):
            yield from (v for v in req["views"] if isinstance(v, dict))

    def requested(*names):
        return "schema_version" not in req and any(v.get("rule_id") in names for v in drawings())

    for item in drawings():
        if item.get("rule_id") == "waterfall":
            item.update(rule_id="ordinary_xy")
            item.setdefault("waterfall", {})
        if "waterfall" in item and "layers" not in item:
            item.setdefault("marks", "line")
        if "axis_breaks" in item:
            if "axis_break" in item:
                raise ValueError("Declare axis_break or axis_breaks once.")
            breaks = item.pop("axis_breaks")
            if (
                not isinstance(breaks, list)
                or len(breaks) != 2
                or not all(isinstance(b, dict) for b in breaks)
                or {b.get("axis") for b in breaks} != {"x", "y"}
            ):
                raise ValueError(
                    "For axis_breaks declare one x and one y break. "
                    'For one axis use axis_break={"axis":"y","ranges":[[10,35]]}.'
                )
            item["axis_break"] = dict(axes=sorted(breaks, key=lambda b: b["axis"]))
    if "mirror" in req:
        from .mirror import expand as expand_mirror

        expand_mirror(req)
    if "joint_plot" in req:
        _joint(req)
    if requested("alluvial", "alluvial_flow", "parallel_coordinates"):
        from .record_plot import normalize as normalize_records

        normalize_records(req)
    if requested("matrix_plot"):
        from .matrix_plot import normalize as normalize_matrix

        normalize_matrix(req, {} if cache is None else cache)
    if "raincloud" in req or req.get("views"):
        from .raincloud import normalize as distributions

        req = distributions(req)
    if requested("energy_pathway"):
        from .pathway import normalize as normalize_pathway

        normalize_pathway(req, {} if cache is None else cache, contract)
    if "schema_version" not in req:
        from . import rose

        if any(rose.requested(v) for v in drawings()):
            rose.normalize(req, contract)
    req = normalize(req)
    from .continuous import normalize_fields

    normalize_fields(req)
    from .spatial import spatial

    if "schema_version" not in req and any(spatial(v) for v in drawings()):
        from .spatial import normalize as normalize_spatial

        normalize_spatial(req, contract)
    for item in drawings():
        if "y_right" in item or any(
            isinstance(item.get(key), dict) and item[key].keys() & {"right", "y_right"}
            for key in ("axes", "axis_layout", "limits", "ticks")
        ):
            raise ValueError(DUAL_Y)
    if req.get("schema_version") == 4:
        if not req.get("views"):
            raise ValueError("Supply one or more views.")
        return req
    normalize_legend(req)
    if "table" in req or "groups" in req:
        cache = {}
        tables = paper_context["tables"]
        if not all(
            isinstance(item, dict) and isinstance(item.get("source"), Table)
            for item in tables.values()
        ):
            tables = register(dict(paper={}, figures=[]), tables, cache)
        else:
            tables = {name: dict(item) for name, item in tables.items()}
        styles = profiles(paper_context, tables, cache)
        req, links = expand(req, tables, styles, cache)
        # Keep the checked table identity, never embed file handles or absolute paths.
        for item, link in zip(req["series"], links, strict=True):
            item.pop("source")
            item["table"] = link["table"]
        paper_context = dict(paper_context, links=links)
    if req.get("rule_id") == "composite_plot":
        req = desugar_composite(req)
    if "views" not in req:
        name, rule = rule_for(req.get("rule_id"))
        if "bindings" in req:
            raise ValueError("Declare views for named bindings.")
        opts = {k: v for k, v in req.items() if k not in COLUMNS | PANEL_FIELDS | {"series"}}
        defaults = {k: v for k, v in req.items() if k in COLUMNS}
        items = req.get("series", [{}])
        if not isinstance(items, list) or not items:
            raise ValueError("Supply at least one series.")
        bindings = {}
        for i, entry in enumerate(items):
            only_keys(
                entry,
                COLUMNS
                | ({"table"} if paper_context.get("links") or name == "categorical" else set()),
            )
            raw = {**defaults, **entry}
            key = raw.pop("binding_id", f"source:{i}")
            if key in bindings:
                raise ValueError("Duplicate binding ID.")
            bindings[key] = raw
        view = dict(id="main", bindings=list(bindings), **opts)
        view.setdefault("rule_id", name)
        if paper_context.get("links"):
            view["links"] = paper_context["links"]
        if "series" not in req:
            view["implicit_series"] = True
        direct = "waterfall" in req and unified(contract)
        view.setdefault(
            "legend",
            len(bindings) > 1 and not direct and not req.get("stack", rule.get("stack", False)),
        )
        req = {k: v for k, v in req.items() if k in PANEL_FIELDS}
        req.setdefault("name", name)
        if name == "performance_radar":
            req.setdefault("panel_size", "120x55")
        req.update(bindings=bindings, views=[view])
    if not isinstance(req.get("views"), list) or not req["views"]:
        raise ValueError("Supply one or more views.")
    req.setdefault("name", "Figure")
    req.setdefault("bindings", {})
    req.setdefault("samples", {})
    req.setdefault("share_scales", [])
    guides = req.setdefault("guides", {})
    if "shared_legend" in req:
        guides["legend"] = req.pop("shared_legend")
    from sciplot_core.plot_grammar.sticks import expand_tracks

    expand_tracks(req)
    check_views(req["views"], req["bindings"])
    _layer_channels(req)
    row = 0
    for view in req["views"]:
        normalize_legend(view)
        rule = (
            rule_for(view["rule_id"])[1]
            if view.get("rule_id") and view["rule_id"] not in ("geometry", "media")
            else {}
        )
        if isinstance(view.get("stack_bars"), dict) and view["stack_bars"].get("enabled", True):
            view.setdefault("legend", True)
        for field in ("aspect", "trajectory"):
            if field in rule:
                view.setdefault(field, rule[field])
        for entry in view.get("layers", []):
            marks = entry.get("marks", [])
            for mark in marks if isinstance(marks, list) else [marks]:
                if isinstance(mark, dict) and mark.get("type") == "point":
                    for field in ("point_labels", "label_offsets"):
                        if field in mark:
                            if field in entry:
                                raise ValueError(f"Declare {field} only once.")
                            entry[field] = mark.pop(field)
        pos = view.setdefault("placement", {})
        if "parent_view" not in pos:
            pos.setdefault("kind", "root")
            pos.setdefault("column", 0)
            pos.setdefault("row", row)
            row += 1
        else:
            pos.setdefault("kind", "inset")
        view.setdefault("axes", view.pop("axis_layout", {}))
        view.setdefault("decorations", [])
        for item in view["decorations"]:
            if item.get("type", item.get("kind")) not in ("region", "span"):
                continue
            if "type" in item and "kind" in item:
                raise ValueError("Supply a region type only once.")
            item.pop("kind", None)
            item["type"] = "region"
            for dim in ("x", "y"):
                if dim in item:
                    if "axis" in item or "range" in item:
                        raise ValueError("Supply one region axis and range.")
                    item.update(axis=dim, range=item.pop(dim))
            if "low" in item and "high" in item and "range" not in item:
                item["range"] = [item.pop("low"), item.pop("high")]
        addresses.decorations(view)
        if "layers" in view:
            view["bindings"] = [entry["binding_id"] for entry in view["layers"]]
        elif "bindings" in view:
            rule = rule_for(view.get("rule_id"))[1] if view.get("rule_id") else {}
            kind = view.get("marks", rule.get("marks", "line"))
            kinds = (
                ["line", "point"]
                if kind == "point_line"
                else kind
                if isinstance(kind, list)
                else [kind]
            )
            view["layers"] = [
                dict(
                    id=k,
                    binding_id=k,
                    role="data",
                    marks=[
                        deepcopy(t) if isinstance(t, dict) else dict(type=t, style={})
                        for t in kinds
                    ],
                )
                for k in view["bindings"]
            ]
        if "bindings" in view and "coordinate" not in view:
            _view_inputs(view, req["bindings"], cache)
    req["schema_version"] = 4
    return req


def bind_declaration(fig, definition=None):
    """Materialize validated rule defaults and measurement policies, never source files."""
    from .view_graph import binding_key
    from .intervals import ROLES

    spec = fig["spec"]
    initial = definition or fig.get("declaration", {})
    bindings = {}
    for k, meta in fig["bindings"].items():
        source = next(src for src in fig["sources"] if binding_key(src["binding_id"]) == k)
        inputs = deepcopy(meta["input"])
        if "replicates" in inputs and "summary" not in inputs:
            if "paper_table" in source:
                inputs["replicates"]["table"] = source["paper_table"]
            else:
                inputs["replicates"]["source"] = source.get("relative_path", source["file"])
        elif "summary" in inputs or "x_summary" in inputs:
            for role in (
                ROLES if "x_summary" in inputs else inputs.keys() & {"summary", "replicates"}
            ):
                src = next(
                    s
                    for s in fig["sources"]
                    if binding_key(s["binding_id"]) == k and s.get("statistic_role") == role
                )
                if "paper_table" in src:
                    inputs[role]["table"] = src["paper_table"]
                else:
                    inputs[role]["source"] = src.get("relative_path", src["file"])
        elif source.get("link"):
            inputs["table"] = source["link"]["table"]
        elif source.get("paper_table"):
            inputs["table"] = source["paper_table"]
        else:
            inputs["source"] = source.get("relative_path", source["file"])
        for key in ("sample_id", "specimen_id"):
            if (
                key in source
                and "category_slot" not in source
                and not inputs.keys() & {"summary", "replicates", "x_summary"}
            ):
                inputs[key] = source[key]
        bindings[k] = inputs
    views = []
    cells = {cell["view_id"]: cell for cell in spec["composition"]["cells"]}
    scales = {s["id"]: s for s in spec["scales"]}
    for v in deepcopy(spec["views"]):
        key = v["id"]
        v["id"] = key.removeprefix("view:")
        if key in cells:
            v["placement"] = dict(
                kind="root", **{k: x for k, x in cells[key].items() if k != "view_id"}
            )
        else:
            p = v["placement"]
            p["kind"] = "inset"
            p["parent_view"] = p["parent_view"].removeprefix("view:")
        v["bindings"] = list(
            dict.fromkeys(binding_key(layer["binding_id"]) for layer in v["layers"])
        )
        v["axes"] = {
            ("top" if a["side"] == "top" else scales[a["scale_id"]]["dimension"]): a
            for a in v["axes"]
        }
        v.setdefault("decorations", [])
        addresses.decorations(v)
        views.append(v)
    result = dict(
        schema_version=4,
        name=fig["name"],
        panel_size=panel_size(fig),
        bindings=bindings,
        samples=deepcopy(fig["sample_contract"]),
        views=views,
        share_scales=deepcopy(initial.get("share_scales", [])),
        guide_order=[g["id"].removeprefix("guide:") for g in spec["guides"]],
        guides={g["id"].removeprefix("guide:"): deepcopy(g) for g in spec["guides"]},
        grid={k: deepcopy(v) for k, v in spec["composition"].items() if k != "cells"},
        scales=deepcopy(spec["scales"]),
        layout=deepcopy(spec["layout"]),
        theme=deepcopy(spec["theme"]),
    )
    if "axis_layout_policy" in spec:
        result["axis_layout_policy"] = spec["axis_layout_policy"]
    if "preference_origin" in initial:
        result["preference_origin"] = deepcopy(initial["preference_origin"])
    if "journal" in spec:
        result["journal"] = spec["journal"]
    for view in views:
        for field in color_fields(view):
            key = "colorbar-" + view["id"]
            result["guides"][key] = dict(
                id="guide:" + key,
                type="colorbar",
                view_id="view:" + view["id"],
                visible=field.pop("colorbar_visible", True),
                location=field.pop("colorbar_location", "right"),
            )
    addresses.catalog(result)
    return result


def color_fields(view):
    if "continuous" in view:
        yield view["continuous"]
    if "contour" in view:
        yield view["contour"]
    for layer in view["layers"]:
        for mark in layer["marks"]:
            if mark["type"] == "scalar_grid":
                yield mark


def compile_declaration(declaration: PanelDeclaration, frozen_datasets, contract):
    """Lower a bound AST into a fresh FigureSpec. No mutable aliases or table I/O."""
    from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V3
    from sciplot_core.rendering_contract.registry import contract_binding, COMPOSITION_CONTRACT_ID
    from .panel import canvas_dimensions

    ast = deepcopy(declaration)
    if ast.get("schema_version") != 4 or not ast.get("views"):
        raise ValueError("Expected a nonempty PanelDeclaration v4.")
    views = ast["views"]
    cells = []
    for view in views:
        for field in color_fields(view):
            guide = ast["guides"]["colorbar-" + view["id"]]
            if not guide["visible"]:
                field["colorbar_visible"] = False
            if guide["location"] != "right":
                if field is view.get("contour"):
                    raise ValueError("A continuous contour key occupies the full right edge.")
                field["colorbar_location"] = guide["location"]
        view["id"] = "view:" + view["id"]
        view.pop("bindings")
        view["axes"] = list(view["axes"].values())
        placement = view["placement"]
        if placement.pop("kind") == "root":
            cells.append(dict(view_id=view["id"], **view.pop("placement")))
        else:
            placement["parent_view"] = "view:" + placement["parent_view"]
        if not view["decorations"]:
            view.pop("decorations")
        for layer in view["layers"]:
            if layer["dataset_id"] not in frozen_datasets:
                raise ValueError("Missing frozen dataset.")
    width, height = canvas_dimensions(ast["panel_size"], contract)
    return dict(
        kind="sciplot_figure_spec",
        schema_version=4,
        id="figure:main",
        rendering_contract=deepcopy(contract),
        domain_semantics=CURRENT_VIEW_V3,
        views=views,
        scales=ast["scales"],
        guides=[ast["guides"][k] for k in ast["guide_order"]],
        composition=dict(ast["grid"], cells=cells),
        composition_policy=contract_binding(COMPOSITION_CONTRACT_ID),
        annotations=[],
        layout=dict(ast["layout"], width_mm=width, height_mm=height),
        theme=ast["theme"],
        **({"journal": ast["journal"]} if "journal" in ast else {}),
        publication_spacing=True,
        axis_layout_policy=ast.get("axis_layout_policy", "decorated_secondary_sides_v1"),
    )


def refresh(fig, definition=None):
    ast = bind_declaration(fig, definition)
    spec = compile_declaration(ast, fig["datasets"], fig["spec"]["rendering_contract"])
    if "resources" in fig["spec"]:
        spec["resources"] = fig["spec"]["resources"]
    fig.update(declaration=ast, spec=spec)


def validate_declaration(fig):
    ast = fig["declaration"]
    if (
        not isinstance(ast, dict)
        or ast.get("schema_version") != 4
        or not ast.get("views")
        or ast["name"] != fig["name"]
        or ast["bindings"].keys() != fig["bindings"].keys()
    ):
        raise ValueError("Invalid panel declaration.")
