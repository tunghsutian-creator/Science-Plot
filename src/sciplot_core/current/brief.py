"""Compact pre-draw facts from a built panel, without re-reading source files."""

from sciplot_core.plot_grammar.views import unique_bindings
from sciplot_core.rendering_contract.quantities import catalog, header, normalize_label
from .panel import data_layers
from . import preferences
from .contracts import quantity
from .prepare import bound_options


def _style(result, fig, request, doc):
    """The builder's origin list is authoritative, including inherited styles."""
    kind = result["marks"]
    applied = {p["field"]: p["value"] for p in fig.get("style_origin", [])}
    explicit = {k: request[k] for k in sorted(preferences.supported(kind) & request.keys())}
    if applied:
        result["applied"] = applied
    if explicit:
        result["explicit"] = explicit
    scope = preferences.scope(
        fig["rule_id"],
        result["x"]["quantity"],
        [s["y_quantity"] for s in fig["sources"]],
        kind,
    )
    for p in doc.get("preferences", []):
        saved, field = p["scope"], p["field"]
        if saved["rule_id"] != scope["rule_id"]:
            continue
        row = dict(field=field, value=p["value"])
        if saved != scope:
            row.update(reason="scope", saved={k: v for k, v in saved.items() if v != scope[k]})
        elif field in applied:
            continue
        elif field in preferences.overridden(request):
            row["reason"] = "override"
        elif field in preferences.PADDING and p["transform"] != result[field[0]]["scale"]:
            row.update(reason="scale", saved=p["transform"])
        else:
            row["reason"] = "not_applied"
        result.setdefault("ignored", []).append(row)


def _warnings(name, request, opts, layer, columns, unit_row):
    """Identify fallback only when neither the heading nor the request bound it."""
    rule = catalog()["rules"][name]
    for role in ("x", "y"):
        q = layer["mapping_semantics"][role]
        column = columns[role]
        title, unit = header(column["label"])
        bound = bound_options(request, name, opts, role, title)
        if (
            len(rule.get(role + "_options", [])) > 1
            and bound.get(role + "_quantity") is None
            and quantity(name, title) != q
        ):
            yield dict(
                code="quantity_assumed",
                axis=role,
                quantity=q,
                need=role + "_quantity",
            )
        if (
            column["unit"]
            and unit is None
            and unit_row is None
            and opts.get(role + "_unit") is None
        ):
            yield dict(code="unit_default", axis=role, unit=column["unit"])


def _kind(kinds):
    if "scalar_grid" in kinds:
        return "grid"
    if "boxplot" in kinds:
        return "box"
    if "line" in kinds and "point" in kinds:
        return "point_line"
    (kind,) = kinds - {"errorbar", "band"}
    return kind


def brief(fig, request, doc):
    """Use per-panel build options. Column indices are zero-based in the input table."""
    if fig["rule_id"] == "multi_view":
        return dict(
            rule=fig["rule_id"],
            marks="views",
            views=[
                dict(
                    id=v["id"],
                    axes=[a["label"] for a in v["axes"]],
                    layers=[layer["binding_id"] for layer in v["layers"]],
                )
                for v in fig["spec"]["views"]
            ],
            bindings=list(fig["bindings"]),
        )
    (view,) = fig["spec"]["views"]
    layers = data_layers(view)
    kinds = {m["type"] for m in layers[0]["marks"]}
    name = fig["rule_id"]
    result = dict(rule=name, marks=_kind(kinds))
    if any(m["type"] == "errorbar" for layer in layers for m in layer["marks"]):
        result["errorbar"] = True
    if any(m["type"] == "band" for layer in layers for m in layer["marks"]):
        result["band"] = True
    if "display_stack" in view:
        result["stack"] = True
    axes = {a["scale_id"]: a for a in view["axes"]}
    for s in fig["spec"]["scales"]:
        axis = axes[s["id"]]
        row = dict(
            quantity=s.get("quantity_members", s["quantity"]),
            label=axis["label"],
            unit=s["unit"],
            scale=s["transform"],
        )
        if s["direction"] != "ascending":
            row["direction"] = s["direction"]
        if "tick_labels" in axis:
            row["categories"] = len(axis["tick_labels"])
        result[s["dimension"]] = row

    bindings = result["bindings"] = []
    series = request.get("series")
    warnings = {}
    for i, (layer, source) in enumerate(unique_bindings(fig)):
        opts = {**request, **series[i]} if series else request
        ds = fig["datasets"][source["dataset_id"]]
        (prov,) = ds["provenance"]["sources"]
        table = prov["table_selection"]
        cols, indices = ds["columns"], prov["column_indices"]
        link = source.get("link", {})
        b = dict(file=source["file"])
        if "series_role" in source:
            b["series_role"] = source["series_role"]
        if table["sheet"] is not None:
            b["sheet"] = table["sheet"]
        if link:
            b["table"] = link["table"]
        elif len(layers) > 1:
            # Distinct files can have the same basename and headings. The
            # builder guarantees a distinct label on every unlinked series.
            b["series"] = source["sample"]
        if table["unit_row"] is not None:
            b["unit_row"] = table["unit_row"]
        for role in ("x", "y", "z", "y_low", "y_high"):
            if role not in indices:
                continue
            if role.startswith("y_") and "interval" in source:
                b["interval"] = source["interval"]  # Derived from summary rows.
            elif role == "z" and "z" in link:
                b["z"] = [indices["z"]]  # Matrix projection canonicalizes the header.
            else:
                b[role] = [indices[role], cols[role]["label"]]
        if "z" in cols:
            z = cols["z"]
            result["z"] = dict(
                quantity=link.get("z", "custom"),
                label=normalize_label(z["label"] or "Z", unit=z["unit"]),
                unit=z["unit"],
            )
        if isinstance(result["y"]["quantity"], list):
            b["y_quantity"] = source["y_quantity"]
        if not link or b not in bindings:
            bindings.append(b)
        if link:
            continue  # Typed links already validated the original quantities and units.
        for warning in _warnings(name, request, opts, layer, cols, table["unit_row"]):
            warnings.setdefault(tuple(warning.items()), []).append(len(bindings))
    for fields, numbers in warnings.items():
        where = dict(binding=numbers[0]) if len(numbers) == 1 else dict(bindings=numbers)
        result.setdefault("warnings", []).append(dict(fields, **where))
    _style(result, fig, request, doc)
    return result
