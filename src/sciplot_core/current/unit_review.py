"""Collect unknown units by physical input and column, independently of draft rendering."""

import re
from sciplot_core.rendering_contract.quantities import catalog, header, placeholder


def issue(label, unit, quantity, *, metadata=False):
    title, inline = header(label)
    if placeholder(unit):
        return "unreported"
    if metadata or inline is not None and inline.strip() and not placeholder(inline):
        return None
    if unit:
        return "inferred_default"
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
    return (
        "ambiguous"
        if re.fullmatch(r"(?:col(?:umn)?[\s:_-]*\d+|[xyz]|\d+)", title, re.I)
        else "missing"
    )


def pending(figures, *, undeclared_only=False):
    from .contracts import unit_unreported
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
            fields = trace["column_indices"]
            headers = src.get("statistic_headers", {})
            roles = [(d, d) for d in ("x", "y", "z")]
            if headers:
                dim = "x" if src["statistic_role"].startswith("x_") else "y"
                roles = [(dim, role) for role in headers]
            for d, role in roles:
                if d not in ds["columns"] or role not in fields or rule.get(d) == "category":
                    continue
                col = ds["columns"][d]
                idx = fields[role]
                label = headers.get(role, col["label"])
                q = (
                    src.get("y_quantity")
                    if d == "y"
                    else link.get(d) or inp.get(d + "_quantity") or rule.get(d)
                )
                if d == "x" and rule.get(d) != "custom":
                    from .contracts import quantity

                    q = quantity(meta.get("rule_id", fig["rule_id"]), header(col["label"])[0])
                reason = (
                    "unreported"
                    if unit_unreported(inp, d)
                    else issue(
                        label,
                        col["unit"],
                        q,
                        metadata=select.get("unit_row") is not None
                        and d not in src.get("missing_unit_cells", []),
                    )
                )
                if not reason:
                    continue
                if undeclared_only and reason != "unreported" and inp.get(d + "_unit"):
                    continue
                row = groups.setdefault(
                    (table, select["sheet"], idx, trace["sha256"], col["unit"]),
                    dict(
                        table=table,
                        sheet=select["sheet"],
                        column=idx,
                        header=label,
                        **({"matched_unit": col["unit"]} if reason == "inferred_default" else {}),
                        reason=reason,
                        panels=[],
                    ),
                )
                if reason == "unreported":
                    row["reason"] = reason
                if fig["name"] not in row["panels"]:
                    row["panels"].append(fig["name"])
    return list(groups.values())


def receipt(figures):
    rows = pending(figures)
    return {"unresolved_units": rows} if rows else {}
