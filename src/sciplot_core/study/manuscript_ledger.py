"""Read-only manuscript facts from accepted data, never from an image or manuscript text."""

from collections import defaultdict
from decimal import Decimal, localcontext
from statistics import mean, median, stdev

from sciplot_core.current import observations, paper_style, project, samples
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.rendering_contract.quantities import header
from . import history, lineage, plates, proposals, source_data, sections
from .state import read


def mapping(doc, grid):
    plan = plates.planned(grid)
    numbers = source_data.numbers(grid, plan)
    replies = plates.planned(grid, rebuttal=True)
    numbers.update(source_data.numbers(grid, replies, rebuttal=True))
    plan.update(replies)
    placed = {
        c["panel"]: (code, letter, c["row"], c["col"])
        for code, items in plan.items()
        for letter, c in items
        if c["kind"] == "panel"
    }
    by_name = {f["name"]: f["plot_id"] for f in doc["figures"]}
    result = {}
    order = {False: 0, True: 0}
    for g in grid:
        scope = sections.section(g)
        reply = scope == "rebuttal"
        order[reply] += 1
        for pos, name in enumerate(g["panels"], 1):
            code, letter, row, col = placed.get(name, (None, None, None, None))
            result[by_name[name]] = dict(
                panel=name,
                group=g["id"],
                section="SI" if scope == "si" else scope,
                group_order=order[reply],
                panel_order=pos,
                placed=name in placed,
                row=row,
                col=col,
                figure=f"Fig. {code}{letter}"
                if code
                else numbers[name].replace("Fig ", "Fig. ", 1)
                if reply
                else None,
                source_data=numbers[name],
            )
    return result


def evidence(fig):
    by_source = {}
    for item in fig.get("derivations", {}).values():
        data = decode_json(item["text"])
        for b in item["bindings"]:
            sid = b["sample_id"]
            values = [
                s["value"] for s in data["specimens"] if s["included"] and s["sample_id"] == sid
            ]
            by_source[b["dataset_id"], sid] = dict(
                values=values, error_definition=b["error_definition"]
            )
    return by_source


def selected(src, columns):
    for pos, (category, sid, _) in enumerate(samples.identities(src), 1):
        if "row_samples" in src.get("link", {}):
            mask = "y"
        elif category is not None and "categories" in src and "link" not in src:
            mask = "x"
        else:
            mask = None
        if mask:
            slot = src.get("category_slot", pos)
            indices = [i for i, x in enumerate(columns[mask]["values"]) if x == slot]
        else:
            indices = range(len(next(iter(columns.values()))["values"]))
        yield sid, category, indices


def statistics_for(fig, src, category, extra, marks):
    record = (
        fig["statistics"].get(src.get("statistic_id"))
        or src.get("statistics", {}).get(category)
        or src.get("mean_evidence")
    )
    values = None
    definition = None
    if extra:
        values = extra["values"]
        definition = extra["error_definition"]
    if record:
        values = record["values"] or values
        if "sem" in record or "sd" in record:
            definition = "SEM" if "sem" in record else "SD"
    if "boxplot" in marks:
        definition = "IQR"
    elif not marks.intersection({"errorbar", "band"}):
        definition = None
    elif not definition:
        definition = "explicit_bounds"
    return record or {}, values, definition


def observations_for(fig, src, view, cols, indices):
    link = src.get("link", {})
    coord = view.get("coordinate", {})
    if coord.get("kind") == "radar" or "radar_values" in src:
        axes = coord.get("axes", link.get("axes"))
        pairs = (
            enumerate(src["radar_values"])
            if "radar_values" in src
            else ((int(cols["x"]["values"][i]) - 1, cols["y"]["values"][i]) for i in indices)
        )
        for j, value in pairs:
            if value is not None:
                yield f"spoke:{j}", axes[j]["name"], axes[j]["unit"], [value]
        return
    if view.get("record_plot", {}).get("kind") == "parallel_coordinates":
        for axis in view["record_plot"]["axes"]:
            key = axis["column"]
            yield key, axis["name"], axis["unit"], [cols[key]["values"][i] for i in indices]
        return
    channels = ["z"] if "z" in cols else ["y"]
    if "categories" in src and "y_end" in cols:
        channels.append("y_end")
    if "x_low" in cols or coord.get("kind") in ("ternary", "polar"):
        channels.insert(0, "x")
    if "c" in cols:
        channels.append("c")
    for channel in channels:
        if channel not in cols or channel in src.get("dictionaries", {}):
            continue
        col = cols[channel]
        quantity = (
            src["y_quantity"] if channel == "y" else link.get(channel) or header(col["label"])[0]
        )
        if quantity in ("X", "Y", "Z", "ordinate") and col.get("label"):
            quantity = header(col["label"])[0]
        if quantity == "offset_heat_flow" and "raw_y" in src:
            quantity = "heat_flow"
        values = src.get("raw_y", col["values"]) if channel == "y" else col["values"]
        rows = [values[i] for i in indices if type(values[i]) in (float, int)]
        if rows:
            yield channel, quantity, col["unit"], rows


def panel_facts(fig):
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    verified = evidence(fig)
    for view in fig["spec"]["views"]:
        layers = defaultdict(list)
        for layer in view["layers"]:
            key = layer.get("dataset_id")
            if (
                key in sources
                and layer["role"] != "guide"
                and sources[key].get("series_role") not in ("reference", "literature")
            ):
                layers[key].append(layer)
        # Count measured distribution inputs once. Their derived polygons and jitter
        # coordinates are drawing geometry and never extra experimental replicates.
        distributions = defaultdict(set)
        for key in layers:
            binding = fig["bindings"].get(sources[key]["binding_id"], {}).get("input", {})
            derived = binding.get("derived", {})
            method = derived.get("method", "").casefold()
            if method in {"kde", "quantiles", "violin"}:
                for upstream in derived["inputs"]:
                    distributions[upstream].add(method)
        for key, parts in layers.items():
            src = sources[key]
            cross = src.get("statistic_role") == "x_summary"
            if not cross and (
                src.get("statistic_role") in ("replicates", "x_replicates", "y_replicates")
                or (
                    src.get("statistic_role") != "summary"
                    and not observations.is_observation(fig, src)
                )
            ):
                continue
            link = src.get("link", {})
            cols = fig["datasets"][key]["columns"]
            paired = layers.get(src.get("statistic_id", "") + ":replicates", [])
            # A box or raw points may be the only visible projection of a paired summary.
            # Keep the evidence dataset, but point review and reporting at the displayed layer.
            visible = [p for p in parts + paired if p.get("visible", True)]
            target = (visible or parts)[0]["id"]
            marks = {m["type"] for p in visible for m in p["marks"]}
            # A geometry binding can contain multiple external boxes in one x/y table.
            # Match their positions before measuring n or reading a summary.
            by_position = {
                m["position"]: m["summary"]
                for p in parts + paired
                for m in p["marks"]
                if m["type"] == "boxplot" and "summary" in m and "position" in m
            }
            groups = selected(src, cols)
            if len(by_position) > 1 and "categories" not in src:
                groups = (
                    (str(x), x, [i for i, v in enumerate(cols["x"]["values"]) if v == x])
                    for x in by_position
                )
            for sid, category, indices in groups:
                if not cross:
                    default = statistics_for(fig, src, category, verified.get((key, sid)), marks)
                boxes = src.get("boxes", {}).get(category) or by_position.get(category)
                if not boxes:
                    boxes = next(
                        (
                            m["summary"]
                            for p in parts + paired
                            for m in p["marks"]
                            if m["type"] == "boxplot" and "summary" in m
                        ),
                        None,
                    )
                for channel, title, unit, rows in observations_for(fig, src, view, cols, indices):
                    quantity = title
                    if cross:
                        record = fig["statistics"][src["statistic_id"]]["dimensions"][channel]
                        repeats = record["values"]
                        definition = "SEM" if "sem" in record else "SD"
                        quantity = record["quantity"]
                    elif channel == "x" and "x_low" in cols:
                        record, repeats, definition = (
                            {},
                            None,
                            src.get("x_error_definition", "explicit_bounds"),
                        )
                    else:
                        record, repeats, definition = default
                        if channel == "y" and "y_low" in cols:
                            definition = src.get("y_error_definition", definition)
                        elif "x_low" in cols:
                            definition = None
                    values = repeats or rows
                    distribution = distributions.get(src["binding_id"], set())
                    population = bool(repeats or boxes or distribution) and not record.get(
                        "summary_only"
                    )
                    if "quantiles" in distribution and not definition:
                        definition = "IQR"
                    bounds = {}
                    if channel + "_low" in cols:
                        bounds = {
                            k: [cols[k]["values"][i] for i in indices]
                            for k in (channel + "_low", channel + "_high")
                        }
                    coords = {
                        k: [cols[k]["values"][i] for i in indices]
                        for k in ("x", "y")
                        if k in cols
                        and k != channel
                        and not population
                        and "categories" not in src
                        and not view.get("coordinate")
                    }
                    if "stack_bars" in view and bounds:
                        bounds = {"total_" + k: v for k, v in bounds.items()}
                    if view.get("orientation") == "vertical":
                        from sciplot_core.current.vertical import SWAP

                        bounds = {SWAP[k]: v for k, v in bounds.items()}
                        coords = {SWAP[k]: v for k, v in coords.items()}
                        physical_channel = SWAP[channel]
                    else:
                        physical_channel = channel
                    sample_sd = stdev(values) if population and len(values) > 1 else None
                    yield dict(
                        plot_id=fig["plot_id"],
                        panel=fig["name"],
                        view_id=view["id"].removeprefix("view:"),
                        target=target,
                        dataset_id=key,
                        sample_id=sid,
                        specimen_id=src.get("specimen_id"),
                        condition=record.get(
                            "condition", link.get("condition", src.get("condition"))
                        ),
                        component=record.get(
                            "component", link.get("component", parts[0].get("stack_component"))
                        ),
                        channel=physical_channel,
                        quantity=quantity,
                        unit=unit,
                        point_count=len(rows),
                        scope="specimens" if population else "points" if len(rows) > 1 else "value",
                        n=len(values) if population else record.get("n"),
                        error_definition=definition,
                        mean=record.get("mean", mean(values)),
                        sd=record.get("sd", sample_sd),
                        sem=record.get(
                            "sem", sample_sd / len(values) ** 0.5 if sample_sd is not None else None
                        ),
                        median=boxes["median"] if boxes else median(values),
                        min=min(values),
                        max=max(values),
                        bounds=bounds,
                        box=boxes,
                        coordinate_sha256=project.digest(coords),
                        values_sha256=project.digest([values, bounds, coords, boxes]),
                    )


def comparisons(facts, baseline):
    """Compare means only within like-for-like groups. Never divide by a zero control."""
    groups = defaultdict(list)
    for fact in facts:
        key = tuple(
            fact[k]
            for k in (
                "plot_id",
                "view_id",
                "quantity",
                "unit",
                "channel",
                "condition",
                "component",
                "scope",
                "coordinate_sha256",
            )
        )
        groups[key].append(fact)
    for series in groups.values():
        for f in series:
            changes = f["comparisons"] = []
            for ref in series:
                if (
                    f["sample_id"] == ref["sample_id"]
                    or baseline is not None
                    and ref["sample_id"] != baseline
                ):
                    continue
                metrics = {
                    k: contrast(ref[k], f[k])
                    for k in ("mean", "median", "min", "max", "sd", "sem")
                    if f[k] is not None and ref[k] is not None
                }
                changes.append(
                    dict(
                        baseline_sample=ref["sample_id"],
                        baseline_target=ref["target"],
                        statistic="mean",
                        **metrics["mean"],
                        by_statistic=metrics,
                    )
                )


def contrast(before, after):
    with localcontext() as context:
        context.prec = 40
        a, b = Decimal(str(before)), Decimal(str(after))
        delta = b - a
        return dict(
            delta=float(delta),
            pct_change=float(100 * delta / a) if a else None,
            fold_change=float(b / a) if a else None,
            **({} if a else {"reason": "zero_baseline"}),
        )


def dictionary(doc):
    result = {}

    def entry(sid, style):
        label = style.get("label", sid)
        return dict(
            legend_label=style.get("legend_label", label),
            category_label=style.get("category_label", label),
            color=style.get("color"),
            marker=style.get("marker"),
            panels=[],
            exceptions=[],
        )

    paper = doc.get("paper", {}).get("samples", {})
    for sid, style in paper.items():
        result[sid] = entry(sid, style)
    for fig in doc["figures"]:
        sources = {s["dataset_id"]: s for s in fig["sources"]}
        for view in fig["spec"]["views"]:
            for layer in view["layers"]:
                src = sources.get(layer.get("dataset_id"))
                if (
                    not src
                    or src.get("series_role") in ("reference", "literature")
                    or layer["role"] == "guide"
                    or "media" in src
                    or not layer.get("visible", True)
                ):
                    continue
                styles = {m["type"]: m.get("style", {}) for m in layer["marks"]}
                line = styles.get("line", {})
                point = styles.get("point", {})
                bar = styles.get("bar", {})
                for cat, sid, _ in samples.identities(src):
                    profile = fig.get("sample_contract", {}).get(sid, {})
                    current = entry(sid, profile)
                    if paper_style.panel_owns(fig, layer, "label") or (
                        "link" not in src
                        and cat is None
                        and not src.get("statistic_role")
                        and "specimen_id" not in src
                        and "condition" not in src
                    ):
                        current["legend_label"] = (
                            layer.get("legend", {}).get("label")
                            or layer.get("label")
                            or current["legend_label"]
                        )
                    if cat is not None and "link" not in src:
                        labels = view["axes"][0].get("tick_labels", [])
                        pos = (
                            src["category_slot"] - 1
                            if "category_slot" in src
                            else src["categories"].index(cat)
                        )
                        if pos < len(labels):
                            current["category_label"] = labels[pos]
                    color = (
                        line.get("line_color")
                        or bar.get("border_color")
                        or point.get("marker_color")
                    )
                    if (
                        color
                        and src.get("statistic_role") != "replicates"
                        and not layer.keys() & {"specimen_tint", "condition_tint", "local_color"}
                    ):
                        current["color"] = color
                    if (
                        point.get("marker")
                        and not src.get("statistic_role")
                        and "local_color" not in layer
                    ):
                        current["marker"] = point["marker"]
                    item = result.setdefault(sid, entry(sid, current))
                    if fig["name"] not in item["panels"]:
                        item["panels"].append(fig["name"])
                    for k in ("legend_label", "category_label", "color", "marker"):
                        actual = current[k]
                        if actual is None:
                            continue
                        standard = item[k]
                        if standard is None:
                            item[k] = actual
                            continue
                        if k == "color":
                            condition = src.get("link", {}).get("condition")
                            standard = (
                                paper.get(sid, {}).get("conditions", {}).get(condition, standard)
                            )
                            if standard.casefold() == actual.casefold():
                                continue
                        if actual != standard:
                            item["exceptions"].append(
                                dict(
                                    panel=fig["name"],
                                    target=layer["id"],
                                    field=k,
                                    standard=standard,
                                    actual=actual,
                                )
                            )
    for item in result.values():
        item["panels"].sort()
    return result


def audit(doc, facts, full_doc=None):
    from sciplot_core.current import scale_groups

    from . import consistency

    included = {f["name"] for f in doc["figures"]}
    yield from consistency.audit(doc, full_doc=full_doc)
    for check in scale_groups.audit(full_doc or doc):
        if set(check["panels"]) <= included:
            yield check
    quantities = defaultdict(lambda: defaultdict(set))
    ranges = defaultdict(lambda: defaultdict(set))
    for f in facts:
        quantities[f["quantity"].casefold()][f["unit"]].add(f["panel"])
    for fig in doc["figures"]:
        experiment = {
            layer[d + "_scale"]
            for v in fig["spec"]["views"]
            if not v.get("reference_track")
            for layer in v["layers"]
            for d in "xy"
        }
        for scale in fig["spec"]["scales"]:
            if scale["id"] not in experiment:
                continue
            q = scale["quantity"].casefold()
            if q in ("category", "sample", "index", "layout"):
                continue
            unit = scale["unit"]
            quantities[q][unit].add(fig["name"])
            if scale["dimension"] == "y":
                key = (tuple(scale["domain"]), scale["transform"], scale["direction"])
                ranges[q, unit][key].add(fig["name"])
    for q, units in sorted(quantities.items()):
        if len(units) > 1 and len(set.union(*units.values())) > 1:
            yield dict(
                code="mixed_units",
                quantity=q,
                units={k: sorted(v) for k, v in sorted(units.items())},
            )
    for (q, unit), domains in sorted(ranges.items()):
        if len(domains) > 1 and len(set.union(*domains.values())) > 1:
            yield dict(
                code="different_y_ranges",
                quantity=q,
                unit=unit,
                ranges=[
                    dict(domain=list(d), scale=t, direction=r, panels=sorted(panels))
                    for (d, t, r), panels in sorted(domains.items())
                ],
            )


def compact(facts):
    return [{k: v for k, v in row.items() if k not in {"comparisons", "bounds"}} for row in facts]


def changes(old, new):
    def index(rows):
        keys = (
            "plot_id",
            "view_id",
            "sample_id",
            "specimen_id",
            "condition",
            "component",
            "channel",
            "quantity",
        )
        grouped = defaultdict(list)
        for row in rows:
            grouped[tuple(row[k] for k in keys)].append(row)
        return {(key, i): v for key, items in grouped.items() for i, v in enumerate(items)}

    before, after = index(old), index(new)
    for key in dict.fromkeys([*before, *after]):
        a, b = before.get(key), after.get(key)
        row = b or a
        if (
            a
            and b
            and all(a[k] == b[k] for k in ("values_sha256", "unit", "error_definition", "n"))
        ):
            continue
        yield dict(
            panel=row["panel"],
            view_id=row["view_id"],
            sample_id=row["sample_id"],
            quantity=row["quantity"],
            change="updated" if a and b else "added" if b else "removed",
            before=a,
            after=b,
        )


def remember(log, doc, grid, gen):
    """Keep identifiers and numeric summaries after full undo snapshots expire."""
    entry = dict(generation=gen, mapping=mapping(doc, grid), grid_hash=project.digest(grid))
    if not log["timeline"] or entry != log["timeline"][-1]:
        log["timeline"].append(entry)
    if gen not in log["facts"]:
        log["facts"][gen] = compact(r for fig in doc["figures"] for r in panel_facts(fig))


def archive(study, state, doc):
    path = study.path(".sciplot/history/ledger.json", ".sciplot", exists=False)
    if "ledger_sha256" in state:
        log = read(path)
        if project.digest(log) != state["ledger_sha256"] or log["project_id"] != doc["project_id"]:
            raise ValueError("Manuscript history does not match the accepted study.")
    else:
        log = dict(project_id=doc["project_id"], timeline=[], facts={})
        for row in reversed(history.records(study)):
            key = project.digest(row)
            snapshot = study.path(f".sciplot/history/{key}.sciplot", ".sciplot")
            past, gen = project.read(snapshot)
            if gen != row["generation"] or past["project_id"] != doc["project_id"]:
                raise ValueError("Invalid manuscript history snapshot.")
            remember(log, past, row["grid"], gen)
    return path, log


def preserve(study, files):
    """Called under the writer lease for both accepted proposals and manual plate edits."""
    state = read(study.state)
    if study.file not in files and state["grid"] == files[study.state]["grid"]:
        return
    doc, gen = study.view_document()
    if gen is None:
        return
    path, log = archive(study, state, doc)
    remember(log, doc, state["grid"], gen)
    path.parent.mkdir(exist_ok=True)
    files[path] = log
    files[study.state]["ledger_sha256"] = project.digest(log)


def transitions(timeline):
    from itertools import pairwise

    for left, right in pairwise(timeline):
        for pid, before in left["mapping"].items():
            after = right["mapping"].get(pid)
            if after == before:
                continue
            yield dict(
                plot_id=pid,
                historical_panel=before["panel"],
                panel=after["panel"] if after else None,
                historical=before["figure"],
                current=after["figure"] if after else None,
                before=before,
                after=after,
                generation=right["generation"],
                grid_hash=right["grid_hash"],
            )


def main_mapping(all_panels):
    return {pid: row for pid, row in all_panels.items() if row["section"] != "rebuttal"}


def ledger(study, baseline_sample=None, since_generation=None, since_milestone=None):
    if since_milestone is not None and since_generation is not None:
        raise ValueError("Choose since_generation or since_milestone, not both.")
    with study.locked(readonly=True):
        state = read(study.state)
        doc, gen = study.view_document()
        pending_rows = proposals.listing(study, pending=True)
        pending = len(pending_rows)
        from . import selection

        scanned = {}
        stale_count = sum(
            selection.status(study, state, gen, row, scanned)["stale"] for row in pending_rows
        )
        actionable_count = pending - stale_count
        if since_milestone is not None:
            from .milestones import load

            info, past = load(study, state, doc, since_milestone)
            log = dict(timeline=[], facts={})
            remember(log, past, info["grid"], info["generation"])
        else:
            _, log = archive(study, state, doc)
    grid = state["grid"]
    remember(log, doc, grid, gen)
    timeline = log["timeline"]
    reference = (
        since_generation
        or state.get("last_export_generation")
        or state.get("submission_generation")
    )
    if since_milestone is not None:
        reference = info["generation"]
    if since_generation is not None:
        if not isinstance(since_generation, str) or since_generation not in log["facts"]:
            raise ValueError("Unknown since_generation for this study.")
        start = next(i for i, t in enumerate(timeline) if t["generation"] == since_generation)
        timeline = timeline[start:]
    full_doc = doc
    doc = sections.manuscript(doc, grid)
    standard = dictionary(doc)
    replies = []
    if doc is not full_doc:
        standard = {sid: row for sid, row in standard.items() if row["panels"]}
        figures = {f["plot_id"]: f for f in full_doc["figures"]}
        for pid, row in timeline[-1]["mapping"].items():
            if row["section"] == "rebuttal":
                observations = list(panel_facts(figures[pid]))
                comparisons(observations, baseline_sample)
                replies.append(dict(plot_id=pid, **row, quantitative_facts=observations))
    timeline = [dict(t, mapping=main_mapping(t["mapping"])) for t in timeline]
    if baseline_sample is not None and (
        not isinstance(baseline_sample, str)
        or baseline_sample not in standard
        and (since_milestone is None or baseline_sample not in dictionary(past))
    ):
        raise ValueError("Unknown baseline_sample.")
    facts = [r for fig in doc["figures"] for r in panel_facts(fig)]
    comparisons(facts, baseline_sample)
    current = timeline[-1]["mapping"]
    prior = log["facts"].get(reference) if reference else None
    if prior is not None:
        # Grid-only changes do not change the v4 generation. Use the grouping
        # reviewed at export when comparing with the last formal submission.
        reference_grid = None
        if since_generation is None and since_milestone is None:
            reference_grid = state.get("last_export_grid", state.get("submission_grid"))
        candidates = [t for t in timeline if t["generation"] == reference]
        if candidates:
            before = next(
                (t for t in candidates if t["grid_hash"] == reference_grid), candidates[0]
            )
            prior = [r for r in prior if r["plot_id"] in before["mapping"]]
    links = lineage.graph(state, full_doc)
    extra = {}
    if since_milestone is not None:
        extra = dict(
            since_milestone=since_milestone,
            milestone_diff=milestone_diff(info, past, doc, current, facts, baseline_sample),
        )
    from sciplot_core.current.unit_review import receipt

    return dict(
        **receipt(full_doc["figures"]),
        **extra,
        has_accepted_figures=bool(full_doc["figures"]),
        figure_count=len(full_doc["figures"]),
        current_export=selection.current_export(state, gen),
        pending_proposal_count=pending,
        actionable_proposal_count=actionable_count,
        stale_proposal_count=stale_count,
        **({} if full_doc["figures"] else dict(status="awaiting_first_acceptance")),
        generation=gen,
        grid_hash=project.digest(grid),
        baseline_sample=baseline_sample,
        since_generation=reference,
        comparison_available=prior is not None,
        figure_mapping=dict(
            current=sorted(
                (dict(plot_id=pid, **r) for pid, r in current.items()),
                key=lambda r: (r["group_order"], r["panel_order"]),
            ),
            unplaced=sorted(r["panel"] for r in current.values() if not r["placed"]),
            history=list(transitions(timeline)),
        ),
        sample_dictionary=standard,
        quantitative_facts=facts,
        rebuttal_figures=replies,
        cross_panel_consistency=list(audit(doc, facts, full_doc)),
        impacted_by_recent_updates=list(changes(prior, compact(facts)))
        if prior is not None
        else [],
        drift=lineage.detect_drift(study, state, full_doc, links),
    )


def sample_labels(doc):
    """Exclude unused catalog entries. An ID change cannot be inferred from a label."""
    return {
        sid: dict(
            legend_label=row["legend_label"],
            category_label=row["category_label"],
            overrides=[
                list(pair)
                for pair in sorted(
                    {
                        (e["field"], e["actual"])
                        for e in row["exceptions"]
                        if e["field"] in ("legend_label", "category_label")
                    }
                )
            ],
        )
        for sid, row in dictionary(doc).items()
        if row["panels"]
    }


def numeric_snapshot(row):
    if row is None:
        return None
    values = {
        k: row[k]
        for k in (
            "unit",
            "scope",
            "mean",
            "sd",
            "sem",
            "n",
            "median",
            "min",
            "max",
            "point_count",
            "error_definition",
            "bounds",
            "box",
            "values_sha256",
        )
    }
    ratios = [
        dict(baseline_sample=r["baseline_sample"], pct_change=r["pct_change"])
        for r in row["comparisons"]
    ]
    values["comparisons"] = sorted(ratios, key=project.encode)
    values["pct_change"] = ratios[0]["pct_change"] if len(ratios) == 1 else None
    return values


def numeric_changes(old, new):
    keys = (
        "plot_id",
        "sample_id",
        "view_id",
        "channel",
        "quantity",
        "condition",
        "component",
        "specimen_id",
    )

    def group(rows):
        series = defaultdict(list)
        for row in rows:
            series[tuple(row[k] for k in keys)].append(row)
        return series

    before, after = group(old), group(new)
    for key in dict.fromkeys([*before, *after]):
        left, right = before[key], after[key]
        # For repeated channels use their stable bindings, never their array order.
        many = max(len(left), len(right)) > 1

        def indexed(rows, many=many):
            return {(r["dataset_id"], r["target"]) if many else None: r for r in rows}

        a, b = indexed(left), indexed(right)
        if len(a) != len(left) or len(b) != len(right):
            raise ValueError(f"Ambiguous observation channel in {(left or right)[0]['panel']}.")
        for identity in dict.fromkeys([*a, *b]):
            start, end = a.get(identity), b.get(identity)
            old_values, new_values = numeric_snapshot(start), numeric_snapshot(end)
            if old_values == new_values:
                continue
            row = end or start
            yield dict(
                **dict(zip(keys, key, strict=True)),
                panel=row["panel"],
                target=row["target"],
                change="updated" if start and end else "added" if end else "removed",
                before=old_values,
                after=new_values,
            )


def milestone_diff(info, past, doc, current, facts, baseline):
    from .milestones import number

    old = main_mapping(mapping(past, info["grid"]))
    past = sections.manuscript(past, info["grid"])
    moves = []
    for pid in dict.fromkeys([*old, *current]):
        a, b = old.get(pid), current.get(pid)
        if (
            a
            and b
            and (number(a), a["panel"], a["section"]) == (number(b), b["panel"], b["section"])
        ):
            continue
        moves.append(
            dict(
                plot_id=pid,
                change="updated" if a and b else "added" if b else "removed",
                before=number(a) if a else None,
                after=number(b) if b else None,
                before_name=a["panel"] if a else None,
                after_name=b["panel"] if b else None,
            )
        )
    prior, now = sample_labels(past), sample_labels(doc)
    sample_diff = []
    for sid in sorted(prior.keys() | now.keys()):
        left, right = prior.get(sid), now.get(sid)
        if left != right:
            sample_diff.append(
                dict(
                    sample_id=sid,
                    change="renamed" if left and right else "added" if right else "removed",
                    before=left,
                    after=right,
                )
            )
    original = [r for fig in past["figures"] for r in panel_facts(fig)]
    comparisons(original, baseline)
    shifts = list(numeric_changes(original, facts))
    changed = {r["plot_id"] for r in moves + shifts}
    old_panels = {f["plot_id"]: f for f in past["figures"]}
    unchanged = sum(
        f["plot_id"] not in changed and old_panels.get(f["plot_id"]) == f for f in doc["figures"]
    )
    return dict(
        milestone_id=info["milestone_id"],
        generation=info["generation"],
        figure_renumbering=moves,
        sample_diff=sample_diff,
        numeric_shifts=shifts,
        unchanged_count=unchanged,
    )
