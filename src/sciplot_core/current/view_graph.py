"""Normalize public view declarations into one bound FigureSpec, before layout."""

from sciplot_core.rendering_contract.registry import unified
from sciplot_core.rendering_contract import domains
from copy import deepcopy
from itertools import combinations
from math import dist
from pathlib import Path
import re
from uuid import uuid4

from sciplot_core.plot_grammar.authoring import view_legend
from sciplot_core.plot_grammar.views import bound_layers, sole_view
from sciplot_core.rendering_contract import contract_value
from .paper_style import apply_profile, assign_roles, panel_owns
from sciplot_core.rendering_contract.registry import contract_binding, COMPOSITION_CONTRACT_ID
from . import authoring, themes, addresses
from .panel import set_size, set_presentation
from .contracts import invalid_field
from .prepare import only_keys, archive_script, COLUMNS, STROKE_FIELDS
from . import intervals
from .statistical_binding import statistical_view, bound_box, check_stats

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,30}")
STATISTICAL_EXAMPLE = (
    ' Example adjust ops [{"op":"add_binding","id":"s","binding":{'
    '"summary":{"source":"prepared/wide.csv","sample_id":0,"mean":1,"sd":2,"n":3},'
    '"replicates":{"source":"prepared/raw.csv","sample_id":0,"specimen_id":1,"value":2}}},'
    '{"op":"add_view","view":{"id":"inset","rule_id":"categorical","bindings":["s"],'
    '"projection":{"bar":true,"errorbar":true},'
    '"placement":{"parent_view":"main","anchor":"auto"}}}]'
)


def _id(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError("Give every view and input a distinct short identifier.")
    return value


def _contract(req, doc, binding):
    profiles = themes.profiles(doc.get("paper", {}).get("samples", {}), binding)
    provided = req.get("samples", {})
    if not isinstance(provided, dict):
        raise invalid_field(
            "samples",
            "Use a named records table for an ordered samples list. Direct bindings take a map of sample styles.",
            type(provided).__name__,
            "sample style object",
        )
    result = {}
    palette = contract_value("palette.colors", binding)
    for index, key in enumerate(dict.fromkeys([*profiles, *provided])):
        profile = profiles.get(key, {})
        item = provided.get(key, {})
        only_keys(item, {"legend_label", "category_label", "color", "bar_fill", "marker"})
        if "marker" in item:
            from sciplot_core.plot_grammar.styles import POINT_MARKERS, normalize_marker

            marker = normalize_marker(item["marker"])
            if marker not in POINT_MARKERS:
                raise ValueError("Use a registered point marker: " + ", ".join(POINT_MARKERS) + ".")
            profile = dict(profile, marker=marker)
        color = item.get("color", profile.get("color", palette[index % len(palette)]))
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            raise ValueError(f"Declare a color for sample {key}.")
        label = profile.get("label", key)
        fill = item.get("bar_fill", profile.get("appearance", {}).get("bar_fill"))
        if (
            not isinstance(key, str)
            or not key.strip()
            or key.strip() != key
            or any(
                not isinstance(item.get(k, label), str) or not item.get(k, label).strip()
                for k in ("legend_label", "category_label")
            )
        ):
            raise ValueError("Use nonempty sample IDs and display labels.")
        if fill and not re.fullmatch(r"#[0-9A-Fa-f]{6}", fill):
            raise ValueError("Expected a hexadecimal bar fill.")
        result[key] = dict(
            **({"marker": profile["marker"]} if "marker" in profile else {}),
            color=color.lower(),
            legend_label=item.get("legend_label", label),
            category_label=item.get("category_label", label),
            origin="figure.samples"
            if "color" in item
            else "paper.samples"
            if "color" in profile
            else "palette.colors",
            **({"bar_fill": fill.lower()} if fill else {}),
        )
    return result


def _source_options(raw, profiles, cache, contract):
    if "facet_filter" in raw:
        from .facets import selected

        raw = selected(raw, cache)
    only_keys(raw, COLUMNS | {"derived"})
    result = {k: v for k, v in raw.items() if k in COLUMNS}
    if unified(contract) and raw.get("sample_id") and raw.get("series_role", "data") == "data":
        label = profiles.get(raw["sample_id"], {}).get("legend_label", raw["sample_id"])
        if "condition" in raw:
            label = f"{label} {raw['condition']}"
            if "specimen_id" in raw:
                label += " #" + str(raw["specimen_id"]).lstrip("#")
            result.setdefault("label", label)
        else:
            result.setdefault("label", raw.get("specimen_id", label))
    elif raw.get("sample_id") in profiles and "series_role" not in raw:
        result["label"] = raw.get("specimen_id", profiles[raw["sample_id"]]["legend_label"])
    return result


def configure_labels(layer, src, cols, options):
    point = next((m for m in layer["marks"] if m["type"] == "point"), None)
    if point is None:
        if options.keys() & {"point_labels", "label_offsets", "marker"}:
            raise ValueError("Use point labels and markers on a point layer.")
        return
    if "marker" in options:
        from sciplot_core.plot_grammar.styles import normalize_marker

        point["style"]["marker"] = normalize_marker(options["marker"])
    if "text" not in cols and not options.keys() & {"point_labels", "label_offsets"}:
        return
    settings = options.get("point_labels", {})
    only_keys(settings, {"mode", "font_size_pt"})
    channel = next((k for k in ("text", "reference") if k in cols), None)
    labels = (
        [src["dictionaries"][channel][i] for i in cols[channel]["values"]]
        if channel
        else [layer["label"]] * len(cols["x"]["values"])
    )
    layer["point_labels"] = dict(mode="auto", font_size_pt=6.0, labels=labels) | settings
    if "label_offsets" in options:
        layer["label_offsets"] = options["label_offsets"]


def _window(scales, windows):
    from math import isfinite

    if not isinstance(windows, dict):
        raise ValueError("Supply limits as an object keyed by x or y.")
    for dim, limits in windows.items():
        if (
            dim not in ("x", "y")
            or not isinstance(limits, list)
            or len(limits) != 2
            or any(type(v) not in (int, float) or not isfinite(v) for v in limits)
            or not limits[0] < limits[1]
        ):
            raise ValueError("Specify increasing x or y limits.")
        scale = next((s for s in scales if s["dimension"] == dim), None)
        if scale is None:
            raise ValueError(f"No {dim} scale to set limits on.")
        if scale.get("transform") == "log" and limits[0] <= 0:
            raise ValueError(f"Specify positive {dim} limits on a logarithmic axis.")
        scale["domain_rule"] = {
            k: dict(mode="fixed", value=v)
            for k, v in zip(("minimum", "maximum"), limits, strict=True)
        }
        scale["domain"] = limits


def _display_axes(view, scales, options):
    """Apply tick selections after the category slots and physical axes have been resolved."""
    selected = options.get("ticks", {})
    only_keys(selected, {"x", "y"})
    for scale in scales:
        dim = scale["dimension"]
        if dim == "y" and scale["transform"] == "log":
            # Zero cannot serve as a display baseline on a log axis.
            for layer in view["layers"]:
                for mark in layer["marks"]:
                    if mark["type"] == "bar" and not mark.get("span") and mark["baseline"] == 0:
                        mark["baseline"] = scale["domain"][0]
        if dim not in selected:
            continue
        axis = next(a for a in view["axes"] if a["scale_id"] == scale["id"])
        ticks = selected[dim]
        if "tick_labels" in axis:
            labels = dict(zip(axis["ticks"], axis["tick_labels"], strict=True))
            if any(t not in labels for t in ticks):
                raise ValueError("Category ticks must identify existing category slots.")
            axis["tick_labels"] = [labels[t] for t in ticks]
        axis.update(ticks=ticks, ticks_mode="fixed")


def _filter_records_bindings(options, bindings, named, doc, cache, *, replay=False):
    """Select measured curves only. Grouped geometries and complete fields own their rows."""
    from .contracts import rule_for
    from .records import select_direct_binding

    tables = doc.get("paper", {}).get("tables", {})
    layers = {e["binding_id"]: e for e in options.get("layers", [])}
    if not layers:
        rule = rule_for(options["rule_id"])[1]
        if rule["x"] == "category" or rule.get("marks") == "grid":
            if any(
                bindings[k].keys() & {"where", "row_mask", "all_records"}
                for k in options["bindings"]
            ):
                raise ValueError("Use records selectors on individual measured curves only.")
            return bindings
    filtered = dict(bindings)
    for key in options["bindings"]:
        raw = bindings[key]
        if "source" not in raw or "facet_filter" in raw:
            continue
        name = named.get((key, None))
        explicit = raw.keys() & {"where", "all_records", "row_mask"}
        if not (replay or explicit or tables.get(name, {}).get("layout") == "records"):
            continue
        if layers:
            entry = layers[key]
            mapping = entry.get("mappings", raw.get("columns", {}))
            types = {m["type"] if isinstance(m, dict) else m for m in entry["marks"]}
            if (
                options.get("coordinate")
                or raw.keys() & {"matrix", "record_plot", "pathway", "matrix_plot", "derived"}
                or not {"x", "y"} <= mapping.keys()
                or "group_id" in mapping
                or not types <= {"line", "point"}
            ):
                if explicit:
                    raise ValueError("Use records selectors on individual measured curves only.")
                continue
        filtered[key] = select_direct_binding(
            raw,
            cache,
            table_name=name,
            binding_id=key,
            replay=replay,
        )
    return filtered


def _freeze_selection(raw, src, dataset):
    """Freeze the resolved identity and measured headers, independent of column position."""
    raw.pop("where", None)
    for field in ("sample_id", "condition"):
        if field in src:
            raw[field] = src[field]
    if "raw_y_header" in src:
        raw["raw_y"] = src["raw_y_header"]
    if "quality_flag" in raw:
        raw["quality_flag"] = src["quality_flag"]["header"]
    mapping = raw.get("columns", raw)
    aliases = {"low": "y_low", "high": "y_high", "cycle": "cycle_id", "branch": "branch_id"}
    for field in list(mapping):
        role = aliases.get(field, field)
        if role in dataset["columns"]:
            mapping[field] = dataset["columns"][role]["label"]
    for field in ("x", "y"):
        mapping.setdefault(field, dataset["columns"][field]["label"])


def _component(
    options,
    bindings,
    profiles,
    doc,
    cache,
    contract,
    *,
    creating=False,
    named=None,
    replay=False,
    layer_marks=None,
    joined=None,
):
    from .figure import rule_component

    named = named or {}
    keys = options["bindings"]
    if (
        not isinstance(keys, list)
        or not keys
        or len(set(keys)) != len(keys)
        or any(k not in bindings for k in keys)
    ):
        raise invalid_field(
            "bindings", "A view needs distinct, existing binding IDs.", keys, list(bindings)
        )
    if layer_marks and (
        options.get("rule_id") == "categorical"
        or any(bindings[k].keys() & {"replicates", "summary", *intervals.ROLES} for k in keys)
    ):
        raise ValueError("Declare the categorical or statistical marks on the view.")
    if options.get("kind") == "media_view":
        from .media import component

        return component(options, bindings[options["asset_id"]], contract)
    if "layers" in options:
        from .geometry import component

        filtered = _filter_records_bindings(options, bindings, named, doc, cache)
        return component(options, filtered, contract, cache)
    if "raincloud" in options:
        from .raincloud import component

        return component(options, bindings, profiles, contract, cache)
    if any(set(intervals.ROLES) & bindings[k].keys() for k in keys):
        from .bivariate import component

        if len(keys) != 1 or options.get("rule_id") != "ordinary_xy":
            raise ValueError("Use one joint statistics binding in an ordinary_xy view.")
        key = keys[0]
        return component(key, bindings[key], options, contract, cache, profiles)
    if any("summary" in bindings[k] or "replicates" in bindings[k] for k in keys):
        if len(keys) != 1 or options.get("rule_id") != "categorical":
            raise ValueError(
                "Declare a categorical view for each statistical binding." + STATISTICAL_EXAMPLE
            )
        (key,) = keys
        return statistical_view(
            key, bindings[key], options, contract, cache, profiles, joined=joined
        )
    from . import categories

    if categories.comparison(options, bindings):
        return categories.component(options, bindings, contract, cache)
    if "projection" in options:
        raise ValueError("Statistical projection needs a replicate binding." + STATISTICAL_EXAMPLE)
    if "coordinate" in options:
        raise ValueError("Specify coordinate mappings on primitive layers.")
    opts = {
        k: v
        for k, v in options.items()
        if k
        not in {
            "color_scale_id",
            "links",
            "implicit_series",
            "id",
            "placement",
            "bindings",
            "axis_break",
            "limits",
            "ticks",
            "panel_label",
            "clip_to_limits",
        }
    }
    if "links" not in options:
        bindings = _filter_records_bindings(options, bindings, named, doc, cache, replay=replay)
    if options.get("implicit_series"):
        raw = bindings[keys[0]]
        opts.update(
            _source_options(raw, profiles, cache, contract)
            if "condition" in raw
            or "sample_id" in raw
            and getattr(raw.get("source"), "selection", None)
            else raw
        )
    else:
        opts["series"] = [
            dict(
                (
                    bindings[k]
                    if "links" in options
                    else _source_options(bindings[k], profiles, cache, contract)
                ),
                binding_id=k,
            )
            for k in keys
        ]
    opts.setdefault("legend", False)
    from sciplot_core.plot_grammar.sticks import stick

    mark = opts.get("marks")
    if isinstance(mark, list) and len(mark) == 1:
        mark = mark[0]
    if mark == "stick" or isinstance(mark, dict) and mark.get("type") == "stick":
        opts["marks"] = "stick"
    part = rule_component(
        opts,
        doc,
        cache,
        contract,
        options.get("links"),
        options=options if creating else None,
        layer_marks=layer_marks,
    )
    if opts.get("marks") == "stick":
        for layer in sole_view(part["spec"])["layers"]:
            layer["marks"][0].update(stick(mark))
    if "color_scale_id" in options:
        grids = [
            m
            for layer in sole_view(part["spec"])["layers"]
            for m in layer["marks"]
            if m["type"] == "scalar_grid"
        ]
        if not grids:
            raise ValueError("Only scalar fields bind a color_scale_id.")
        for m in grids:
            m["color_scale_id"] = _id(options["color_scale_id"])
    for src in part["sources"]:
        raw = bindings.get(src["binding_id"], bindings[keys[0]])
        if (
            "sample_id" in raw
            and "links" not in options
            and not src["binding_id"].startswith("source:")
        ):
            src["sample"] = raw["sample_id"]
        if "condition" in raw and "links" not in options:
            name = raw["condition"]
            if not isinstance(name, str) or not name or name.strip() != name:
                raise ValueError("Supply a nonempty condition name.")
            src["condition"] = name
        if "specimen_id" in raw:
            if not isinstance(raw["specimen_id"], str) or not raw["specimen_id"].strip():
                raise ValueError("Invalid specimen ID.")
            src["specimen_id"] = raw["specimen_id"]
    return part


def _qualify(view, scales, name, source_map, profiles, contract, declared, datasets):
    view["id"] = "view:" + name
    # Old v5 declarations retain their original tick and marker decisions on replay.
    if unified(contract) and (
        any(s["transform"] == "log" for s in scales)
        or any(
            m["style"].get("marker_density") == "physical"
            for layer in view["layers"]
            for m in layer["marks"]
        )
    ):
        view["curve_policy"] = "v3"
    for scale in scales:
        old = scale["id"]
        scale["id"] = "scale:" + name + ":" + scale["dimension"]
        for a in view["axes"]:
            if a["scale_id"] == old:
                a.update(id="axis:" + name + ":" + scale["dimension"], scale_id=scale["id"])
        for layer in view["layers"]:
            layer[scale["dimension"] + "_scale"] = scale["id"]
    siblings = [source_map.get(obj["dataset_id"]) for obj in view["layers"]]
    bound_siblings = [s for s in siblings if s is not None]
    for layer, source in zip(view["layers"], siblings, strict=True):
        if source is None:
            layer["id"] = "layer:" + name + ":" + layer["dataset_id"]
            for idx, mark in enumerate(layer["marks"]):
                mark["id"] = layer["id"] + ":" + mark["type"] + ":" + str(idx)
            apply_profile(layer, None, contract, creating=True)
            continue
        layer["id"] = (
            "layer:"
            + name
            + ":"
            + addresses.layer_key(
                layer, source, declared, bound_siblings, datasets[layer["dataset_id"]]
            )
        )
        for field in ("sample_id", "specimen_id"):
            if field in source:
                layer[field] = source[field]
        if (
            "statistic_id" not in source
            and "specimen_id" not in source
            and "condition" not in source
            and "link" not in source
            and "series_role" not in source
            and source.get("sample_id") in profiles
            and not (
                unified(contract)
                and layer["role"] == "measurement"
                and profiles[source["sample_id"]]["legend_label"] == source["sample_id"]
            )
        ):
            layer["label"] = layer["legend"]["label"] = profiles[source["sample_id"]][
                "legend_label"
            ]
        if layer["role"] == "measurement":
            authoring.box_points(layer, datasets, contract)
        for idx, mark in enumerate(layer["marks"]):
            mark["id"] = layer["id"] + ":" + mark["type"] + ":" + str(idx)
        if "link" not in source:
            apply_profile(layer, profiles.get(source.get("sample_id")), contract, creating=True)


def _share(scales, views, groups):
    lookup = {s["id"]: s for s in scales}
    for group in groups:
        only_keys(group, {"axis", "views", "align"})
        dim = group["axis"]
        names = group["views"]
        if dim not in ("x", "y") or len(set(names)) != len(names) or len(names) < 2:
            raise ValueError("Share x or y across at least two different views.")
        owners = [views[k] for k in names]
        if any("coordinate" in v or "media" in v or "record_plot" in v for v in owners):
            raise ValueError("Projected x/y are private coordinate axes.")
        if group.get("align"):
            for v in owners:
                if "placement" in v:
                    raise ValueError("Only grid cells support alignment.")
                v.setdefault("align", []).append(dim)
        axes = [
            next(a for a in v["axes"] if lookup[a["scale_id"]]["dimension"] == dim) for v in owners
        ]
        if dim == "y":
            from .vertical import align_domain

            align_domain(owners, axes, lookup)
        primary = lookup[axes[0]["scale_id"]]
        for axis in axes[1:]:
            other = lookup[axis["scale_id"]]
            if any(
                primary.get(k) != other.get(k)
                for k in (
                    "unit",
                    "quantity",
                    "transform",
                    "direction",
                    "quantity_members",
                    "domain_rule",
                )
            ) or axes[0].get("tick_labels") != axis.get("tick_labels"):
                raise ValueError(
                    "Shared scales require identical units, quantities, orientation and limits."
                )
            for v in views.values():
                for item in v["axes"]:
                    if item["scale_id"] == other["id"]:
                        item["scale_id"] = primary["id"]
                for layer in v["layers"]:
                    if layer[dim + "_scale"] == other["id"]:
                        layer[dim + "_scale"] = primary["id"]
    used = {a["scale_id"] for v in views.values() for a in v["axes"]}
    return [s for s in scales if s["id"] in used]


def _guide(views, profiles, policy):
    only_keys(policy, {"anchor_view", "location", "columns", "order", "cell"})
    if "cell" in policy:
        slot = policy["cell"]
        if (
            "anchor_view" in policy
            or "location" in policy
            or not isinstance(slot, dict)
            or set(slot) != {"row", "column"}
            or any(type(n) is not int or not 0 <= n < 16 for n in slot.values())
        ):
            raise ValueError("Choose a free legend cell with row and column or an anchor view.")
        # The native key needs a host graph only for its symbol providers.
        anchor = next(v for v in views.values() if "placement" not in v)
    else:
        anchor = views[policy["anchor_view"]]
    if policy.get("location", "top-right") not in (
        "top-right",
        "bottom-right",
        "top-left",
        "bottom-left",
        "top-center",
    ):
        raise ValueError("Choose a fixed inside corner or top-center for the shared legend.")
    members = {}
    reps = {}
    for view in views.values():
        for layer in view["layers"]:
            layer["legend"]["visible"] = False
            sid = layer.get("sample_id")
            if not layer.get("visible", True):
                continue
            if layer["role"] == "media" or any(m["type"] == "scalar_grid" for m in layer["marks"]):
                continue
            if sid not in profiles:
                raise ValueError(
                    "Shared legends require a sample profile on every participating series."
                )
            members.setdefault(sid, []).append(layer["id"])
            kinds = {m["type"] for m in layer["marks"]}
            if kinds & {"polygon", "segment", "line", "point", "bar", "boxplot"} and (
                sid not in reps or view is anchor
            ):
                reps[sid] = layer
    order = policy.get("order", list(members))
    if set(order) != members.keys() or len(set(order)) != len(order):
        raise ValueError("Shared legend must cover each sample once.")
    if set(reps) != members.keys():
        raise ValueError(
            "An anchored shared legend needs a visible line, point, bar or box representative for each sample."
        )
    for layer in reps.values():
        layer["legend"]["visible"] = True
    guide = view_legend(
        location=policy.get("location", "top-right"), columns=policy.get("columns", 1)
    )
    guide.pop("view_id")
    if "cell" in policy:
        guide["cell"] = dict(policy["cell"])
    ids = [reps[k]["id"] for k in order]
    guide.update(
        scope="figure",
        anchor_view=anchor["id"],
        members=members,
        layer_ids=ids,
        order=ids,
        labels={reps[k]["id"]: profiles[k]["legend_label"] for k in order},
    )
    return guide


def _portable(options):
    if isinstance(options, dict):
        # Algorithm parameters are opaque evidence. A parameter named source
        # or sha256 is not a file dependency to strip from the binding.
        return {
            k: deepcopy(v) if k == "derived" else _portable(v)
            for k, v in options.items()
            if k not in {"source", "sha256"}
        }
    return options


def resolve_tables(bindings, doc, cache):
    """Resolve a declared ID with the same verified snapshot used by linked series."""
    from .prepare import named_bindings

    resolved = deepcopy(named_bindings(bindings))
    names = {}
    for key, raw in resolved.items():
        for role in [k for k in ("summary", "replicates", *intervals.ROLES) if k in raw] or [None]:
            options = raw[role] if role else raw
            if "table" not in options:
                continue
            name = options.pop("table")
            saved = doc.get("paper", {}).get("tables", {}).get(name)
            if not saved or "source" in options or name not in cache.get("paper_tables", {}):
                raise ValueError(f"Declare table {name} in paper.tables and omit binding.source.")
            config = cache["paper_tables"][name]
            if options.get("sha256", saved["sha256"]) != saved["sha256"] or options.get(
                "sheet", saved.get("sheet")
            ) != saved.get("sheet"):
                raise ValueError("Use the checked digest and sheet of the paper table.")
            options.update(
                source=config["source"] if isinstance(config, dict) else config,
                sha256=saved["sha256"],
            )
            if "sheet" in saved:
                options["sheet"] = saved["sheet"]
            names[key, role] = name
    return resolved, names


def grid_layout(views, cells, guides, grid, shared):
    only_keys(grid, {"row_weights", "column_weights", "gap_x_mm", "gap_y_mm", "weight_basis"})
    rows = max(c["row"] + c["row_span"] for c in cells)
    cols = max(c["column"] + c["column_span"] for c in cells)
    for guide in guides:
        if "cell" in guide:
            rows = max(rows, guide["cell"]["row"] + 1)
            cols = max(cols, guide["cell"]["column"] + 1)
    resolve = []
    for i, (a, b) in enumerate(combinations(views.values(), 2)):
        policy = {}
        for dim in "xy":
            key = dim + "_scale"
            policy[dim] = (
                "shared"
                if {layer[key] for layer in a["layers"]} == {layer[key] for layer in b["layers"]}
                else "independent"
            )
        resolve.append(
            dict(
                id=f"resolve:{i}",
                views=[a["id"], b["id"]],
                legend="shared" if shared else "independent",
                **policy,
            )
        )
    return dict(
        kind="grid",
        cells=cells,
        rows=rows,
        columns=cols,
        capabilities=["sparse", "spans"],
        **({"weight_basis": grid["weight_basis"]} if "weight_basis" in grid else {}),
        row_weights=grid.get("row_weights", [1] * rows),
        column_weights=grid.get("column_weights", [1] * cols),
        resolve=resolve,
    )


def _xy_marks(value, field, *, reference=False):
    """Resolve one XY drawing choice without changing the measurement rule."""
    allowed = ["line", "point_line", "point"]
    if reference:
        allowed.append("stick")
    items = value if isinstance(value, list) else [value]
    kinds = [m.get("type") if isinstance(m, dict) else m for m in items]
    kind = "point_line" if kinds == ["line", "point"] else kinds[0] if len(kinds) == 1 else None
    if kind not in allowed:
        raise invalid_field(
            field, f"Use {allowed} or ['line', 'point'] on an XY layer.", kinds, allowed
        )
    configs = {}
    for index, mark in enumerate(items):
        if not isinstance(mark, dict) or mark["type"] == "stick":
            continue
        prop = field + (f"[{index}]" if isinstance(value, list) else "")
        keys = {"type", "style"}
        if mark["type"] == "line":
            keys.update(("area_fill", "interpolation"))
        if mark["type"] == "point_line":
            keys.remove("style")
        for key in mark:
            if key not in keys:
                raise invalid_field(
                    prop + "." + key, f"Use {sorted(keys)} on this mark.", key, sorted(keys)
                )
        if not isinstance(mark.get("style", {}), dict):
            raise invalid_field(
                prop + ".style", "Use a mark style object.", type(mark["style"]).__name__, "object"
            )
        if len(mark) > 1:
            configs[mark["type"]] = mark
    return kind, configs


def _apply_marks(layer, configs, contract):
    from sciplot_core.plot_grammar.line_display import configure

    for kind, config in configs.items():
        mark = next((m for m in layer["marks"] if m["type"] == kind), None)
        if mark is None:
            raise ValueError(f"No matching {kind} mark on {layer['id']}.")
        style = config.get("style", {})
        if kind == "line":
            configure(mark, {**style, **config}, contract)
        for key, value in style.items():
            if key in ("interpolation", "area_fill") and kind == "line":
                continue
            if key.endswith("_color"):
                mark.setdefault("color_overrides", {})[key] = value
            mark["style"][key] = value


def bind_views(req, doc, cache):

    from sciplot_core.plot_layout.decorations import PHYSICAL_PROJECTIONS, VISIBLE_GUTTERS

    req = dict(req)
    req.pop("schema_version")
    guides = req.pop("guides")
    if guides:
        only_keys(guides, {"legend"})
        req["shared_legend"] = guides["legend"]

    only_keys(
        req,
        {
            "name",
            "rule_id",
            "panel_size",
            "min_width_mm",
            "views",
            "bindings",
            "samples",
            "assets",
            "shared_legend",
            "share_scales",
            "grid",
            "script",
            "stack",
        },
    )
    if req.get("rule_id", "multi_view") != "multi_view":
        raise ValueError("Use a rule_id on each view.")
    if "panel_size" in req and "min_width_mm" in req:
        raise ValueError("Choose panel_size or min_width_mm.")
    if not isinstance(req.get("views"), list) or not isinstance(req.get("bindings", {}), dict):
        raise ValueError("Declare a view list and named bindings.")
    contract = themes.active(doc, cache)
    cache["normalize_sample_ids"] = unified(contract)
    bindings, named = resolve_tables(req.get("bindings", {}), doc, cache)
    from .media import freeze

    resources = {}
    for key, raw in req.get("assets", {}).items():
        if key in bindings:
            raise ValueError("Use distinct asset and table IDs.")
        bindings[_id(key)] = freeze(key, raw, cache, resources)
    for key in bindings:
        if not re.fullmatch(r"source:\d+", key):
            _id(key)
    if (
        unified(contract)
        and "candidate_panels" in cache
        and any(isinstance(v, dict) and v.get("rule_id") == "categorical" for v in req["views"])
    ):
        from .samples import binding_order, reserve

        panels = cache.pop("candidate_panels")
        order = binding_order(panels, cache.get("paper_tables", {}))
        reserve(doc, contract, dict.fromkeys(order))
    local_samples = req.pop("samples", {}) if any(v.get("links") for v in req["views"]) else {}
    profiles = _contract(req, doc, contract)
    sources, datasets, statistics, views, parts, metadata = {}, {}, {}, {}, {}, {}
    cells, scales, guides = [], [], []
    from . import continuous

    encoded = {}
    queue = []
    spectral_marks = {}
    mark_configs = {}
    layer_marks = {}
    warning_display = {}
    paper_conditions = cache["paper_conditions"] = doc.get("paper", {}).get("conditions")
    joined = {}  # One statistical binding can have several independent projections.
    coupled = {}
    declared = {}
    for index, raw in enumerate(req["views"]):
        item = dict(raw)
        if "layers" in item:
            # Binding consumes layer fields. Keep the authored choices for preference resolution.
            item["layers"] = [dict(entry) for entry in item["layers"]]
            for entry in item["layers"]:
                intervals.definitions(entry, bindings[entry["binding_id"]])
            encoded[item["id"]] = continuous.extract(item, bindings)
        declared[item["id"]] = {
            entry["binding_id"]: _id(entry.pop("id"))
            for entry in item.get("layers", [])
            if "id" in entry and not entry.get("role")
        }
        axes = item.pop("axes")
        if "coupled_x" in item:
            coupled[item["id"]] = (item.pop("coupled_x"), axes.pop("top", {}))
        if axes:
            item["axis_layout"] = axes
        if not item["decorations"]:
            item.pop("decorations")
        if "layers" in item and "bindings" in item:
            if all(entry.get("role") == "data" for entry in item["layers"]):
                item.pop("layers")
            else:
                item.pop("bindings")

        if item.get("rule_id") not in (
            None,
            "geometry",
            "categorical",
            "performance_radar",
        ) and isinstance(item.get("marks"), (list, dict)):
            value = item["marks"]
            first = value[0] if isinstance(value, list) and value else value
            if (first.get("type") if isinstance(first, dict) else first) != "stick":
                item["marks"], configs = _xy_marks(value, f"views[{index}].marks")
                if configs:
                    mark_configs[item["id"], None] = configs

        if item.get("coordinate") and ("decorations" in item or "waterfall" in item):
            raise ValueError("Decorations and waterfall require a Cartesian view.")
        if item.get("kind") == "media_view":
            if "bindings" in item:
                raise ValueError("Declare a media view by asset_id.")
            item["bindings"] = [item["asset_id"]]
        if item.get("coordinate", {}).get("kind") == "radar":
            from .radar import validate_axes

            if item.get("rule_id") not in (None, "geometry", "performance_radar"):
                raise ValueError("Use performance_radar with the radar coordinate.")
            validate_axes(item["coordinate"])
            item.pop("rule_id", None)
            if "bindings" in item:
                kinds = item.pop("marks", "point_line")
                if kinds not in ("point", "point_line"):
                    raise ValueError("Use point or point_line for radar bindings.")
                item["layers"] = []
                for key in item.pop("bindings"):
                    source = bindings[key]
                    if source.keys() & {"spoke", "value"}:
                        if "columns" in source or not {"spoke", "value"} <= source.keys():
                            raise ValueError("Declare spoke and value together, once per binding.")
                        source["columns"] = {k: source.pop(k) for k in ("spoke", "value")}
                    item["layers"].append(
                        dict(
                            binding_id=key,
                            mappings=source.get("columns", dict(spoke=0, value=1)),
                            marks=["point"] if kinds == "point" else ["polygon", "point"],
                        )
                    )
        elif item.get("rule_id") == "performance_radar" and "layers" in item:
            raise ValueError(
                "performance_radar needs coordinate.kind=radar and spoke/value mappings."
            )
        if "layers" in item:
            entries = item.pop("layers")
            if "bindings" in item or not isinstance(entries, list):
                raise ValueError("Declare either layers or a list of binding IDs.")
            for layer_index, entry in enumerate(entries):
                if "warning_display" in entry:
                    warning_display[item["id"], entry["binding_id"]] = entry.pop("warning_display")
                if item.get("rule_id", "geometry") != "geometry":
                    if "marks" in entry:
                        field = f"views[{index}].layers[{layer_index}].marks"
                        key = entry["binding_id"]
                        is_reference = bindings[key].get("series_role") == "reference"
                        marks = entry.pop("marks")
                        choice, configs = _xy_marks(marks, field, reference=is_reference)
                        if (
                            choice == "line"
                            and item.get("rule_id") != "ordinary_xy"
                            and is_reference
                        ):
                            raise ValueError("Use a stick for a reference spectrum.")
                        layer_marks.setdefault(item["id"], {})[key] = choice
                        if choice == "stick":
                            from sciplot_core.plot_grammar.sticks import stick

                            spectral_marks[item["id"], key] = stick(
                                marks[0] if isinstance(marks, list) else marks
                            )
                        if configs:
                            mark_configs[item["id"], key] = configs
            if any("marks" in entry for entry in entries):
                if (
                    any("marks" not in entry for entry in entries)
                    or item.get("rule_id", "geometry") != "geometry"
                ):
                    raise ValueError("Use explicit marks on every geometry layer.")
                item["layers"] = entries
            for entry in entries:
                if "style" in entry:
                    raise ValueError(
                        "Place style inside each marks item, e.g. "
                        '{"type":"point","style":{"marker":"circle"}}. '
                        "Use marker_color for points, fill_color for polygons and line_color for lines."
                    )
                only_keys(
                    entry,
                    {
                        "binding_id",
                        "mappings",
                        "marks",
                        "z_order",
                        "visible",
                        "overlay_of",
                        "point_labels",
                        "label_offsets",
                    }
                    if "layers" in item
                    else {"binding_id"},
                )
            item["bindings"] = [entry["binding_id"] for entry in entries]
        placement = dict(item.get("placement", {}))
        if {"resolved_anchor", "resolved_padding_mm"} & placement.keys():
            raise ValueError("The planner owns resolved_anchor and resolved_padding_mm.")
        if "kind" in placement:
            hint = placement.pop("kind")
            if hint not in (("inset",) if "parent_view" in placement else ("root", "cell")):
                raise ValueError("Only insets have parent_view.")
            item["placement"] = placement
        queue.append((index, item))
    if not queue:
        raise ValueError("Supply one or more views.")
    failures = []
    while queue:
        count = len(queue)
        for index, item in list(queue):
            name = _id(item["id"])
            if name in views:
                raise ValueError("Duplicate view ID.")
            placement = dict(item.get("placement", {}))
            parent = placement.get("parent_view")
            if parent is not None and parent not in views:
                continue
            from . import vertical

            labels = item.pop("condition_labels", None)
            legend_location = item.pop("legend_location", None)
            legend_frame = item.pop("legend_frame_visible", None)
            vector_scale = item.pop("vector_scale", None)
            vector_key = item.pop("vector_key", None)
            vertical_settings = vertical.options(item)
            dodge = item.pop("point_dodge", None)
            if "point_dodge" in item.get("projection", {}):
                if dodge is not None:
                    raise ValueError("Declare point_dodge once.")
                dodge = item["projection"].pop("point_dodge")
            if dodge is not None and dodge not in ("none", "beeswarm", "beeswarm_right"):
                raise ValueError("Use point_dodge none, beeswarm or beeswarm_right.")
            point_options = {k: item.pop(k) for k in ("point_labels", "label_offsets") if k in item}
            clip_to_limits = item.pop("clip_to_limits", False)
            if type(clip_to_limits) is not bool:
                raise ValueError("clip_to_limits must be a boolean.")
            extensions = {
                k: item.pop(k)
                for k in (
                    "facet_strip",
                    "mirror_side",
                    "waterfall",
                    "decorations",
                    "closed_lines",
                    "aspect",
                    "trajectory",
                    "reference_track",
                )
                if k in item
            }
            if "waterfall" in extensions and unified(contract):
                if not isinstance(extensions["waterfall"], dict):
                    raise ValueError(
                        "Use a waterfall object with optional labels and offset_fraction."
                    )
                extensions["waterfall"].setdefault("labels", "inside_baseline")
                if "layers" not in item and "zoom" not in item:
                    item.setdefault("stack", False)
            if "zoom" in item:
                only_keys(item, {"id", "zoom", "placement", "axis_layout", "container", "ticks"})
                zoom = item["zoom"]
                only_keys(zoom, {"view", "x", "y", "highlight", "callout"})
                if zoom.get("callout", "none") not in ("none", "corners", "box"):
                    raise ValueError("Use zoom.callout none, box or corners.")
                if not parent or zoom["view"] != parent:
                    raise ValueError("Zoom must reuse the declared parent.")
                if {"coordinate", "media", "record_plot"} & views[parent].keys():
                    raise ValueError("Choose an independent child for a non-Cartesian parent.")
                part = deepcopy(parts[parent])
                view = sole_view(part["spec"])
                if clip_to_limits:
                    view["clip_to_limits"] = True
                view.pop("axis_break", None)
                view.pop("decorations", None)
                view["zoom_of"] = views[parent]["id"]
                view.pop("vector_key", None)
                if "continuous" in view:
                    view["continuous"]["colorbar_visible"] = False
                if "bubble" in view:
                    view["bubble"]["visible"] = False
                view.pop("callout", None)
                if zoom.get("callout", "none") != "none":
                    view["callout"] = zoom["callout"]
                if zoom.get("highlight"):
                    views[parent].setdefault("highlights", []).append([zoom["x"], zoom["y"]])
                for a in view["axes"]:
                    a.update(label_visible=False, ticks_mode="automatic")
                    a.pop("tick_labels", None)
                for layer in view["layers"]:
                    layer["legend"]["visible"] = False
                set_presentation(view, item)
                _window(part["spec"]["scales"], {d: zoom[d] for d in "xy"})
            else:
                if "bindings" not in item:
                    raise invalid_field(
                        f"views[{index}].bindings",
                        "Declare view bindings explicitly.",
                        None,
                        list(bindings),
                        target=name,
                    )
                try:
                    part = _component(
                        item,
                        bindings,
                        profiles,
                        doc,
                        cache,
                        contract,
                        creating=True,
                        named=named,
                        layer_marks=layer_marks.get(name),
                        joined=joined,
                    )
                except (ValueError, KeyError, TypeError) as exc:
                    exc.input_view = index
                    exc.input_target = name
                    failures.append(exc)
                    queue.remove((index, item))
                    continue
                if (
                    item.get("implicit_series")
                    and len(part["sources"]) > 1
                    and "condition" not in bindings[item["bindings"][0]]
                ):
                    for source in part["sources"]:
                        bindings[source["binding_id"]] = bindings[item["bindings"][0]]
                    item["bindings"] = list(part["datasets"])
                for k in item["bindings"]:
                    meta = dict(rule_id=part["rule_id"], input=_portable(bindings[k]))
                    # A stroke belongs to the mark, never the scientific binding.
                    for field in STROKE_FIELDS:
                        meta["input"].pop(field, None)
                    if item.get("links"):
                        meta["input"] = dict(
                            table=next(
                                src["link"]["table"]
                                for src in part["sources"]
                                if src["binding_id"] == k
                            ),
                            columns={
                                key: col["label"]
                                for key, col in part["datasets"][k]["columns"].items()
                            },
                        )

                    if "layers" in item:
                        entry = next(e for e in item["layers"] if e["binding_id"] == k)
                        if "mappings" in entry:
                            meta["input"]["columns"] = entry["mappings"]
                    if k in part["datasets"]:
                        src = next((s for s in part["sources"] if s["binding_id"] == k), {})
                        if src.get("record_selection"):
                            _freeze_selection(meta["input"], src, part["datasets"][k])
                    if metadata.setdefault(k, meta) != meta:
                        raise ValueError("One binding cannot change measurement rules.")
                if unified(contract) and "links" not in item:
                    from .samples import condition_samples, reserve

                    if ids := dict.fromkeys(condition_samples(part)):
                        reserve(doc, contract, ids)
                        profiles.update(_contract(req, doc, contract))
                    if part["rule_id"] == "categorical":
                        from .categories import inherit_samples

                        inherit_samples(part, profiles, legend=bool(item.get("legend")))
                view = sole_view(part["spec"])
                if clip_to_limits:
                    if not item.get("limits") or not all(
                        {m["type"] for m in layer["marks"]} <= {"point", "line"}
                        for layer in view["layers"]
                    ):
                        raise ValueError(
                            "clip_to_limits needs explicit limits on line or point traces."
                        )
                    view["clip_to_limits"] = True
                if encoded.get(name) is not None:
                    continuous.bind(view, part["datasets"], encoded[name])
                if vertical_settings:
                    if "waterfall" in extensions:
                        raise ValueError("Vertical curves cannot use waterfall.")
                    vertical.project(view, part["spec"]["scales"], vertical_settings)
                _window(part["spec"]["scales"], item.get("limits", {}))
                entries = {e["binding_id"]: e for e in item.get("layers", [])}
                for layer in view["layers"]:
                    key = layer["binding_id"]
                    input_key = binding_key(key) if ":category" in key else key
                    if input_key in bindings and key in part["datasets"]:
                        options = {**bindings[input_key], **entries.get(input_key, {})}
                        if any(m["type"] == "point" for m in layer["marks"]):
                            options = {**point_options, **options}
                        src = next(s for s in part["sources"] if s["binding_id"] == key)
                        if (name, key) in warning_display:
                            layer["warning_display"] = warning_display[name, key]
                        configure_labels(layer, src, part["datasets"][key]["columns"], options)
            for layer in view["layers"]:
                if mark := spectral_marks.get((name, layer["binding_id"])):
                    layer["marks"] = [mark]
            if dodge is not None:
                points = [
                    layer
                    for layer in view["layers"]
                    if layer.get("visible", True)
                    and any(m["type"] == "point" for m in layer["marks"])
                ]
                if not points or not any(
                    scale["quantity"] == "category" for scale in part["spec"]["scales"]
                ):
                    raise ValueError("Use point_dodge with visible categorical points.")
                for layer in points:
                    if not layer.get("connected"):
                        layer["point_dodge"] = dodge
            view.update(deepcopy(extensions))
            if "mirror_side" in view:
                from .mirror import orient

                orient(view, part["spec"]["scales"])
            if (
                vector_scale is not None
                or vector_key is not None
                or any(layer["mappings"].keys() & {"dx", "dy"} for layer in view["layers"])
            ):
                continuous.vectors(
                    view, part["datasets"], 1 if vector_scale is None else vector_scale, vector_key
                )
            from .categories import cluster

            conditions = cluster(view, paper_conditions if item.get("connect") else None)
            if conditions:
                item.setdefault("legend", True)
            if unified(contract):
                assign_roles(
                    view,
                    part["sources"],
                    profiles,
                    item.get("color_by", "condition" if item.get("connect") else None),
                    paper_conditions,
                )
            if "decorations" in view:
                from .categories import bracket_positions

                bracket_positions(view, profiles)
            if any(
                layer["mappings"].keys() & {"cycle_id", "branch_id"} for layer in view["layers"]
            ):
                view.setdefault("trajectory", True)
            if "aspect" in view and any(k in view for k in ("media", "coordinate", "axis_break")):
                raise ValueError("Aspect requires an unbroken Cartesian frame.")
            if "waterfall" in view:
                if {"media", "coordinate", "display_stack"} & view.keys():
                    raise ValueError("A waterfall requires Cartesian line layers.")
                axis = view["axes"][1]
                axis.update(
                    ticks=[],
                    ticks_mode="fixed",
                    tick_labels_visible="y" in item.get("ticks", {}),
                    ticks_visible="y" in item.get("ticks", {}),
                    style=dict(axis["style"], minor_ticks_visible=False),
                )
                axis.pop("tick_labels", None)
            for k, dataset in part["datasets"].items():
                if datasets.setdefault(k, dataset) != dataset:
                    raise ValueError("Conflicting projections of one data binding.")
            for source in part["sources"]:
                if named_id := named.get(
                    (
                        binding_key(source["binding_id"]),
                        source.get("input_role")
                        or source.get(
                            "statistic_role", "replicates" if "specimens" in source else None
                        ),
                    )
                ):
                    source["paper_table"] = named_id
                if sources.setdefault(source["dataset_id"], source) != source:
                    raise ValueError("Inconsistent sample identity for one binding.")
            statistics.update(part.get("statistics", {}))
            local = part["spec"]["scales"]
            _qualify(view, local, name, sources, profiles, contract, declared[name], datasets)
            for layer in view["layers"] if mark_configs else ():
                for key in (None, layer["binding_id"]):
                    if config := mark_configs.get((name, key)):
                        _apply_marks(layer, config, contract)
            if unified(contract) and (
                "display_stack" in view
                or view.get("waterfall", {}).get("labels") == "inside_baseline"
            ):
                # Leave enough physical headroom for one baseline label above the top trace.
                scale = next(s for s in local if s["dimension"] == "y")
                scale["domain_rule"].setdefault(
                    "padding", [0.05, 0.14] if scale["direction"] == "ascending" else [0.14, 0.05]
                )
            view.update(rule_id=part["rule_id"], panel_label=item.get("panel_label"))
            _display_axes(view, local, item)
            if "axis_break" in item:
                view["axis_break"] = item["axis_break"]
            if parent is not None:
                placement["parent_view"] = views[parent]["id"]
                view["placement"] = placement
            else:
                only_keys(placement, {"row", "column", "row_span", "column_span"})
                cells.append(
                    dict(
                        {"row": len(cells), "column": 0, "row_span": 1, "column_span": 1},
                        **placement,
                        view_id=view["id"],
                    )
                )
            if (
                item.get("legend")
                or any(k.startswith("source:") for k in part["datasets"])
                and "layers" not in item
                and part["spec"]["guides"]
                and "zoom" not in item
            ):
                if req.get("shared_legend"):
                    raise ValueError("Avoid duplicate local and shared legends.")
                guide = view_legend(view_id=view["id"], columns=item.get("legend_columns", 1))
                if "layers" not in item and part["spec"]["guides"]:
                    guide = deepcopy(part["spec"]["guides"][0])
                    guide["view_id"] = view["id"]
                if legend_location is not None:
                    guide["location"] = legend_location
                if legend_frame is not None:
                    guide["style"]["frame_visible"] = legend_frame
                if name != "main" or not all(k.startswith("source:") for k in part["datasets"]):
                    guide["id"] += "-" + name
                from sciplot_core.rendering_contract.native_key_budget import configure_key

                if labels is not None:
                    from .paper_style import label_conditions

                    label_conditions(guide, view, sources, labels)
                configure_key(
                    guide, view["layers"], item.get("legend_columns"), len(req["views"]) == 1
                )
                guides.append(guide)
            elif labels is not None:
                raise ValueError("condition_labels requires a local legend.")
            views[name] = view
            parts[name] = part
            scales.extend(local)
            queue.remove((index, item))
        if len(queue) == count:
            if failures:
                break  # A dependent inset cannot run without its parent.
            raise ValueError("Cyclic or unknown parent view.")
    if failures:
        failures[0].sibling_errors = failures[1:]
        raise failures[0]
    from .coupled_axes import add_axis

    for key, (config, options) in coupled.items():
        add_axis(views[key], scales, config)
        set_presentation(views[key], {"axis_layout": {"top": options}})
    if metadata.keys() != bindings.keys():
        raise ValueError("Reference every declared binding.")
    for (key, role), table in named.items():
        metadata[key].setdefault("tables", {})[role or "source"] = table
    grid = dict(req.get("grid", {}))
    groups = list(req.get("share_scales", []))
    if "stack" in req:
        stack = req["stack"]
        only_keys(stack, {"share", "weights"})
        dim = stack.get("share", "x")
        if dim not in ("x", "y"):
            raise ValueError("Stack along a shared x or y scale.")
        grid.setdefault("gap_y_mm" if dim == "x" else "gap_x_mm", 0)
        names = [c["view_id"].removeprefix("view:") for c in cells]
        groups.append(dict(axis=dim, views=names, align=True))
        if dim == "y":
            for i, c in enumerate(cells):
                c.update(row=0, column=i)
        if "weights" in stack:
            grid["row_weights" if dim == "x" else "column_weights"] = stack["weights"]
    scales = _share(scales, views, groups)
    for view in views.values():
        if (
            grid.get("weight_basis") == "plot"
            and {"x", "y"} <= set(view.get("align", ()))
            and view.get("continuous", {}).get("colorbar_visible", "continuous" in view)
        ):
            view["continuous"]["colorbar_location"] = "outer-right"
    if "shared_legend" in req:
        guides.append(_guide(views, profiles, req["shared_legend"]))
    spec = dict(next(iter(parts.values()))["spec"])
    composition = grid_layout(views, cells, guides, grid, "shared_legend" in req)
    spec.update(
        views=list(views.values()),
        scales=scales,
        guides=guides,
        composition=composition,
        composition_policy=contract_binding(COMPOSITION_CONTRACT_ID),
        layout={k: v for k, v in grid.items() if k.endswith("_mm")},
        publication_spacing=True,
        axis_layout_policy=PHYSICAL_PROJECTIONS
        if any("radar_values" in src for src in sources.values())
        or any(
            "continuous" in v
            or any(m["type"] == "scalar_grid" for layer in v["layers"] for m in layer["marks"])
            for v in views.values()
        )
        else VISIBLE_GUTTERS,
    )
    if resources:
        spec["resources"] = resources
    # Standalone requests can contain files with the same name and bytes.
    # Remember which bindings share a file without recording its absolute path.
    file_groups = {}
    for ident, src in sources.items():
        key = binding_key(ident) if "category_slot" in src else ident
        if "relative_path" not in src and key in bindings and "source" in bindings[key]:
            from .tables import Table

            source = bindings[key]["source"]
            path = source.path if isinstance(source, Table) else Path(source).expanduser().resolve()
            src["source_group"] = file_groups.setdefault(path, key)
    fig = dict(
        name=req.get("name", "Figure"),
        rule_id=next(iter(views.values()))["rule_id"] if len(views) == 1 else "multi_view",
        revision=0,
        plot_id="plot:" + uuid4().hex[:24],
        script=archive_script(doc, req.get("script"), cache),
        height_mm=55.0,
        min_width=max(
            req.get("min_width_mm", 0), max(p.get("min_width", 0) for p in parts.values())
        ),
        bindings=metadata,
        sample_contract=profiles,
        statistics=statistics,
        spec=spec,
        datasets=datasets,
        sources=list(sources.values()),
    )
    from .geometry import lineage

    lineage(fig, metadata)
    if local_samples:
        from .paper_style import local_points

        local_points(
            sole_view(spec),
            local_samples,
            fig.setdefault("declaration", {}).setdefault("preference_origin", {}),
        )
    from sciplot_core.rendering_contract.journals import apply, profile

    journal = doc.get("paper", {}).get("journal", "house")
    apply(spec, journal)
    if spec["views"][0].get("mirror_side") == "left":
        from .mirror import corridor

        corridor(spec)
    if "panel_size" in req:
        size = req["panel_size"]
        if size == "toc":
            if "toc" not in profile(journal):
                raise ValueError("Only ACS supports the toc canvas.")
            size = "x".join(map(str, profile(journal)["toc"]))
        set_size(fig, size)
    return fig, groups


def assemble_views(req, doc, cache, *, before_fit=None, pens=()):
    from .figure import fit

    from . import strokes

    fig, groups = bind_views(req, doc, cache)
    strokes.apply(fig, pens, creating=True)
    if before_fit:
        before_fit(fig, req)
    spec = fig["spec"]
    from sciplot_core.plot_layout.placements import candidates, resolve

    from sciplot_core.plot_layout.physical import reserve_fixed_grid

    reserve_fixed_grid(fig)
    options = candidates(spec)
    for i, choice in enumerate(options):
        resolve(spec, choice)
        try:
            fit(
                fig,
                auto_columns=len(spec["views"]) == 1 and "legend_columns" not in req["views"][0],
            )
            fig["declaration"]["share_scales"] = deepcopy(groups)
            return fig
        except ValueError as exc:
            if (
                i == len(options) - 1
                or getattr(exc, "reason_code", "") != "figure_publication_qa_failed"
            ):
                raise


def bind_series(fig, doc):
    """Freeze the single-view adapter after rule and paper selection."""
    profiles = _contract({}, doc, fig["spec"]["rendering_contract"])
    used = set()
    bindings = {}
    for layer, src in bound_layers(fig):
        for field in ("sample_id", "specimen_id"):
            if field in src:
                layer[field] = src[field]
        link = src.get("link", {})
        used.update(link.get("row_samples", []))
        if "sample_id" in src:
            used.add(src["sample_id"])
        raw = dict(
            columns={
                k: v["label"] for k, v in fig["datasets"][src["dataset_id"]]["columns"].items()
            }
        )
        if "table" in link:
            raw.update(table=link["table"])
        bindings[src["binding_id"]] = dict(rule_id=fig["rule_id"], input=raw)
    fig.update(
        bindings=bindings,
        statistics={},
        sample_contract={k: profiles[k] for k in used & profiles.keys()},
    )
    if not any("link" in s for s in fig["sources"]):
        restyle_profiles(fig, doc, used)


def binding_key(key):
    return ":".join(key.split(":")[:2]) if key.startswith("source:") else key.partition(":")[0]


def validate_graph(fig):
    from .geometry import lineage

    lineage(fig)
    if any("mirror_side" in v for v in fig["spec"]["views"]):
        from .mirror import validate

        validate(fig)
    for view in fig["spec"]["views"]:
        if "radial_scaling" in view.get("coordinate", {}):
            from sciplot_core.plot_grammar.sectors import partition

            partition(view, fig["datasets"])
        if "record_plot" in view:
            from sciplot_core.plot_grammar.record_plot import validate

            validate(view, fig["datasets"])
            key = view["layers"][0]["dataset_id"]
            src = next(s for s in fig["sources"] if s["dataset_id"] == key)
            original = fig["bindings"][key]["input"]["record_plot"]
            if any(view["record_plot"].get(k) != v for k, v in original.items() if k != "axes"):
                raise ValueError("The record policy differs from the approved binding.")
            if (
                view["record_plot"] != src["record_plot"]
                or src["dictionaries"] != view["record_plot"]["dictionaries"]
            ):
                raise ValueError("The record plot is detached from its bound table.")
        if "matrix_plot" in view:
            from sciplot_core.plot_grammar.matrix_plot import validate

            validate(view, fig["datasets"])
            key = view["layers"][0]["dataset_id"]
            src = next(s for s in fig["sources"] if s["dataset_id"] == key)
            if any(
                view["matrix_plot"].get(k) != src["matrix_plot"].get(k)
                for k in ("variables", "cell_text")
            ):
                raise ValueError("The matrix labels differ from the bound variables or text.")
        if "pathway" in view:
            from sciplot_core.plot_grammar.pathway import barriers

            barriers(view, fig["datasets"])
            sources = {s["dataset_id"]: s for s in fig["sources"]}
            for name, layer in zip(view["pathway"]["series"], view["layers"], strict=True):
                src = sources[layer["dataset_id"]]
                if src["pathway"] != name or src["categories"] != view["axes"][0]["tick_labels"]:
                    raise ValueError("Pathway identity or step labels differ from source.")
        if media := view.get("media"):
            evidence = next(
                s.get("media") for s in fig["sources"] if s["binding_id"] == media["asset_id"]
            )
            if not evidence or any(
                media.get(k) != evidence.get(k)
                for k in ("asset_id", "sha256", "intrinsic", "file", "provenance", "calibration")
            ):
                raise ValueError("Media metadata or calibration detached from source.")
    spec = fig["spec"]
    for layer, src in bound_layers(fig):
        cols = fig["datasets"][layer["dataset_id"]]["columns"]
        for m in layer["marks"]:
            if "labels" in m and m["labels"] != [
                src["dictionaries"]["text"][i] for i in cols["text"]["values"]
            ]:
                raise ValueError("Text differs from bound rows.")
    profiles = fig["sample_contract"]
    members = {}
    layers = {}
    sources = {}
    records = fig["statistics"]
    owners = {s["dataset_id"]: s for s in fig["sources"]}
    for group, r in records.items():
        if "dimensions" in r:
            from .bivariate import validate

            validate(fig, group, r, owners)
            continue
        raw = fig["bindings"][binding_key(group)]["input"]
        check_stats(r, raw.get("whisker_definition", "iqr"))
        for role in ("summary",) if r.get("summary_only") else ("summary", "replicates"):
            columns = fig["datasets"][group + ":" + role]["columns"]
            expected = (
                {"y": [r["mean"]], **{"y_" + k: [r[k]] for k in ("low", "high") if k in r}}
                if role == "summary"
                else {"y": r["values"]}
            )
            if any(
                columns[k]["values"] != v or columns[k]["unit"] != r["unit"]
                for k, v in expected.items()
            ):
                raise ValueError("Statistical projection differs from the jointly bound evidence.")
    for layer, source in bound_layers(fig):
        from .display_gaps import check_display

        check_display(layer, source)
        key = source["binding_id"]
        sources[key] = source
        layers[layer["id"]] = layer
        sid = source.get("sample_id")
        if (
            source["dataset_id"] != key
            or binding_key(key) not in fig["bindings"]
            or any(source.get(k) != layer.get(k) for k in ("sample_id", "specimen_id"))
        ):
            raise ValueError("Detached sample or specimen binding.")
        if "specimens" in source and "boxes" in source:
            boxes = fig["bindings"][binding_key(key)]["input"]["boxes"]
            for mark in layer["marks"]:
                if mark["type"] == "boxplot":
                    category = source["categories"][mark["position"] - 1]
                    if mark["summary"] != boxes[category] or source["boxes"] != boxes:
                        raise ValueError(
                            "Box projection differs from the supplied specimen summary."
                        )
        if "statistic_id" in source and records[source["statistic_id"]]["sample_id"] != sid:
            raise ValueError("Mismatched statistical group identity.")
        if "statistic_id" in source:
            record = records[source["statistic_id"]]
            for mark in layer["marks"]:
                if mark["type"] == "boxplot":
                    expected = bound_box(
                        record,
                        fig["bindings"][binding_key(key)]["input"],
                        layer.get("condition_name"),
                    )
                    if mark["summary"] != expected:
                        raise ValueError("Box projection differs from the supplied summary.")
        if not layer.get("visible", True):
            continue
        if layer["role"] == "media" or any(m["type"] == "scalar_grid" for m in layer["marks"]):
            continue
        members.setdefault(sid, []).append(layer["id"])
        if "link" not in source:
            apply_profile(layer, profiles.get(sid), spec["rendering_contract"], check=True, fig=fig)
    for source in list(sources.values()):
        if source.get("statistic_role") == "x_summary":
            for role in intervals.ROLES[1:]:
                name = source["statistic_id"] + ":" + role
                sources[name] = owners[name]
    if {binding_key(key) for key in sources} != fig["bindings"].keys():
        raise ValueError("Each declared binding must have an input source.")
    if sources.keys() != fig["datasets"].keys():
        raise ValueError("Every data binding must have an owner.")
    order = []
    for guide in spec["guides"]:
        if guide["scope"] != "figure" or not guide["visible"]:
            continue
        order = [layers[key]["sample_id"] for key in guide["order"]]
        if (
            guide["members"] != members
            or set(order) != members.keys()
            or len(set(order)) != len(order)
        ):
            raise ValueError("Shared legend coverage differs from the figure sample set.")
        labels = [profiles[k]["legend_label"] for k in order]
        if len(set(labels)) != len(labels) or any(
            guide["labels"][k] != label for k, label in zip(guide["order"], labels, strict=True)
        ):
            raise ValueError("Use distinct legend labels matching the sample contract.")
        rgb = [bytes.fromhex(profiles[k]["color"][1:]) for k in order]
        if any(dist(a, b) < 30 for a, b in combinations(rgb, 2)):
            raise ValueError("Shared sample colors are insufficiently distinguishable.")
    # Standalone category ticks can be hidden independently. Joint statistics
    # and shared views still require an ordered key when categories are hidden.
    if len(spec["views"]) == 1 and not order and not records:
        return
    for view in spec["views"]:
        for axis in view["axes"]:
            if (
                "coupled_x" in axis
                or "tick_labels" not in axis
                or axis.get("tick_labels_visible", True)
                and axis["visible"]
            ):
                continue
            if view.get("mirror_side") in ("left", "right"):
                # Both sets of ticks are checked against the shared central column above.
                continue
            groups = list(
                dict.fromkeys(
                    sources[layer["binding_id"]].get("statistic_id", layer["binding_id"])
                    for layer in view["layers"]
                )
            )
            ids = [
                records[g]["sample_id"] if g in records else sources[g].get("sample_id")
                for g in groups
            ]
            centers = [
                fig["datasets"][layer["dataset_id"]]["columns"]["x"]["values"]
                for layer in view["layers"]
            ]
            expected = {sid: i for i, sid in enumerate(order, 1)}
            positioned = all(
                all(x == expected.get(layer.get("sample_id")) for x in xs)
                for layer, xs in zip(view["layers"], centers, strict=True)
            )
            if not order or ids != order or len(axis["tick_labels"]) != len(ids) or not positioned:
                raise ValueError(
                    "Hidden categories must match the complete shared legend in order."
                )


def series_bindings(fig):
    """Only plain record series accept positional series or per-sample replacements."""
    return (
        len(fig["spec"]["views"]) == 1
        and not fig["statistics"]
        and not any(
            "category_slot" in s or s.get("record_selection") or "paper_table" in s
            for s in fig["sources"]
        )
        and all(
            meta["rule_id"] not in {"geometry", "media_view"} and key.startswith("source:")
            for key, meta in fig["bindings"].items()
        )
    )


@domains.scoped("doc")
def rebind(fig, doc, options, cache, *, incremental=False, selection=None):
    """Re-read each changed binding once and keep its references in every view."""
    cache["normalize_sample_ids"] = unified(fig["spec"]["rendering_contract"])
    if selection:
        from .revision import replace_selected

        hit, sample = selection
        return replace_selected(doc, fig, hit, options, sample, cache, allow_equal=incremental)
    if "bindings" not in options and not series_bindings(fig):
        if len(fig["bindings"]) != 1:
            raise ValueError("Use prepared.bindings to select sources by binding ID.")
        key, meta = next(iter(fig["bindings"].items()))
        raw = {k: v for k, v in options.items() if k not in ("script", "derived")}
        if meta["rule_id"] == "geometry":
            columns = dict(meta["input"]["columns"])
            for role in columns:
                if role in raw:
                    columns[role] = raw.pop(role)
            raw["columns"] = columns
        options = dict(
            bindings={key: raw}, **{k: options[k] for k in ("script", "derived") if k in options}
        )
    if "bindings" not in options:
        from .service import replace_series

        return replace_series(fig, doc, options, cache)
    only_keys(options, {"bindings", "script", "derived"})
    changes = options["bindings"]
    if not changes or set(changes) - fig["bindings"].keys():
        raise ValueError("Identify existing bindings for replacement.")
    candidate = deepcopy(fig)
    sources = {s["binding_id"]: s for s in candidate["sources"]}
    if series_bindings(fig):
        from .prepare import refresh_series

        if not incremental:
            raise ValueError("Use the series selectors or a selected sample for this rule.")
        for key, patch in changes.items():
            refresh_series(candidate, sources[key], patch, cache)
        validate_graph(candidate)
        fig.update(candidate)
        return
    effective = set()
    bound_boxes = {}
    for layer, source in bound_layers(candidate):
        if source.get("statistic_role") in ("summary", "replicates"):
            bound_boxes.setdefault(source["statistic_id"], []).append(layer)
    for key, change in changes.items():
        patch = change
        meta = candidate["bindings"][key]
        raw = deepcopy(meta["input"])
        if meta["rule_id"] == "geometry" and "mappings" in patch:
            if "columns" in patch:
                raise ValueError("Supply columns or mappings once.")
            patch = dict(patch)
            patch["columns"] = patch.pop("mappings")
        if "x_summary" in raw:
            only_keys(patch, set(intervals.ROLES))
            for role in intervals.ROLES:
                if "source" not in patch.get(role, {}):
                    raise ValueError("Rebind both summary/replicate pairs together.")
                raw[role].update(patch[role])
        elif "replicates" in raw or "summary" in raw:
            roles = raw.keys() & {"summary", "replicates"}
            only_keys(patch, roles | {"boxes"})
            for role in roles:
                if "source" not in patch.get(role, {}):
                    raise ValueError(
                        "Rebind summary and replicates together for a statistics binding."
                    )
                raw[role].update(patch[role])
            if "boxes" in patch:
                raw["boxes"] = deepcopy(patch["boxes"])
        else:
            raw.update(patch)
        if (
            "quality_flag" in raw
            and "quality_flag" not in patch
            and "quality_flag" in sources.get(key, {})
        ):
            raw["quality_flag"] = sources[key]["quality_flag"]["header"]
        if "derived" in patch and "derived" in meta["input"]:
            if patch["derived"].get("inputs") != meta["input"]["derived"]["inputs"]:
                raise ValueError("Use replace to change evidence inputs.")
        if "replicates" in raw and key in candidate["datasets"]:
            from .raincloud import rebind_specimens

            part = rebind_specimens(candidate, key, raw, patch, cache)
        elif "summary" in raw or "replicates" in raw:
            part = statistical_view(
                key,
                raw,
                dict(rule_id="categorical", bindings=[key]),
                fig["spec"]["rendering_contract"],
                cache,
                fig["sample_contract"],
                prior=fig["statistics"],
            )
        elif "density" in raw and "derived" in raw:
            from .raincloud import rebind_density

            part = rebind_density(candidate, key, raw, cache)
        elif meta["rule_id"] == "geometry":
            from .geometry import bind

            owner = sources[key]
            selected = raw
            if owner.get("record_selection") or "paper_table" in owner:
                # Old projects have no selection flag. Recheck the actual role on a
                # deliberate refresh, never on reopening or exporting a frozen figure.
                view, layer = next(
                    (view, layer)
                    for view in fig["spec"]["views"]
                    for layer in view["layers"]
                    if layer["binding_id"] == key
                )
                selected = _filter_records_bindings(
                    dict(bindings=[key], layers=[layer], coordinate=view.get("coordinate")),
                    {key: raw},
                    {(key, None): owner.get("paper_table")},
                    doc,
                    cache,
                    replay=owner.get("record_selection", False),
                )[key]
            ds, src = bind(key, selected, raw["columns"], cache, trace="quality_flag" in owner)
            previous = fig["datasets"][key]["provenance"]["sources"][0]["table_selection"]
            updated = ds["provenance"]["sources"][0]["table_selection"]
            if previous.get("sample_value") != updated.get("sample_value"):
                raise ValueError("The sample row changed. Review the binding before replacement.")
            part = dict(datasets={key: ds}, sources=[src])
            for layer, _ in bound_layers(candidate):
                if layer["dataset_id"] == key and "bin_width" in src:
                    for m in layer["marks"]:
                        if m["type"] == "bar":
                            m["width_data"] = src["bin_width"]
                if layer["dataset_id"] == key and "text" in ds["columns"]:
                    for m in layer["marks"]:
                        if m["type"] == "text":
                            m["labels"] = [
                                src["dictionaries"]["text"][i]
                                for i in ds["columns"]["text"]["values"]
                            ]
                            m["text"] = m["labels"][0]
        else:
            component_options = dict(rule_id=meta["rule_id"], bindings=[key])
            split = any(
                "category_slot" in src and binding_key(k) == key for k, src in sources.items()
            )
            ordered = meta["rule_id"] == "categorical" and any(
                binding_key(src["binding_id"]) == key
                and "categories" in src
                and any(m["type"] == "line" for m in layer["marks"])
                for layer, src in bound_layers(fig)
            )
            if split or ordered:
                layer = next(
                    layer
                    for layer, src in bound_layers(fig)
                    if binding_key(src["binding_id"]) == key
                )
                kinds = {m["type"] for m in layer["marks"]}
                if layer.get("connected"):
                    component_options["connect"] = True
                if ordered:
                    component_options["marks"] = "point_line" if "point" in kinds else "line"
                else:
                    component_options["marks"] = (
                        "box" if "boxplot" in kinds else "bar" if "bar" in kinds else "point"
                    )
                if "boxplot" in kinds and "condition" in raw:
                    boxes = {}
                    for source in sources.values():
                        if binding_key(source["binding_id"]) == key:
                            boxes.setdefault(source["condition"], {}).update(source["boxes"])
                    component_options["boxes"] = boxes
            if key in sources and sources[key].get("record_selection"):
                layer = next(layer for layer, src in bound_layers(fig) if src["binding_id"] == key)
                if {m["type"] for m in layer["marks"]} <= {"point", "errorbar"}:
                    component_options["marks"] = "point"
            rebind_named = (
                {(key, None): sources[key]["paper_table"]}
                if key in sources and sources[key].get("paper_table")
                else {}
            )
            part = _component(
                component_options,
                {key: raw},
                fig["sample_contract"],
                doc,
                cache,
                fig["spec"]["rendering_contract"],
                named=rebind_named,
                replay=sources.get(key, {}).get("record_selection", False),
            )
            if split or ordered:
                from .categories import inherit_samples

                inherit_samples(part, fig["sample_contract"])
        if {s for s in sources if binding_key(s) == key} != part["datasets"].keys():
            raise ValueError("Changing group coverage requires a new declaration.")
        if (
            incremental
            and all(
                candidate["datasets"][ds_id]["columns"] == new_data["columns"]
                and all(
                    candidate["datasets"][ds_id]["provenance"]["sources"][0][field]
                    == new_data["provenance"]["sources"][0][field]
                    for field in ("rows", "column_indices")
                )
                for ds_id, new_data in part["datasets"].items()
            )
            and all(
                all(
                    src.get(field) == sources[src["binding_id"]].get(field)
                    for field in (
                        "sample_id",
                        "specimen_id",
                        "condition",
                        "raw_y",
                        "quality_flag",
                        "dictionaries",
                        "categories",
                        "series_role",
                    )
                )
                for src in part["sources"]
            )
            and all(
                record == candidate["statistics"][group]
                for group, record in part.get("statistics", {}).items()
            )
        ):
            continue
        effective.add(key)
        for src in part["sources"]:
            k = src["binding_id"]
            if any(
                src.get(f) != sources[k].get(f)
                for f in (
                    "sample_id",
                    "specimen_id",
                    "condition",
                    "y_quantity",
                    "categories",
                    "series_role",
                )
            ):
                raise ValueError(
                    "A replacement must preserve group order, identities and quantities."
                )
            old = candidate["datasets"][k]["columns"]
            new = part["datasets"][k]["columns"]
            if new.keys() != old.keys() or any(new[c]["unit"] != old[c]["unit"] for c in new):
                raise ValueError("Preserve bound columns and units.")
            if "z" in new:
                from .figure import grid_values

                if new["z"]["label"] != old["z"]["label"]:
                    raise ValueError("Preserve the scalar field quantity.")
                for layer, _ in bound_layers(candidate):
                    if layer["dataset_id"] != k:
                        continue
                    for mark in layer["marks"]:
                        if mark["type"] != "scalar_grid":
                            continue
                        grid = grid_values(
                            new, sparse=True, profiles=layer["mapping_semantics"]["y"] == "category"
                        )
                        if any(mark["grid"][t] != grid[t] for t in ("x_values", "y_values")):
                            raise ValueError(
                                "Changing spatial grid axes requires a new declaration."
                            )
                        mark["grid"] = grid
                        if mark["automatic_color_range"]:
                            values = [v for v in new["z"]["values"] if v is not None]
                            mark["color_range"] = [min(values), max(values)]
            for layer, _ in bound_layers(candidate):
                if layer["dataset_id"] == k and "point_labels" in layer:
                    config = layer["point_labels"]
                    configure_labels(
                        layer,
                        src,
                        new,
                        dict(
                            point_labels={
                                field: config[field] for field in ("mode", "font_size_pt")
                            }
                        ),
                    )
            from .display_gaps import preserve_status

            preserve_status(sources[k], src)
            if src.get("record_selection"):
                _freeze_selection(raw, src, part["datasets"][k])
            sources[k].update(src)
        candidate["datasets"].update(part["datasets"])
        for group, record in part.get("statistics", {}).items():
            if any(
                record.get(k) != candidate["statistics"][group].get(k)
                for k in ("condition", "component", "quantity")
            ):
                raise ValueError("Changing group keys requires a new declaration.")
            if (
                "boxes" in raw
                and "boxes" not in patch
                and record["values"] != candidate["statistics"][group]["values"]
            ):
                raise ValueError("Supply updated external boxes with changed specimens.")
            for layer in bound_boxes.get(group, ()):
                for mark in layer["marks"]:
                    if mark["type"] == "boxplot":
                        mark["summary"] = deepcopy(
                            bound_box(record, raw, sources[group + ":summary"].get("condition"))
                        )
            candidate["statistics"][group] = record
        meta["input"] = _portable(raw)
    if "script" in options:
        candidate["script"] = archive_script(doc, options["script"], cache)
    from .geometry import lineage

    for view in candidate["spec"]["views"]:
        if "radial_scaling" in view.get("coordinate", {}):
            from sciplot_core.plot_grammar.sectors import partition

            partition(view, candidate["datasets"], refresh=True)
    # Discovering a changed external output on disk does not certify its derivation.
    lineage(candidate, set() if incremental else effective, reviews=options.get("derived", {}))
    validate_graph(candidate)
    fig.update(candidate)


def restyle_profiles(fig, doc, changed):
    spec = fig["spec"]
    contract = spec["rendering_contract"]
    fresh = _contract({}, doc, contract)
    profiles = fig["sample_contract"]
    used = {s.get("sample_id") for s in fig["sources"]}
    targets = {
        k for k in changed & profiles.keys() & used if profiles[k]["origin"] == "paper.samples"
    }
    labels = {}
    for sid in targets:
        old = profiles[sid]
        labels[old["category_label"]] = fresh[sid]["category_label"]
        profiles[sid] = fresh[sid]
    for layer, src in bound_layers(fig):
        sid = src.get("sample_id")
        if sid not in targets:
            continue
        style = profiles[sid]
        apply_profile(layer, style, contract, fig=fig)
        if "condition" in src or panel_owns(fig, layer, "label"):
            continue
        if "specimen_id" not in layer:
            layer["label"] = layer["legend"]["label"] = style["legend_label"]
        for guide in spec["guides"]:
            if layer["id"] in guide.get("labels", {}):
                guide["labels"][layer["id"]] = style["legend_label"]
    for view in spec["views"]:
        for axis in view["axes"]:
            if "tick_labels" in axis:
                axis["tick_labels"] = [labels.get(x, x) for x in axis["tick_labels"]]
