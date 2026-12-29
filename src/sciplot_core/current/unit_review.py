"""Collect unknown units by physical input and column, independently of draft rendering."""

import re
from sciplot_core.rendering_contract.quantities import allowed_units, catalog, header, placeholder


def issue(label, unit, quantity, declared=None, *, metadata=False):
    title, inline = header(label)
    if placeholder(unit):
        return "unreported"
    if (metadata and unit) or any(
        v is not None and str(v).strip() and not placeholder(v) for v in (inline, declared)
    ):
        return None
    if placeholder(inline) or placeholder(title):
        return "unreported"
    definition = catalog()["definitions"].get(quantity, {})
    if definition.get("dimension") == "dimensionless":
        return None
    if title.casefold() in {
        "cycle",
        "cycles",
        "index",
        "row",
        "cycle number",
        "row number",
        "序号",
        "循环次数",
    }:
        return None
    # Exact controlled IDs with a single physical unit constitute schema evidence.
    # In particular, do not assume that an unlabelled fraction is a percentage.
    if (
        definition
        and title == quantity
        and definition["dimension"] not in {"percent", "arbitrary"}
        and len(allowed_units(quantity)) == 1
        and unit == definition["unit"]
    ):
        return None
    return (
        "ambiguous"
        if re.fullmatch(r"(?:col(?:umn)?[\s:_-]*\d+|[xyz]|\d+)", title, re.I)
        else "missing"
    )


def pending(figures):
    from .view_graph import binding_key

    groups = {}
    for fig in figures:
        for src in fig["sources"]:
            key = src["dataset_id"]
            meta = fig.get("bindings", {}).get(binding_key(src["binding_id"]), {})
            rule = catalog()["rules"].get(meta.get("rule_id", fig["rule_id"]))
            if not rule or "media" in src:
                continue
            inp = meta.get("input", {})
            ds = fig["datasets"][key]
            trace = ds["provenance"]["sources"][0]
            select = trace["table_selection"]
            link = src.get("link", {})
            table = (
                src.get("relative_path")
                or src.get("paper_table")
                or link.get("table")
                or src["file"]
            )
            for d in ("x", "y", "z"):
                fields = trace["column_indices"]
                role = d
                if src.get("statistic_role") and d == "y":
                    role = "mean" if src["statistic_role"] == "summary" else "value"
                if d not in ds["columns"] or role not in fields or rule.get(d) == "category":
                    continue
                col = ds["columns"][d]
                idx = fields[role]
                declared = inp.get(d + "_unit", link.get("units", {}).get(d + "_unit"))
                if d == "y" and src.get("series_role") in (
                    "fit",
                    "fit_component",
                    "baseline",
                    "masked",
                    "flagged",
                ):
                    declared = declared or col["unit"]
                q = (
                    src.get("y_quantity")
                    if d == "y"
                    else link.get(d) or inp.get(d + "_quantity") or rule.get(d)
                )
                if d == "x" and rule.get(d) != "custom":
                    from .contracts import quantity

                    q = quantity(meta.get("rule_id", fig["rule_id"]), header(col["label"])[0])
                reason = issue(
                    col["label"],
                    col["unit"],
                    q,
                    declared,
                    metadata=select.get("unit_row") is not None,
                )
                if not reason:
                    continue
                row = groups.setdefault(
                    (table, select["sheet"], idx, trace["sha256"]),
                    dict(
                        table=table,
                        sheet=select["sheet"],
                        column=idx,
                        header=col["label"],
                        reason=reason,
                        panels=[],
                    ),
                )
                if fig["name"] not in row["panels"]:
                    row["panels"].append(fig["name"])
    return list(groups.values())


def receipt(figures):
    rows = pending(figures)
    return {"unresolved_units": rows} if rows else {}
