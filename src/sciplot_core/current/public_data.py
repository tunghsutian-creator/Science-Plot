"""Arrange observed series and repeat groups. Excel styling is independent of plot type."""

from itertools import groupby
from collections import defaultdict
import re

from . import observations, workbook


def _quantity(item):
    kind, _, fields = item
    return next(iter(fields)) if kind == "group" else None


def _stacked(view, fig):
    from sciplot_core.plot_grammar.stacked_bars import components
    from sciplot_core.rendering_contract.quantities import unit_suffix

    labels, groups, unit = components(view, fig["datasets"])
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    slots = next(iter(groups.values()))
    categories = []
    for x in range(1, len(labels) + 1):
        layer, _, row = slots[x]
        src = sources[layer["dataset_id"]]
        categories.append(src["sample_id"] if "link" in src else src["categories"][row])
    fields = [("Category", categories)]

    def values(slots, channel):
        return [cols[channel]["values"][i] for _, cols, i in (slots[x] for x in sorted(slots))]

    for name, slots in groups.items():
        fields.append((name + unit_suffix(unit), values(slots, "y")))
    last = groups[next(reversed(groups))]
    if "y_low" in last[1][1]:
        for key, label in (("y_low", "Lower"), ("y_high", "Upper")):
            fields.append((label + unit_suffix(unit), values(last, key)))
    return workbook.Block("Components", [("Components", fields)])


def _comparisons(fig, view):
    from sciplot_core.rendering_contract.quantities import unit_suffix

    sources = {s["dataset_id"]: s for s in fig["sources"]}
    layers = view["layers"]
    first = layers[0]
    src = sources[first["dataset_id"]]
    cols = fig["datasets"][first["dataset_id"]]["columns"]
    if "categories" not in src:
        return None
    cats = src["categories"]
    fields = [("Category", cats)]
    if "y_end" in cols:
        for layer in layers:
            if not observations.is_observation(fig, sources[layer["dataset_id"]]):
                continue
            columns = fig["datasets"][layer["dataset_id"]]["columns"]
            indices = columns["x"]["values"]
            if sorted(indices) != list(range(1, len(cats) + 1)):
                return None
            order = sorted(range(len(indices)), key=indices.__getitem__)
            for k in ("y", "y_end", "y_low", "y_high"):
                if k in columns:
                    fields.append((columns[k]["label"], [columns[k]["values"][i] for i in order]))
    elif "condition_name" in first:
        # Reassemble the same worksheet whether ink was split by material or not.
        if "category_slot" in src:
            rows = (sources[layer["dataset_id"]] for layer in layers)
            categories = {s["category_slot"]: s["categories"][0] for s in rows}
            fields = [("Category", [categories[x] for x in sorted(categories)])]
        series = defaultdict(dict)
        for layer in layers:
            columns = fig["datasets"][layer["dataset_id"]]["columns"]
            for role in ("y", "y_low", "y_high"):
                if role not in columns:
                    continue
                col = columns[role]
                label = (
                    layer["condition_name"]
                    + ("" if role == "y" else " " + role[2:])
                    + unit_suffix(col["unit"])
                )
                slots = series[label]
                for x, y in zip(columns["x"]["values"], col["values"], strict=True):
                    if x in slots:
                        return None
                    slots[x] = y
        fields.extend(
            (name, [slots.get(x) for x in range(1, len(fields[0][1]) + 1)])
            for name, slots in series.items()
        )
    else:
        return None
    return workbook.Block("Comparison", [("Comparison", fields)])


def _crosses(fig):
    """Export each measured group once, even when enlarged in several views."""
    from .view_graph import binding_key
    from sciplot_core.rendering_contract.quantities import normalize_label

    by_binding = defaultdict(list)
    for src in fig.get("sources", ()):
        if src.get("statistic_role") == "x_summary":
            by_binding[binding_key(src["binding_id"])].append(src)
    for group in by_binding.values():
        summary = defaultdict(list)
        trials = {d: defaultdict(list) for d in "xy"}
        for src in group:
            dims = fig["statistics"][src["statistic_id"]]["dimensions"]
            cols = fig["datasets"][src["dataset_id"]]["columns"]
            identity = {"Sample": src["sample_id"]}
            for k in ("condition", "component"):
                if k in dims["x"]:
                    identity[k.title()] = dims["x"][k]
            for k, v in identity.items():
                summary[k].append(v)
            for d, r in dims.items():
                a = d.upper()
                q = normalize_label(r["quantity"], unit=r["unit"])
                for field in ("mean", "low", "high", "sd" if "sd" in r else "sem"):
                    label = field.upper() if field in ("sd", "sem") else field.title()
                    summary[f"{a} {label} · {q}"].append(r[field])
                summary[a + " n"].append(r["n"])
                for k, v in identity.items():
                    trials[d][k].extend([v] * r["n"])
                trials[d]["Specimen ID"].extend(r["specimens"])
                trials[d][q].extend(r["values"])
            for k in ("color", "size"):
                if k in cols:
                    summary[cols[k]["label"]].extend(cols[k]["values"])
        yield workbook.Block("Summary", [("Measurements", list(summary.items()))])
        for d, fields in trials.items():
            yield workbook.Block(
                d.upper() + " observations", [("Independent specimens", list(fields.items()))]
            )


def _computed(fig):
    """One summary per bound group. Raw values stay in the observation blocks."""
    from .view_graph import binding_key

    groups = defaultdict(list)
    # Archives sort object keys lexically (g1, g10, g2). Sources retain display order.
    order = dict.fromkeys(s["statistic_id"] for s in fig["sources"] if "statistic_id" in s)
    for key in order:
        record = fig["statistics"][key]
        if "computed" in record or record.get("summary_only"):
            groups[
                record["quantity"],
                record["unit"],
                "computed" in record,
                "external_box" in record,
                fig["bindings"][binding_key(key)]["input"].get("whisker_definition", "iqr"),
            ].append(record)
    for (quantity, unit, computed, external, definition), rows in groups.items():
        from sciplot_core.rendering_contract.quantities import normalize_label

        fields = [("Sample", [r["sample_id"] for r in rows])]
        for key in ("condition", "component"):
            if any(key in r for r in rows):
                fields.append((key.title(), [r.get(key) for r in rows]))
        if not computed:
            for key in ("n", "mean", "sd", "sem", "low", "high"):
                if any(r.get(key) is not None for r in rows):
                    fields.append(
                        (key.upper() if key in ("sd", "sem") else key, [r.get(key) for r in rows])
                    )
            title = "External summary"
        else:
            fields.extend(
                (name, [r[key] for r in rows]) for key, name in (("n", "n"), ("mean", "Mean"))
            )
            for key in ("sd", "sem"):
                fields.append((key.upper(), [r["computed"][key] for r in rows]))
            title = "Summary · sample SD"
        if computed or external:
            boxes = [r["external_box"] if external else r["computed"]["box"] for r in rows]
            for key in ("whisker_low", "q1", "median", "q3", "whisker_high"):
                fields.append((key.replace("_", " ").title(), [box[key] for box in boxes]))
            title += " · " + (
                "external box (method unverified)"
                if external
                else observations.box_method(definition)
            )
        yield workbook.Block(title, [(normalize_label(quantity, unit=unit), fields)])


def blocks(fig):
    result = [*_crosses(fig), *_computed(fig)]
    for index, (view, items) in enumerate(observations.views(fig), 1):
        if any(
            "condition_name" in layer or "y_end" in layer["mappings"].values()
            for layer in view.get("layers", [])
        ):
            comparison = _comparisons(fig, view)
            if comparison:
                result.append(comparison)
                continue
        if "stack_bars" in view:
            result.append(_stacked(view, fig))
            continue
        role = "Main" if index == 1 else f"View {index}"
        if view.get("placement", {}).get("parent_view"):
            role = "Inset"
        if key := view.get("coordinate", {}).get("surface_binding"):
            derived = "derived" in fig["bindings"][key]["input"]
            for kind in ("grid", "series"):
                groups = []
                title = "Measured samples"
                for role_name, name, fields in items:
                    if kind != role_name:
                        continue
                    if kind == "grid":
                        title = "Bound grid" if not derived else "Externally derived grid"
                    groups.append((title if kind == "grid" else name, list(fields.items())))
                if groups:
                    result.append(workbook.Block(f"{role}: {title}", groups))
            continue
        for quantity, group in groupby(items, _quantity):
            if quantity:
                # One column per sample, under a shared quantity.
                groups = [(quantity, [(name, fields[quantity]) for _, name, fields in group])]
                title = quantity
            else:
                # One column per populated channel, under the displayed sample name.
                groups = [(name, list(fields.items())) for _, name, fields in group]
                labels = [label for label, _ in groups[0][1]]
                title = f"{labels[1]} vs {labels[0]}" if len(labels) == 2 else ", ".join(labels)
                if view.get("coordinate", {}).get("kind") == "radar":
                    title = "Radar measurements"
                elif view.get("coordinate", {}).get("kind") == "ternary":
                    title = "Ternary composition"
            result.append(workbook.Block(f"{role}: {title}", groups))
    literature = []
    for src in fig["sources"]:
        if src.get("series_role") != "literature":
            continue
        cols = observations.channels(fig["datasets"][src["dataset_id"]], src)
        refs = cols.get("reference", cols.get("text"))
        name = src["sample"]
        labels = refs["values"] if refs else [name] * len(cols["x"]["values"])
        fields = [("Reference / Material", labels)]
        from sciplot_core.rendering_contract.quantities import normalize_label

        fields.extend(
            (normalize_label(cols[k]["label"], unit=cols[k]["unit"]), cols[k]["values"])
            for k in ("x", "y")
        )
        literature.append((name, fields))
    if literature and not result:
        literature = [("Literature Benchmarks · " + name, fields) for name, fields in literature]
    if literature:
        result.append(workbook.Block("Literature Benchmarks", literature))
    if not result and not any("media" in s for s in fig["sources"]):
        raise ValueError("Supply measured inputs for a source data table.")
    return result


def sheet(fig, *, title=None, evidence=()):
    return workbook.Sheet([*blocks(fig), *evidence], title)


PUBLIC = "source-data.xlsx"
INTERNAL = "internal/trace.xlsx"
MAIN = re.compile(r"fig(?:ure)?[-_]?([1-9][0-9]{0,5})(?:[-_]?([a-z]))?", re.I)
SUPPLEMENT = re.compile(r"(?:fig(?:ure)?[-_]?)?si?[-_]?[1-9][0-9]*(?:[-_]?[a-z])?", re.I)


def scope(codes, titles=None):
    """Use only the published panel codes. Never assign missing letters by position."""
    figures = defaultdict(dict)
    supplemental, other = [], []
    for code in codes:
        matched = MAIN.fullmatch(code)
        if not matched:
            (supplemental if SUPPLEMENT.fullmatch(code) else other).append(code)
            continue
        number, letter = int(matched[1]), (matched[2] or "").lower()
        group = figures[number]
        if letter in group or (group and (not letter or "" in group)):
            raise ValueError(f"Ambiguous subpanel code {code} in Figure {number}.")
        group[letter] = code
    if figures and other:
        raise ValueError(
            f"Map every selected panel to a Figure or SI code before submitting. Unmapped: {other}"
        )
    sheets = {
        f"Fig {n}{letter}": [figures[n][letter]]
        for n in sorted(figures)
        for letter in sorted(figures[n])
    }
    included = {k for codes in sheets.values() for k in codes}
    titles = {} if titles is None else titles
    if (
        not isinstance(titles, dict)
        or not titles.keys() <= included
        or any(
            not isinstance(v, str)
            or v.strip() != v
            or not (1 <= len(v) <= 80)
            or not v.isprintable()
            for v in titles.values()
        )
    ):
        raise ValueError("Use short, explicit publication titles for selected main panels only.")
    return dict(
        file=PUBLIC if sheets else None,
        sheets=sheets,
        titles=titles,
        excluded_si=supplemental,
        unmapped=other,
    )


def sheets(panels, plan):
    result = {}
    for title, (code,) in plan["sheets"].items():
        fig = panels[code].figure
        extras = []
        for other, entry in panels.items():
            src = entry.figure["sources"][0]
            if SUPPLEMENT.fullmatch(other) and src.get("link", {}).get("evidence_for") == code:
                if (
                    entry.figure["rule_id"] != fig["rule_id"]
                    or src.get("interval") != "absolute bounds"
                ):
                    raise ValueError("Evidence requires matching rules and absolute bounds.")
                for evidence in blocks(entry.figure):
                    evidence.title = other + " · Absolute bounds"
                    extras.append(evidence)
        result[title] = sheet(fig, title=plan["titles"].get(code), evidence=extras)
    return result


def write(root, panels, plan):
    if plan["file"]:
        workbook.write(root / plan["file"], sheets(panels, plan))
    return {}


def verify(root, panels, plan, images):
    if images:
        raise ValueError("Public observation tables cannot contain embedded images.")
    checked = workbook.verify(root / plan["file"], sheets(panels, plan)) if plan["file"] else 0
    return dict(checked_numbers=checked, embedded_images=0)
