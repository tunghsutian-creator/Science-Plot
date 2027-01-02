"""Sample slots, stacked endpoints and derived marks. Keep tables in measurement space."""

from sciplot_core.plot_grammar.views import bound_layers
from copy import deepcopy

from sciplot_core.rendering_contract.registry import contract_value, render_value, unified
from sciplot_core.rendering_contract.projection import specimen_style, tint
from .panel import render_rules


def slots(records, links, columns, cats, kind, contract=None):
    samples = list(dict.fromkeys(r["sample_id"] for r in records))
    if any("component" in s for s in links):
        parts = [s.get("component") for s in links]
        if None in parts or any(
            [
                s.get("component")
                for s, r in zip(links, records, strict=True)
                if r["sample_id"] == sid
            ]
            != list(dict.fromkeys(parts))
            for sid in samples
        ):
            raise ValueError("Use the same ordered components for every sample.")
    if kind == "box" or len(records) == len(samples):
        return cats
    keys = list(dict.fromkeys(s.get("component", s["condition"]) for s in links))
    if None in keys or len(keys) < 2:
        raise ValueError("Name every condition or component in a cluster.")
    for record, link, col in zip(records, links, columns, strict=True):
        i = samples.index(record["sample_id"]) + 1
        j = keys.index(link.get("component", link["condition"]))
        stack = "component" in link and "bounds" not in link
        if stack and ("y_low" in col or kind != "bar"):
            raise ValueError("Stack components require single bars, or explicit absolute bounds.")
        step = min(0.76 / len(keys), 0.08 * len(samples))
        if kind == "bar" and not stack and unified(contract):
            step = 0.76 / len(keys)
        if kind == "point":
            step = 0.10 if link.get("show_values") else 0 if link.get("connect") else 0.055
        link.update(slot=i, part=j, parts=len(keys), stacked=stack)
        col["x"]["values"] = [i if stack else i + step * (j - (len(keys) - 1) / 2)]
    return samples


def style_parts(link, color, contract):
    if link.get("stacked") or "component" in link:
        strength = contract_value("bar.stack_tint", contract)
        return tint(color, strength * link.get("part", 0) / max(1, link.get("parts", 1) - 1))
    return color


def _statistics(fig, source):
    yield from source.get("statistics", {}).values()
    if sid := source.get("statistic_id"):
        yield fig["statistics"][sid]
    if "mean_evidence" in source:
        yield source["mean_evidence"]


def _has_negative(ys, records):
    # Error endpoints are derived intervals, never measured observations.
    return any(y is not None and y < 0 for y in ys) or any(
        y < 0 for record in records for y in record.get("values", [])
    )


def resolve_error_floors(fig):
    """Persist a display policy at fit time. Old saved figures replay unchanged."""
    from math import isclose

    spec = fig["spec"]
    if not unified(spec.get("rendering_contract")):
        return
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    for scale in spec["scales"]:
        if scale["dimension"] != "y":
            continue
        rule = scale["domain_rule"]["minimum"]
        # An automatic domain needs the full interval, even with a zero bar baseline.
        eligible = scale["transform"] == "linear" and rule.get("value") == 0
        crossing = []
        for view in spec["views"]:
            for layer in view["layers"]:
                if layer["y_scale"] != scale["id"] or layer["role"] != "measurement":
                    continue
                marks = {m["type"]: m for m in layer["marks"]}
                error = marks.get("errorbar", {})
                error.pop("clip_at_zero", False)
                if not eligible or not layer.get("visible", True):
                    continue
                key = layer["dataset_id"]
                source = sources[key]
                cols = fig["datasets"][key]["columns"]
                ys = cols.get("y", {}).get("values", [])
                if _has_negative(ys, _statistics(fig, source)):
                    eligible = False
                    continue
                if not error or "bar" not in marks or "stack_bars" in view:
                    continue
                if not {"y_low", "y_high"} <= cols.keys() or marks["bar"].get("baseline") != 0:
                    continue
                below = [
                    (lo, y, hi)
                    for lo, y, hi in zip(
                        cols["y_low"]["values"], ys, cols["y_high"]["values"], strict=True
                    )
                    if lo is not None and lo < 0
                ]
                if below and all(isclose(y - lo, hi - y) for lo, y, hi in below):
                    crossing.append(error)
        if eligible:
            for error in crossing:
                error["clip_at_zero"] = True


def clipped_errors(spec):
    return {
        layer["dataset_id"]
        for view in spec["views"]
        for layer in view["layers"]
        if any(m.get("clip_at_zero") for m in layer["marks"])
    }


# Reissue these scale-dependent notices when an accepted panel is renamed.
BAR_NOTICE_CODES = {
    "nonnegative_error_clipped",
    "skewed_nonnegative_dispersion",
    "nonnegative_bar_negative_axis",
}


def clipping_notices(fig):
    by_unit = {}
    for key in sorted(clipped_errors(fig["spec"])):
        col = fig["datasets"][key]["columns"]["y_low"]
        low = min(v for v in col["values"] if v is not None)
        unit = col["unit"]
        by_unit[unit] = min(low, by_unit.get(unit, low))
    for unit, minimum in by_unit.items():
        yield dict(
            code="nonnegative_error_clipped",
            panels=[fig["name"]],
            minimum=minimum,
            unit=unit,
            message=(
                f"Lower error bars reach {minimum:g} {unit} and are clipped at zero for display. "
                "Source bounds are unchanged. A negative bound does not imply a negative "
                "observation. With replicates, consider box + points to show the distribution."
            ),
        )


def _dispersion(record):
    # Only a verified sample SD supports this comparison. Do not guess from
    # symmetric endpoints, SEM, or a single table without the replicate binding.
    if "sd" not in record or not record.get("values"):
        return None
    n = len(record["values"])
    mean, sd = record["mean"], record["sd"]
    if sd > mean or (n >= 3 and mean > 0 and sd > 0.40 * mean):
        return dict(
            **{k: record[k] for k in ("sample_id", "condition", "component") if k in record},
            n=n,
            mean=mean,
            sd=sd,
            mean_minus_sd=mean - sd,
            cv=sd / mean if mean else None,
        )
    return None


def _zero_based_quantity(scale):
    from sciplot_core.rendering_contract.quantities import catalog, header
    from .contracts import quantity

    # Resolve the quantity, never classify by unit alone (e.g. signed changes in MPa).
    key = quantity("categorical", header(scale["quantity"])[0], scale["unit"])
    dimension = catalog()["definitions"].get(key, {}).get("dimension")
    if dimension in {"mass", "area", "density", "cell_density", "stress_modulus"}:
        return True
    return key in {
        "length",
        "area",
        "line_length",
        "equivalent_diameter",
        "cell_diameter",
        "mass",
        "density",
        "strength",
        "stress_at_break",
        "tensile_stress_at_break",
        "impact",
        "impact_strength",
        "elongation",
        "modulus",
        "compressive_modulus",
        "energy",
        "specific_energy",
        "energy_density",
        "toughness",
        "tensile_toughness",
        "specific_tensile_toughness",
    }


def bar_notices(fig):
    """Review a visible bar's response scale, including its hidden replicates."""
    yield from clipping_notices(fig)
    spec = fig["spec"]
    if not unified(spec.get("rendering_contract")):
        return
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    by_scale = {}
    for view in spec["views"]:
        if "stack_bars" in view or view.get("zoom_of"):
            continue
        dim = "x" if view.get("orientation") == "horizontal_bars" else "y"
        for layer in view["layers"]:
            if layer.get("visible", True) and layer["role"] == "measurement":
                by_scale.setdefault(layer[dim + "_scale"], []).append(layer)
    for scale in spec["scales"]:
        layers = by_scale.get(scale["id"], [])
        bars = {layer["id"] for layer in layers if any(m["type"] == "bar" for m in layer["marks"])}
        if not bars:
            continue
        groups = []
        negative = False
        bounded = _zero_based_quantity(scale)
        for layer in layers:
            key = layer["dataset_id"]
            records = list(_statistics(fig, sources[key]))
            ys = fig["datasets"][key]["columns"].get("y", {}).get("values", [])
            if _has_negative(ys, records):
                # A small zero offset affects only the advisory. The domain and
                # uncertainty caps always retain genuine negative readings.
                negative = True
                samples = [r["values"] for r in records if r.get("values")] or [
                    [v for v in ys if v is not None]
                ]
                if not bounded or any(min(v) < -0.05 * max(v) for v in samples):
                    break
            if layer["id"] in bars:
                groups.extend(info for r in records if (info := _dispersion(r)))
        else:
            context = dict(panels=[fig["name"]], scale_id=scale["id"], unit=scale["unit"])
            if groups:
                yield dict(
                    code="skewed_nonnegative_dispersion",
                    **context,
                    groups=groups,
                    message=(
                        "Mean − SD falls below zero or SD/mean exceeds 0.40 with n ≥ 3. "
                        "Consider box + points from the same replicates to show the distribution."
                        + (
                            " Small negative readings are retained. Check the instrument zero."
                            if negative
                            else ""
                        )
                    ),
                )
            floor = scale["domain_rule"]["minimum"]
            if not negative and bounded and floor["mode"] == "fixed" and floor["value"] < 0:
                yield dict(
                    code="nonnegative_bar_negative_axis",
                    **context,
                    minimum=floor["value"],
                    quantity=scale["quantity"],
                    message=(
                        "The selected axis extends below zero while the observations are "
                        "nonnegative. For a zero-bounded quantity, consider a zero baseline "
                        "if the extension serves only to show an error bar. Keep the chosen "
                        "range when signed values or comparisons warrant it."
                    ),
                )


def _connected_runs(points):
    """Break a path at every absent category, including individually hidden means."""
    run = []
    for slot, owner, x, y, color in sorted(points, key=lambda point: point[0]):
        if run and slot != run[-1][0] + 1:
            if len(run) > 1:
                yield run
            run = []
        run.append((slot, owner, x, y, color))
    if len(run) > 1:
        yield run


def drawing(fig, *, fitting=False):
    from .display_gaps import project as project_gaps

    spec, data = project_gaps(fig, *render_rules(fig))
    if floors := clipped_errors(spec):
        data = dict(data)
        for key in floors:
            cols = data[key]["columns"]
            low = cols["y_low"]
            display = dict(
                low, values=[max(0.0, y) if y is not None else None for y in low["values"]]
            )
            data[key] = dict(data[key], columns=dict(cols, y_low=display))
    if any("coordinate" in v for v in spec["views"]):
        from sciplot_core.plot_grammar.coordinate_views import project_views

        spec, data = deepcopy(spec), deepcopy(data)
        project_views(spec, data)
    if any("upper" in ds["columns"] for ds in data.values()):
        data = deepcopy(data)
        for ds in data.values():
            cols = ds["columns"]
            if "upper" not in cols:
                continue
            high = cols["upper"]
            low = cols["y"]
            if high["unit"] != low["unit"] or any(
                a > b for a, b in zip(low["values"], high["values"], strict=True)
            ):
                raise ValueError("Polygon envelope must have ordered bounds in the same unit.")
            values = low["values"] + high["values"][::-1]
            for col in cols.values():
                col["values"] = col["values"] + col["values"][::-1]
            low["values"] = values
    if any("stack_bars" in v for v in spec["views"]):
        from sciplot_core.plot_grammar.stacked_bars import project

        spec = deepcopy(spec)
        for view in spec["views"]:
            if "stack_bars" in view:
                project(view, data, fitting=fitting)
    if any("paired_labels" in layer for v in spec["views"] for layer in v["layers"]):
        from .categories import paired_points

        spec = deepcopy(spec)
        paired_points(spec)
    sources = fig["sources"]
    if not any(
        layer.get("connected") for view in spec["views"] for layer in view["layers"]
    ) and not any(
        any(s.get("link", {}).get(k) for k in ("stacked", "show_values", "connect"))
        for s in sources
    ):
        return spec, data
    spec, data = deepcopy(spec), dict(data)
    from sciplot_core.plot_grammar.mark_geometry import data_coordinates
    from sciplot_core.plot_grammar.views import ownership

    heights, paths, stack_tops = {}, {}, {}

    def auxiliary(layer, kind, x, y, **style):
        view = ownership(spec, layer["id"])
        layers = view["layers"]
        prefix = "aux" if len(spec["views"]) == 1 else "aux:" + view["id"]
        key = f"{prefix}:{len(layers)}"
        columns = data[layer["dataset_id"]]["columns"]
        cols = {
            k: dict(label=k, unit=columns[layer["mappings"][k]]["unit"], values=v)
            for k, v in (("x", x), ("y", y))
        }
        data[key] = dict(
            id=key,
            columns=cols,
            provenance=deepcopy(data[layer["dataset_id"]]["provenance"]),
        )
        base = {k: layer[k] for k in ("mapping_semantics", "x_scale", "y_scale", "style", "label")}
        layers.append(
            dict(
                base,
                id=key,
                dataset_id=key,
                binding_id=layer["binding_id"],
                mappings=dict(x="x", y="y"),
                role="guide",
                z_order=-len(layers) if kind == "point" else -1,
                legend=dict(visible=False, label=""),
                marks=[dict(id=key + ":mark", type=kind, style=style)],
            )
        )

    for layer, src in list(bound_layers(dict(fig, spec=spec))):
        view = ownership(spec, layer["id"])
        link = src.get("link", {})
        key = src["dataset_id"]
        col = data[key]["columns"]
        x, y = (col[k]["values"] for k in "xy")
        if link.get("stacked") and "stack_component" not in layer:
            if y[0] < 0:
                raise ValueError("Stack components must be nonnegative.")
            mark = layer["marks"][0]
            base = heights.get(x[0], 0.0)
            if not fitting and mark["baseline"] != base:
                raise ValueError("Inconsistent stack baseline.")
            if y[0] > 0:
                if x[0] in stack_tops:
                    stack_tops[x[0]]["stack_inner"] = True
                layer["stack_inner"] = False
                stack_tops[x[0]] = layer
            mark["baseline"] = base
            heights[x[0]] = base + y[0]
            data[key] = deepcopy(data[key])
            data[key]["columns"]["y"]["values"] = [heights[x[0]]]
        if link.get("connect") or layer.get("connected"):
            if not layer.get("visible", True):
                continue
            # A box anchor is its declared median. Its scattered points are never anchors.
            anchor = next(
                (m for m in layer["marks"] if m["type"] in ("boxplot", "bar", "point")),
                None,
            )
            if anchor is None or not anchor.get("visible", True):
                continue
            box = anchor["type"] == "boxplot"
            if (not box and len(x) != 1) or link.get("stacked"):
                raise ValueError("Connect requires one center per sample and condition.")
            style = anchor["style"]
            color = style.get(
                "marker_color", style.get("border_color", layer.get("local_color", "#777777"))
            )
            if not spec.get("publication_spacing"):
                color = "#777777"
            condition = link.get("condition", src.get("condition"))
            group = fig.get("statistics", {}).get(src.get("statistic_id"), {})
            identity = (
                view["id"],
                layer["x_scale"],
                layer["y_scale"],
                condition,
                group.get("component"),
            )
            path = paths.setdefault(identity, [])
            if box:
                position = dict(
                    x=[anchor["position"] + layer.get("category_offset", 0)],
                    y=[anchor["summary"]["median"]],
                )
            else:
                position = data_coordinates(data, layer)
            slot = (
                link.get("slot", x[0])
                if "category" in layer["mapping_semantics"].values()
                else len(path)
            )
            # Preserve the original guide template for single-view linked plots.
            template = (
                view["layers"][0] if link.get("connect") and len(spec["views"]) == 1 else layer
            )
            path.append((slot, template, position["x"][0], position["y"][0], color))
        if link.get("show_values"):
            if "statistics" not in src:
                raise ValueError("Specimen points require mean, sd and individual value records.")
            v = src["statistics"][src["sample_id"]]["values"]
            xx = [x[0]] * len(v)
            point = layer["marks"][0]["style"]
            contract = spec.get("rendering_contract")
            style = specimen_style(contract)
            color = point.get("marker_color", "#555555")
            if link.get("connect"):
                style.update(
                    marker=point["marker"],
                    marker_opacity=1.0,
                    marker_color=tint(color, contract_value("specimen.tint", contract)),
                )
            else:
                style.update(
                    marker_color=color, marker_opacity=render_value("specimen.opacity", contract)
                )
            auxiliary(
                layer,
                "point",
                xx,
                v,
                **style,
            )
            view["layers"][-1]["specimens"] = True
    for points in paths.values():
        for run in _connected_runs(points):
            _, owners, x, y, colors = zip(*run, strict=True)
            auxiliary(
                owners[0],
                "line",
                list(x),
                list(y),
                line_color=colors[0] if len(set(colors)) == 1 else "#777777",
                line_style="solid",
            )
    return spec, data
