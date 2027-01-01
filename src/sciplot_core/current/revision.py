"""One sample, explicit targets, one guarded project write."""

from sciplot_core.plot_grammar.views import layers as all_layers
from .view_graph import series_bindings
from . import project
from .linked import include_sheets, pair, source_label, register
from .observations import differences, grid_row, statistic_changes, summarize
from .contracts import rule_for
from .figure import fit, token, change_kinds
from .prepare import COLUMNS, archive_script, measurements, only_keys
from .samples import matches
from sciplot_core.rendering_contract.quantities import header


class FitReviewRequired(ValueError):
    reason_code = "statistics_pending"

    def __init__(self, fig, source):
        table = source.get("link", {}).get("table")
        self.issues = [
            dict(name=fig["name"], method="fit", table=table, layer=source["dataset_id"])
        ]
        super().__init__(f"{fig['name']}: review the fit against the updated observations.")


def check_fits(fig, changed, reviewed):
    """Explicit dependency graphs handle composites. Pair ordinary fits by specimen."""
    measured = [s for s in fig["sources"] if s.get("series_role") not in ("fit", "fit_component")]
    for model in fig["sources"]:
        if (
            "derived" in fig.get("bindings", {}).get(model["binding_id"], {}).get("input", {})
            or model.get("series_role") not in ("fit", "fit_component")
            or model["dataset_id"] in reviewed
        ):
            continue
        linked = [s for s in measured if s.get("sample_id") == model.get("sample_id")]
        if model["dataset_id"] in changed or any(
            s["dataset_id"] in changed for s in linked or measured
        ):
            raise FitReviewRequired(fig, model)


def _category_change(fig, old, src, hit, a, b):
    cats = old["categories"]
    if src.get("categories") != cats:
        raise ValueError("Preserve the complete category list and order.")
    category = hit["category"]
    if category is None and "sample_id" in old:
        return None, {}  # One named series through every stage.
    i = cats.index(category)

    def remaining(cols):
        keys = sorted(cols)
        return [
            tuple(cols[k]["values"][j] for k in keys)
            for j, x in enumerate(cols["x"]["values"])
            if x != i + 1
        ]

    if remaining(a) != remaining(b):
        raise ValueError(
            "Another category changed. Supply a table changing only the selected sample."
        )
    if "boxes" not in old:
        return i, {}
    summary = src["boxes"][category]

    def group(cols):
        return [
            y for x, y in zip(cols["x"]["values"], cols["y"]["values"], strict=True) if x == i + 1
        ]

    before, after = group(a), group(b)
    if not all(min(after) <= summary[k] <= max(after) for k in ("q1", "median", "q3", "mean")):
        raise ValueError("The supplied box summary is outside the measurements.")
    detail = {
        "category_before": {"points": len(before), "box": old["boxes"][category]},
        "category_after": {"points": len(after), "box": summary},
    }
    old["boxes"][category] = summary
    layer = next(
        item for item in all_layers(fig["spec"]) if item["dataset_id"] == old["dataset_id"]
    )
    mark = next(m for m in layer["marks"] if m["type"] == "boxplot" and m["position"] == i + 1)
    mark["summary"] = summary
    return None, detail


def _facts(dataset, row):
    return {
        "sha256": dataset["provenance"]["sources"][0]["sha256"],
        "points": len(next(iter(dataset["columns"].values()))["values"]),
        "columns": {k: c["label"] for k, c in dataset["columns"].items()},
        **(
            {"selected": {k: c["values"][row] for k, c in dataset["columns"].items() if k != "x"}}
            if row is not None
            else {}
        ),
        "ranges": {
            role: [min(values), max(values)]
            for role, col in dataset["columns"].items()
            if role not in ("text", "group_id", "ring_id")
            and (values := [v for v in col["values"] if type(v) in (int, float)])
        },
    }


def summary_raw_change(old, src, unit):
    from itertools import zip_longest

    pairs = zip_longest(old.get("raw_y", []), src["raw_y"])
    return summarize(("raw_y", i, a, b, unit) for i, (a, b) in enumerate(pairs, 1) if a != b)


def _replace(doc, fig, hit, prepared, sample_id, cache, *, allow_equal=False):
    from copy import deepcopy
    from .view_graph import rebind, binding_key

    if series_bindings(fig):
        return rebind(
            fig, doc, prepared, cache, selection=(hit, sample_id), incremental=allow_equal
        )
    if "source" not in prepared:
        raise ValueError("Specify the prepared source.")
    sid = hit["dataset_id"]
    old = next(s for s in fig["sources"] if s["dataset_id"] == sid)
    original = fig["datasets"][sid]
    if "statistic_role" in old:
        raise ValueError("Replace joint statistics by binding ID with both tables.")
    patch = {k: v for k, v in prepared.items() if k != "script"}
    split = "category_slot" in old
    key = binding_key(old["binding_id"]) if split else old["binding_id"]
    candidate = deepcopy(fig) if split else fig
    rebind(
        candidate,
        doc,
        dict(
            bindings={key: patch},
            **({"script": prepared["script"]} if "script" in prepared else {}),
        ),
        cache,
    )
    new = candidate["datasets"][sid]
    if split and any(
        old_ds["columns"] != candidate["datasets"][other]["columns"]
        for other, old_ds in fig["datasets"].items()
        if other != sid and binding_key(other) == key
    ):
        raise ValueError(
            "Another category changed. Supply a table changing only the selected sample."
        )
    if original == new or split and original["columns"] == new["columns"]:
        if allow_equal:
            return None
        raise ValueError("No measurement changed for this target.")
    if split:
        fig.update(candidate)
    return dict(
        hit,
        before=_facts(original, None),
        after=_facts(new, None),
        new_file=next(s["file"] for s in fig["sources"] if s["dataset_id"] == sid),
        new_script=fig["script"],
    )


def replace_selected(doc, fig, hit, prepared, sample_id, cache, *, allow_equal):
    if "link" not in hit:
        only_keys(prepared, (COLUMNS - {"sample_id", "label"}) | {"script", "box"})
        if not {"source", "x", "y"} <= prepared.keys():
            raise ValueError("Specify the prepared source and both columns explicitly.")
    sid = hit["dataset_id"]
    old = next(s for s in fig["sources"] if s["dataset_id"] == sid)
    original = fig["datasets"][sid]
    name, rule = rule_for(fig["rule_id"])
    opts = dict(prepared)
    if "boxes" in old and "link" not in old:
        if not isinstance(opts.get("box"), dict):
            raise ValueError("Supply the processed replicates and selected category box summary.")
        opts["boxes"] = {**old["boxes"], hit["category"]: opts.pop("box")}
    data, records, axes, cats = measurements(opts, name, rule, cache)
    if len(records) != 1:
        raise ValueError("Select exactly one replacement dataset.")
    src = records[0]
    new = data[src["dataset_id"]]
    origin = new["provenance"]["sources"][0]
    # An arbitrary header such as "Stress" may be shared by many files.
    # Reject explicit contrary identifiers or the exact other bound column.
    if not cats and hit.get("link", {}).get("layout") != "records":
        heading = header(new["columns"]["y"]["label"])[0]
        for other in fig["sources"]:
            identity = other.get("sample_id", other["sample"])
            if identity == sample_id:
                continue
            source = fig["datasets"][other["dataset_id"]]["provenance"]["sources"][0]
            if heading == identity or (
                source["sha256"] == origin["sha256"]
                and source["table_selection"]["sheet"] == origin["table_selection"]["sheet"]
                and source["column_indices"]["y"] == origin["column_indices"]["y"]
            ):
                raise ValueError("Selected column identifies another series in this figure.")
    if origin["table_selection"]["sample_row"] is not None:
        previous = original["provenance"]["sources"][0]["table_selection"]
        identity = previous.get(
            "sample_value", source_label(sample_id, hit.get("link", {}).get("condition"))
        )
        if origin["table_selection"]["sample_value"] != identity:
            raise ValueError("The prepared sample row identifies a different sample.")
    a, b = original["columns"], new["columns"]
    scales = {s["dimension"]: s for s in fig["spec"]["scales"]}
    if (
        a.keys() != b.keys()
        or any(a[k]["unit"] != b[k]["unit"] for k in a)
        or src["y_quantity"] != old["y_quantity"]
        or axes["x"]["quantity"] != scales["x"]["quantity"]
    ):
        raise ValueError("Keep the same physical quantities, units and interval columns.")
    i, category_change = None, {}
    if cats and "link" in old:
        if (
            src.get("category_ids") != old.get("category_ids")
            or src.get("categories") != old["categories"]
        ):
            raise ValueError("Keep the bound sample identity.")
        position = a["x"]["values"][0]
        b["x"]["values"] = [position] * len(b["y"]["values"])
        if "statistics" in old or "box_review" in old:
            field = "statistics" if "statistics" in old else "box_review"
            prior = old[field][sample_id]
            if "review_with" in prior:
                src[field][sample_id].update(review_with=prior["review_with"], checked_hash=None)
    elif cats:
        i, category_change = _category_change(fig, old, src, hit, a, b)
    if "link" in old:
        extra = summarize(statistic_changes(old, src, sample_id, hit["unit"]))
        if extra:
            category_change["delta"] = extra
    if "row_samples" in old.get("link", {}):
        # The source rows keep their original order. Only the measured coordinates
        # identify cells, so sorting the input alone must not dirty a panel.
        def cells(cols):
            return sorted(zip(*(cols[k]["values"] for k in ("x", "y", "z")), strict=True))

        same = cells(a) == cells(b)
    else:
        same = all(a[k]["values"] == b[k]["values"] for k in a)
    # A linked summary keeps its own evidence. Inserting another sample's
    # replicate may move the summary row without changing any of its measurements.
    if (
        old.get("link", {}).get("layout") == "records"
        and not cats
        and "z" not in b
        and "mean_evidence" not in old
    ):
        if old.get("specimen_id") != src.get("specimen_id"):
            raise ValueError("A replacement must preserve the measured specimen ID.")
        previous = original["provenance"]["sources"][0]
        if any(previous[k] != origin[k] for k in ("rows", "column_indices")):
            same = False
    if "quality_flag" in old and "quality_flag" not in src:
        raise ValueError("Preserve the measured status column.")
    if old.get("quality_flag") != src.get("quality_flag") or old.get("dictionaries") != src.get(
        "dictionaries"
    ):
        same = False
    if "raw_y" in old and "raw_y" not in src:
        raise ValueError("Keep the unshifted DSC raw_y channel when replacing measurements.")
    if old.get("raw_y") != src.get("raw_y"):
        # A changed scan can look identical once translated for display.
        raw_delta = summary_raw_change(old, src, b["y"]["unit"])
        category_change.setdefault("delta", {}).update(raw_delta)
    if "model_span" in old.get("link", {}):
        layer = next(x for x in all_layers(fig["spec"]) if x["dataset_id"] == sid)
        span = old["link"]["model_span"]
        if layer["model_span"] != span:
            category_change["delta"] = {"model_span": [layer["model_span"], span]}
            layer["model_span"] = span
    if not category_change and same:
        if allow_equal:
            return None
        raise ValueError("No measurement changed for this target.")
    if "link" in old and (cats or "mean_evidence" in old):
        for key in (
            "statistics",
            "box_review",
            "boxes",
            "statistic_rows",
            "mean_evidence",
        ):
            if key in src:
                old[key] = src[key]
    if "boxes" in src and "link" in old or "z" in b:
        layer = next(layer for layer in all_layers(fig["spec"]) if layer["dataset_id"] == sid)
        for mark in layer["marks"]:
            if mark["type"] == "boxplot":
                mark["summary"] = src["boxes"][sample_id]
            if mark["type"] == "scalar_grid":
                from .figure import grid_values, grid_extent

                profiles = rule["y"] == "category" or "row_samples" in old.get("link", {})
                mark["grid"] = grid_values(b, profiles=profiles)
                if mark.get("automatic_color_range"):
                    z = b["z"]["values"]
                    mark["color_range"] = [min(z), max(z)]
                for axis, scale in scales.items():
                    lo, hi = grid_extent(mark["grid"], b, axis, profiles=profiles)
                    scale["domain"] = [lo, hi]
                    scale["domain_rule"]["minimum"]["value"] = lo
                    scale["domain_rule"]["maximum"]["value"] = hi
    for key in ("quality_flag", "dictionaries"):
        if key in src:
            old[key] = src[key]
    if "raw_y" in src:
        old.update({k: src[k] for k in ("raw_y", "raw_y_header", "raw_y_column")})
    if "radar_values" in old:
        old.update(radar_values=src["radar_values"], axis_columns=src["axis_columns"])
    new["id"] = origin["source_id"] = sid
    fig["datasets"][sid] = new
    fig["bindings"][old["binding_id"]]["input"]["columns"] = {
        k: v["label"] for k, v in new["columns"].items()
    }
    old["file"] = src["file"]
    old.pop("relative_path", None)
    if "relative_path" in src:
        old["relative_path"] = src["relative_path"]
    # A script from the previous table cannot claim a new series.
    if fig["script"]:
        for record in fig["sources"]:
            record["script"] = fig["script"]
        fig["script"] = None
    old["script"] = archive_script(doc, prepared.get("script"), cache)
    return {
        **hit,
        **category_change,
        "before": _facts(original, i),
        "after": _facts(new, i),
        "new_file": src["file"],
        "new_script": old["script"],
    }


def revise(path, request):
    from .changes import run

    return run("revise", path, request)


def update(edit, request):
    doc = edit.doc
    updates = request["updates"]
    sample = request["sample_id"]
    remaining = {(h["plot_id"], h["dataset_id"]): h for h in matches(doc, sample)}
    changed, cache, details = {}, edit.cache, []
    for item in updates:
        only_keys(item, {"plot_id", "dataset_id", "prepared"})
        key = (item["plot_id"], item["dataset_id"])
        hit = remaining.pop(key, None)
        if hit and hit.get("needs_binding"):
            raise ValueError("Ambiguous name. Use plot bind to confirm the sample identity first.")
        if not hit or not hit["can_revise"]:
            raise ValueError("Choose each supported target once from this sample's impact list.")
        fig = project.select(doc, key[0])
        if key[0] not in changed:
            changed[key[0]] = token(fig)
        details.append(_replace(doc, fig, hit, item["prepared"], sample, cache))
    for pid in changed:
        selected = {row["dataset_id"] for row in details if row["plot_id"] == pid}
        check_fits(project.select(doc, pid), selected, selected)
    return review(
        edit,
        request,
        changed,
        details,
        {"sample_id": sample, "not_selected": list(remaining.values())},
    )


def review(edit, request, changed, details, extra):
    doc = edit.doc
    plots = []
    for pid, old in changed.items():
        fig = project.select(doc, pid)
        warnings = fit(fig)
        edit.touch(fig, warnings)
        new = token(fig)
        plots.append(
            {
                **new,
                "change_kinds": change_kinds(old, new),
                "warnings": warnings,
                "domains": {
                    s["id"] if not series_bindings(fig) else s["dimension"]: s["domain"]
                    for s in fig["spec"]["scales"]
                },
            }
        )
    from .external_stats import pending

    blocked = {issue["plot_id"] for issue in pending(doc)}
    impacted = []
    for f in doc["figures"]:
        pid = f["plot_id"]
        if pid not in changed and pid not in blocked:
            continue
        code = f["name"]
        impacted.append(
            dict(
                name=code,
                plot_id=pid,
                edited=pid in changed,
                review_required=pid in blocked,
            )
        )
    result = {
        "impact": impacted,
        "project_id": doc["project_id"],
        **extra,
        "changes": details,
        "plots": plots,
    }
    if "refresh" in request:
        result["unaffected_plots"] = [
            f["plot_id"]
            for f in doc["figures"]
            if f["plot_id"] not in changed and f["plot_id"] not in blocked
        ]
    return result


def refresh(edit, request):
    from .samples import entries

    doc, gen = edit.doc, edit.generation
    pending = {}
    for item in request["refresh"]:
        only_keys(item, {"table", "source", "script", "review"})
        if type(item.get("review", False)) is not bool:
            raise ValueError("Use review=true only for a reviewed statistics or fit table.")
        if item["table"] in pending:
            raise ValueError("Supply each table once.")
        pending[item["table"]] = item
    workbooks = include_sheets(doc, pending)
    cache, changed, details, unchanged = edit.cache, {}, [], []
    reviews = []
    previous = doc.get("paper", {}).get("tables", {}).copy()
    tables = register(
        doc,
        {k: {"source": item["source"]} for k, item in pending.items()},
        cache,
        refreshing=True,
    )
    table_changes = [
        dict(table=k, before=previous.get(k, {}).get("sha256"), after=v["source"].sha256)
        for k, v in tables.items()
        if v["source"].sha256 != previous.get(k, {}).get("sha256")
    ]
    targets = entries(doc)
    from .view_graph import binding_key, rebind

    for graph in doc["figures"]:
        selected = [s for s in graph["sources"] if s.get("paper_table") in pending]
        if not selected:
            continue
        patches = {}
        for source in selected:
            key = binding_key(source["binding_id"])
            name = source["paper_table"]
            patch = dict(source=pending[name]["source"], sha256=tables[name]["source"].sha256)
            if role := source.get("input_role") or source.get("statistic_role"):
                patches.setdefault(key, {})[role] = patch
            else:
                patches[key] = patch
        old = token(graph)
        rebind(graph, doc, dict(bindings=patches), cache, incremental=True)
        if old != token(graph):
            changed[graph["plot_id"]] = old
            details.extend(
                dict(
                    plot_id=graph["plot_id"],
                    dataset_id=s["dataset_id"],
                    name=graph["name"],
                    table=s["paper_table"],
                )
                for s in selected
            )
    for hit in targets:
        link = hit.get("link")
        if not link or link["table"] not in pending:
            continue
        table = link["table"]
        item = pending[table]
        pid = hit["plot_id"]
        sid = hit["sample_id"]
        fig = project.select(doc, pid)
        matrix = link.get("row_samples")
        if matrix and matrix[0] != sid:
            continue
        original = changed.get(pid) or token(fig)
        args = pair(tables[table]["source"], fig["rule_id"], sid, link, cache)
        if "quality_flag" in link:
            args["quality_flag"] = link["quality_flag"]
        if link.get("form") == "point":
            args["marks"] = "point"
        if item.get("review") and link.get("review_panel"):
            reviews.append((fig, hit))
        args["script"] = item.get("script")
        before = fig["datasets"][hit["dataset_id"]]["columns"]
        result = _replace(doc, fig, hit, args, sid, cache, allow_equal=True)
        if result is None:
            if matrix:
                unchanged.extend(row for row in targets if row["plot_id"] == pid)
            else:
                unchanged.append(hit)
            continue
        changed[pid] = original
        after = fig["datasets"][hit["dataset_id"]]["columns"]
        if matrix:
            for row in targets:
                if row["plot_id"] != pid:
                    continue
                slot = matrix.index(row["sample_id"]) + 1
                left, right = grid_row(before, slot), grid_row(after, slot)
                delta = differences(left, right)
                if delta:
                    details.append({**result, **row, "delta": delta})
                else:
                    unchanged.append(row)
            continue
        result.setdefault("delta", {}).update(differences(before, after))
        details.append(result)
    from .records import coverage

    unused = coverage(cache, doc.get("paper", {}).get("samples", {}))
    fit_tables = set()
    for fig in doc["figures"]:
        reviewed = set()
        for source in fig["sources"]:
            table = source.get("link", {}).get("table")
            if source.get("series_role") in ("fit", "fit_component") and pending.get(table, {}).get(
                "review"
            ):
                fit_tables.add(table)
                reviewed.add(source["dataset_id"])
        if fig["plot_id"] in changed:
            changed_ids = {row["dataset_id"] for row in details if row["plot_id"] == fig["plot_id"]}
            check_fits(fig, changed_ids, reviewed)
    invalid = (
        {name for name, item in pending.items() if item.get("review")}
        - fit_tables
        - {hit["link"]["table"] for _, hit in reviews}
    )
    if invalid:
        raise ValueError(
            f"Review requires a linked statistics or fit dependency: {sorted(invalid)}."
        )
    from .external_stats import fingerprint

    for fig, hit in reviews:
        pid, sid, data_id = hit["plot_id"], hit["sample_id"], hit["dataset_id"]
        src = next(s for s in fig["sources"] if s["dataset_id"] == data_id)
        record = src.get("statistics", src.get("box_review"))[sid]
        checked = fingerprint(doc, record["review_with"], sid, record["condition"])
        if checked == record.get("checked_hash"):
            continue
        if pid not in changed:
            changed[pid] = token(fig)
        if hit in unchanged:
            unchanged.remove(hit)
            facts = _facts(fig["datasets"][data_id], 0)
            details.append({**hit, "before": facts, "after": facts, "delta": {}})
        detail = next(d for d in details if (d["plot_id"], d["dataset_id"]) == (pid, data_id))
        detail["reviewed_against"] = hit["link"]["review_panel"]
        record["checked_hash"] = checked
    if not details and not table_changes:
        raise ValueError("No linked measurement changed. No revision required.")
    doc["paper"]["last_refresh"] = {
        "base_generation": gen,
        "changes": details,
        "tables": table_changes,
    }
    return review(
        edit,
        request,
        changed,
        details,
        {
            "table_changes": table_changes,
            "workbooks_checked": workbooks,
            "unselected_records": unused,
            "unchanged": unchanged,
        },
    )
