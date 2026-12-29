"""Bind external distribution evidence. Density is never estimated by the renderer."""

from sciplot_core.rendering_contract.registry import ink
from copy import deepcopy
from itertools import pairwise
from math import isclose
from statistics import mean

from sciplot_core.rendering_contract.quantities import canonical_unit, header, unit_suffix
from . import categories
from .prepare import only_keys
from .statistical_binding import _rows, source, statistical_view
from .tables import index_for, number, snapshot


def normalize(req):
    """Split a nested density input into its own hash-checked derived binding."""
    single = (
        req.get("rule_id") in ("raincloud_distribution", "half_box_beeswarm", "raincloud")
        or "raincloud" in req
        or req.get("marks") in ("raincloud", "half_box_beeswarm")
    )
    if single and "views" not in req and "replicates" in req:
        key = req.pop("binding_id", "observations")
        raw = {
            k: req.pop(k)
            for k in ("replicates", "summary", "boxes", "quantity", "unit", "density", "order", "n")
            if k in req
        }
        top = {
            k: req.pop(k)
            for k in ("name", "panel_size", "min_width_mm", "script", "samples")
            if k in req
        }
        req = dict(top, bindings={key: raw}, views=[dict(req, id="main", bindings=[key])])
    if req.get("schema_version") == 4 or not isinstance(req.get("views"), list):
        return req
    clouds = {}
    for view in req["views"]:
        if not isinstance(view, dict):
            continue
        mode = view.get("rule_id")
        if mode in ("raincloud_distribution", "half_box_beeswarm", "raincloud"):
            view["rule_id"] = "categorical"
            view.setdefault("raincloud", dict(enabled=True))
        if view.get("marks") in ("raincloud", "half_box_beeswarm"):
            mode = view.pop("marks")
            view.setdefault("raincloud", dict(enabled=True))
        if "raincloud" not in view:
            continue
        config = view["raincloud"]
        if config == "half_box_beeswarm":
            mode = config
            config = view["raincloud"] = dict(enabled=True)
        if not isinstance(config, dict):
            raise ValueError("Supply raincloud enabled and optional fill_opacity.")
        only_keys(config, {"enabled", "fill_opacity", "density"})
        if config.get("enabled") is False:
            del view["raincloud"]
            continue
        if (
            config.get("enabled") is not True
            or view.get("rule_id") != "categorical"
            or len(view.get("bindings", [])) != 1
        ):
            raise ValueError("Use raincloud with one categorical replicate binding.")
        key = view["bindings"][0]
        raw = req["bindings"][key]
        specs = [item.pop("density") for item in (raw, view, config) if "density" in item]
        if "boxes" in view:
            if "boxes" in raw:
                raise ValueError("Supply external boxes only once.")
            raw["boxes"] = view.pop("boxes")
        if not specs and key in clouds and mode != "half_box_beeswarm":
            specs = [clouds[key]]
        if specs:
            if len(specs) != 1 or mode == "half_box_beeswarm":
                raise ValueError("Use one external density table for a full raincloud.")
            density = specs[0]
            name = key + "_density"
            if isinstance(density, str):
                name = density
            elif not isinstance(density, dict) or name in req["bindings"]:
                raise ValueError("Declare density once, using a unique binding.")
            else:
                req["bindings"][name] = density
            clouds[key] = name
            view["bindings"].append(name)
        view.setdefault("legend", False)
    return req


def _replicates(key, raw, options, contract, cache):
    only_keys(raw, {"quantity", "unit", "replicates", "boxes", "order"})
    reps = raw["replicates"]
    if not {"sample_id", "specimen_id", "value"} <= reps.keys():
        raise ValueError("Bind sample_id, specimen_id and value to real specimens.")
    unit = canonical_unit(raw["unit"])
    title, inline = header(raw["quantity"])
    if inline is not None and canonical_unit(inline) != unit:
        raise ValueError("Conflicting units in the distribution quantity and binding.")
    samples = {}
    for _, columns, _, r in _rows(reps, ("specimen_id", "value"), unit, cache):
        indices = columns
        group = samples.setdefault(r["sample_id"], {})
        if r["specimen_id"] in group:
            raise ValueError("Use distinct specimen IDs per sample.")
        group[r["specimen_id"]] = r["value"]
    boxes = raw.get("boxes", {})
    if (
        not samples
        or set(boxes) != set(samples)
        or list(samples) != raw.get("order", list(samples))
    ):
        raise ValueError(
            "Match external boxes and sample order to the specimens. Use boxes keyed by sample ID with numeric whisker_low, q1, median, q3, whisker_high values, not CSV selectors."
        )
    for sid, group in samples.items():
        values = list(group.values())
        summary = boxes[sid]
        fields = ("whisker_low", "q1", "median", "q3", "whisker_high")
        if not isinstance(summary, dict) or not set(fields) <= summary.keys() or len(group) < 2:
            raise ValueError("Supply one external box per sample with at least two specimens.")
        limits = [min(values), *(summary[field] for field in fields), max(values)]
        if not all(a <= b for a, b in pairwise(limits)) or (
            "mean" in summary
            and not isclose(summary["mean"], mean(values), rel_tol=1e-12, abs_tol=1e-14)
        ):
            raise ValueError("External box differs from the bound specimens.")
    bound = {k: v for k, v in reps.items() if k in ("source", "sheet", "sha256")}
    bound.update(x=reps["sample_id"], y=reps["value"], y_quantity=title, y_unit=unit, boxes=boxes)
    opts = dict(options, marks="box", bindings=[key])
    opts.setdefault("y_label", title + unit_suffix(unit))
    result = categories.component(opts, {key: bound}, contract, cache)
    ds = result["datasets"][key]
    ds["provenance"]["sources"][0]["column_indices"]["specimen_id"] = indices["specimen_id"]
    result["sources"][0]["specimens"] = {sid: list(group) for sid, group in samples.items()}
    return result, list(samples)


def _density(key, raw, samples, upstream, quantity, unit, cache):
    only_keys(raw, {"source", "sheet", "sha256", "sample_id", "value", "density", "derived"})
    if not {"sample_id", "value", "density"} <= raw.keys() or upstream not in raw.get(
        "derived", {}
    ).get("inputs", []):
        raise ValueError(
            "External density requires sample_id, value, density and derived inputs referencing the specimens."
        )
    table = snapshot(raw["source"], raw.get("sheet"), cache)
    if raw.get("sha256", table.sha256) != table.sha256:
        raise ValueError("External density digest differs.")
    ids = {k: index_for(table.headers, raw[k]) for k in ("sample_id", "value", "density")}
    if len(set(ids.values())) != 3:
        raise ValueError("Bind three distinct density columns.")
    title, u = header(table.headers[ids["value"]])
    if u and canonical_unit(u) != unit:
        raise ValueError("Density value units must match the specimens.")
    values, slots, densities = [], [], []
    last = {}
    for row, record in enumerate(table.rows[1:], 1):
        sid = str(record[ids["sample_id"]]).strip()
        value = number(record[ids["value"]], row, ids["value"])
        density = number(record[ids["density"]], row, ids["density"])
        if sid not in samples or density < 0 or sid in last and value <= last[sid]:
            raise ValueError("Match density samples, increasing values and nonnegative density.")
        last[sid] = value
        slots.append(samples.index(sid) + 1)
        values.append(value)
        densities.append(density)
    if set(last) != set(samples):
        raise ValueError("Require external density for each sample.")
    cols = dict(
        x=dict(label="Sample", unit="", values=slots),
        y=dict(label=title, unit=unit, values=values),
        density=dict(label="Relative density", unit="", values=densities),
    )
    ds, src = source(
        table,
        ids,
        list(range(1, len(slots) + 1)),
        key,
        cols,
        dict(sample_id=key),
        quantity,
        raw,
        None,
        None,
    )
    for field in ("sample_id", "statistic_id", "statistic_role"):
        del src[field]
    return ds, src


def component(options, bindings, profiles, contract, cache):
    opts = dict(options)
    settings = opts.pop("raincloud")
    key, *density = opts["bindings"]
    opts["bindings"] = [key]
    opacity = settings.get("fill_opacity", 0.34)
    if type(opacity) not in (int, float) or not 0 < opacity <= 0.45:
        raise ValueError("Use raincloud fill_opacity in (0, 0.45].")
    raw = bindings[key]
    if "replicates" not in raw:
        raise ValueError("Use real replicates with external boxes.")
    if "summary" in raw:
        opts["projection"] = dict(bar=False, errorbar=False, box=True, points=True)
        result = statistical_view(key, raw, opts, contract, cache, profiles)
        samples = [r["sample_id"] for r in result["statistics"].values()]
        if len(samples) != len(set(samples)):
            raise ValueError("Use a single distribution per sample.")
    else:
        result, samples = _replicates(key, raw, opts, contract, cache)
    view = result["spec"]["views"][0]
    for layer in view["layers"]:
        for mark in layer["marks"]:
            if mark["type"] == "point":
                layer.update(point_dodge="beeswarm_right", swarm_start=0.14 if density else 0.08)
            if mark["type"] == "boxplot":
                mark.update(
                    width_data=0.13 if density else 0.19, category_offset=0 if density else -0.16
                )
        layer["z_order"] += 1
    if density:
        name = density[0]
        ds, src = _density(
            name,
            bindings[name],
            samples,
            key,
            result["sources"][0]["y_quantity"],
            result["spec"]["scales"][1]["unit"],
            cache,
        )
        result["datasets"][name] = ds
        result["sources"].append(src)
        layer = deepcopy(view["layers"][0])
        view["layers"].insert(
            0,
            dict(
                id="layer:" + name,
                binding_id=name,
                dataset_id=name,
                role="geometry",
                x_scale=layer["x_scale"],
                y_scale=layer["y_scale"],
                mapping_semantics=layer["mapping_semantics"],
                mappings=dict(x="x", y="y"),
                marks=[
                    dict(
                        type="polygon",
                        style=dict(
                            fill_opacity=opacity,
                            border_width_pt=ink(contract, "guide.line_width_pt", 0.45),
                        ),
                    )
                ],
                half_density=True,
                style={},
                z_order=0,
                visible=True,
                label="Density",
                legend=dict(visible=False, label="Density"),
            ),
        )
    return result


def rebind_specimens(fig, key, raw, patch, cache):
    from sciplot_core.plot_grammar.views import bound_layers

    result, samples = _replicates(
        key, raw, dict(rule_id="categorical"), fig["spec"]["rendering_contract"], cache
    )
    if (
        "boxes" not in patch
        and result["datasets"][key]["columns"] != fig["datasets"][key]["columns"]
    ):
        raise ValueError("Supply updated external boxes with changed specimens.")
    for layer, _ in bound_layers(fig):
        if layer["dataset_id"] == key:
            for m in layer["marks"]:
                if m["type"] == "boxplot":
                    m["summary"] = deepcopy(raw["boxes"][samples[m["position"] - 1]])
    return result


def rebind_density(fig, key, raw, cache):
    from .view_graph import binding_key

    upstream = next(
        k for k in raw["derived"]["inputs"] if "replicates" in fig["bindings"][k]["input"]
    )
    observed = fig["bindings"][upstream]["input"]
    sources = [s for s in fig["sources"] if binding_key(s["binding_id"]) == upstream]
    samples = sources[0].get("categories") or [
        s["sample_id"] for s in sources if s["statistic_role"] == "replicates"
    ]
    ds, src = _density(
        key,
        raw,
        samples,
        upstream,
        sources[0]["y_quantity"],
        canonical_unit(observed["unit"]),
        cache,
    )
    return dict(datasets={key: ds}, sources=[src])
