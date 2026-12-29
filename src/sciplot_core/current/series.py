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
        automatic = rule["mode"] == "auto_zero_if_nonnegative"
        eligible = scale["transform"] == "linear" and (automatic or rule.get("value") == 0)
        crossing = []
        for view in spec["views"]:
            for layer in view["layers"]:
                if layer["y_scale"] != scale["id"] or layer["role"] != "measurement":
                    continue
                marks = {m["type"]: m for m in layer["marks"]}
                error = marks.get("errorbar", {})
                prior = error.pop("clip_at_zero", False)
                if not eligible or not layer.get("visible", True):
                    continue
                key = layer["dataset_id"]
                source = sources[key]
                cols = fig["datasets"][key]["columns"]
                records = list(source.get("statistics", {}).values())
                if sid := source.get("statistic_id"):
                    records.append(fig["statistics"][sid])
                if "mean_evidence" in source:
                    records.append(source["mean_evidence"])
                ys = cols.get("y", {}).get("values", [])
                if any(y is not None and y < 0 for y in ys) or any(
                    y < 0 for record in records for y in record.get("values", [])
                ):
                    eligible = False
                    continue
                if (
                    not (automatic or prior)
                    or not error
                    or "bar" not in marks
                    or "stack_bars" in view
                ):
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
            message=f"All observations are nonnegative. Lower error bars extend to {minimum:g} {unit} and are clipped at zero for display. Source bounds are unchanged.",
        )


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
        any(s.get("link", {}).get(k) for k in ("stacked", "show_values", "connect"))
        for s in sources
    ):
        return spec, data
    spec, data = deepcopy(spec), dict(data)
    from sciplot_core.plot_grammar.views import ownership

    layers = []
    heights, paths, stack_tops = {}, {}, {}

    def auxiliary(layer, kind, x, y, **style):
        key = f"aux:{len(layers)}"
        cols = {
            k: dict(label=k, unit=data[layer["dataset_id"]]["columns"][k]["unit"], values=v)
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
        layers = ownership(spec, layer["id"])["layers"]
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
        if link.get("connect"):
            if len(x) != 1 or link.get("stacked"):
                raise ValueError("Connect requires one point per sample and condition.")
            color = layer["marks"][0]["style"]["marker_color"]
            if not spec.get("publication_spacing"):
                color = "#777777"
            paths.setdefault((link["condition"], color), []).append((x[0], y[0]))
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
            layers[-1]["specimens"] = True
    for (_, color), points in paths.items():
        if len(points) > 1:
            x, y = zip(*points, strict=True)
            auxiliary(
                layers[0],
                "line",
                list(x),
                list(y),
                line_color=color,
                line_style="solid",
            )
    return spec, data
