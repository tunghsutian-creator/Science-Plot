"""Bind arbitrary ordered mark families to the standard source and figure model."""

from copy import deepcopy
from uuid import uuid4
from sciplot_core.plot_grammar.authoring import single_view_figure, view_legend
from .prepare import COLUMNS, only_keys, measurements, archive_script
from .figure import _figure_axes, _series_layers, _finish_figure, marks

BINDINGS = COLUMNS - {"series_role", "z", "z_unit"}
DATA = {"line", "scatter", "errorbar", "band", "bar", "box", "fit"}
DECORATIONS = {
    "region": {"axis", "range"},
    "rule": {"axis", "value"},
    "annotation": {"text", "at", "arrow_to"},
}


def build_composite(req, doc, cache, contract, rule):
    layouts = {"stack", "inset", "axis_break"} & req.keys()
    only_keys(
        req,
        BINDINGS
        | {
            "rule_id",
            "name",
            "layers",
            "script",
            "legend",
            "legend_columns",
            "panel_size",
            "x_scale",
            "y_scale",
            "x_label",
            "y_label",
        }
        | layouts,
    )
    if len(layouts) > 1:
        raise ValueError("Choose one of inset, stack and axis_break.")
    plan = {k: deepcopy(req[k]) for k in layouts}
    if "axis_break" in plan and plan["axis_break"]["axis"] not in {"x", "y"}:
        raise ValueError("Choose x or y.")
    plan["decorations"] = []
    inputs = []
    definitions = []
    for layer in req["layers"]:
        kind = layer["type"]
        if kind in DECORATIONS:
            only_keys(layer, DECORATIONS[kind] | {"type"})
            plan["decorations"].append(layer)
            continue
        if kind not in DATA:
            raise ValueError(f"Unknown layer type: {kind}")
        only_keys(layer, BINDINGS | {"type"} | ({"boxes"} if kind == "box" else set()))
        row = {k: v for k, v in layer.items() if k in BINDINGS}
        row.setdefault("label", str(row.get("sample_id") or row.get("y") or req.get("y") or kind))
        if any(r["label"] == row["label"] for r in inputs):
            if "label" in layer:
                raise ValueError("Provide unique layer labels.")
            row["label"] += f" · {kind} {len(inputs) + 1}"
        if kind == "fit":
            row["series_role"] = "fit"
        inputs.append(row)
        definitions.append(layer)
    if not inputs:
        raise ValueError("A composite needs data layers.")
    query = {k: v for k, v in req.items() if k not in layouts | {"layers"}}
    query.update(series=inputs, x_quantity="abscissa", y_quantity="ordinate")
    name = "composite_plot"
    stack = plan.get("stack")
    independent = {"x": "y", "y": "x"}[stack["share"]] if stack else None
    data, records, coords, _ = measurements(query, name, rule, cache, independent=independent)
    if stack:
        from .contracts import _check_axis
        from sciplot_core.rendering_contract.quantities import unit_suffix

        facets = stack["facets"]
        if not 2 <= len(facets) <= 4 or sorted(j for f in facets for j in f["layers"]) != list(
            range(1, len(data) + 1)
        ):
            raise ValueError("Partition all data layers into 2–4 facets.")
        for facet in facets:
            cols = [data[f"source:{j - 1}"]["columns"][independent] for j in facet["layers"]]
            if len({col["unit"] for col in cols}) != 1:
                raise ValueError("A facet requires consistent units.")
            unit = cols[0]["unit"]
            label = facet.get("label", query.get(independent + "_label", cols[0]["label"]))
            from sciplot_core.rendering_contract.quantities import header

            if not header(label)[1]:
                label += unit_suffix(unit)
            _check_axis(
                name,
                dict(unit=unit, quantity=coords[independent]["quantity"], dimension=independent),
                dict(id=independent, label=label),
            )
            facet.update(label=label, unit=unit)
        # The parent frame has no common scientific unit along the partition.
        coords[independent].update(unit="", label=independent.upper(), label_runs=None)
    columns = [ds["columns"] for ds in data.values()]
    categories = []
    for d in definitions:
        if d["type"] == "box":
            coords["x"].update(quantity="category", label="Sample")
            categories = list(d["boxes"])
    scales, axes = _figure_axes(query, name, coords, columns, rule, categories, {}, None)
    layers = _series_layers(query, records, columns, coords, [], {}, "line", None, contract)
    for layer, col, d in zip(layers, columns, definitions, strict=True):
        kind = d["type"]
        if ("y_low" in col) != (kind in {"band", "errorbar"}):
            raise ValueError("Only band and errorbar require low and high columns.")
        if kind in ("band", "errorbar"):
            layer["marks"] = [
                m
                for m in marks(
                    layer["id"], {"interval_style": kind}, "line", col, {}, contract=contract
                )
                if m["type"] == kind
            ]
        elif kind in ("bar", "scatter", "box"):
            if kind == "box" and set(col["x"]["values"]) != set(range(1, len(d["boxes"]) + 1)):
                raise ValueError("Supply measured box positions starting at 1.")
            options = (
                {"boxes": {str(i): d["boxes"][str(i)] for i in range(1, len(d["boxes"]) + 1)}}
                if kind == "box"
                else {}
            )
            layer["marks"] = marks(
                layer["id"],
                options,
                "point" if kind == "scatter" else kind,
                col,
                {},
                contract=contract,
            )
    guide = view_legend(
        visible=req.get("legend", len(inputs) > 1 and not layouts),
        columns=req.get("legend_columns", 1),
    )
    spec = single_view_figure(
        scales=scales, axes=axes, layers=layers, guides=[guide], binding=contract
    )
    spec.update(publication_spacing=True, axis_layout_policy="decorated_secondary_sides_v1")
    fig = dict(
        plot_id="plot:" + uuid4().hex[:24],
        revision=0,
        rule_id=name,
        name=req.get("name", name),
        spec=spec,
        composition=plan,
        sources=records,
        datasets=data,
        script=archive_script(doc, req.get("script"), cache),
        min_width=60.0,
        height_mm=55.0,
    )
    size = "120x110" if "stack" in plan and plan["stack"]["share"] == "x" else "120x55"
    return _finish_figure(fig, {"panel_size": size, **req}, doc, None, None)


def facet_axis(fig):
    stack = fig.get("composition", {}).get("stack")
    if stack:
        return "y" if stack["share"] == "x" else "x"


def project_positions(data, dim):
    """Layout uses positional coordinates. Source units stay on the archived columns and facets."""
    return {
        k: dict(
            ds,
            columns={
                name: dict(col, unit="") if name.startswith(dim) else col
                for name, col in ds["columns"].items()
            },
        )
        for k, ds in data.items()
    }
