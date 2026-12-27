"""A project-local sample index derived from saved bindings, never from presentation."""

from sciplot_core.plot_grammar.views import unique_bindings, ownership
from collections import Counter
from sciplot_core.rendering_contract.quantities import header
from .view_graph import series_bindings
from . import project
from .figure import token, change_kinds
from .prepare import only_keys


def identities(src):
    if src.get("series_role") in ("reference", "literature"):
        return
    if "row_samples" in src.get("link", {}):
        for sid in src["link"]["row_samples"]:
            yield sid, sid, "sample_id"
    elif "categories" in src:
        for category in src["categories"]:
            key = src.get("category_ids", {}).get(category)
            yield category, key or category, "sample_id" if key else "category"
    else:
        key = src.get("sample_id")
        yield None, key or src["sample"], "sample_id" if key else "original_name"


def panel_entries(fig):
    """One projection for impact, revision targets and the submission trace sheet."""
    for layer, src in unique_bindings(fig):
        if layer["role"] == "media":
            continue
        view = ownership(fig["spec"], layer["id"])
        sid = src["dataset_id"]
        data = fig["datasets"][sid]
        cols = data["columns"]
        scalar = cols.get("z")
        origin = data["provenance"]["sources"][0]
        link = src.get("link", {})
        for index, (category, key, via) in enumerate(identities(src), 1):
            record = src.get("statistics", {}).get(category, src.get("mean_evidence", {}))
            if "statistic_id" in src:
                record = fig["statistics"][src["statistic_id"]]
            count = len(cols["x"]["values"])
            if "row_samples" in link:
                count = cols["y"]["values"].count(index)
            elif "categories" in src and not link:
                count = cols["x"]["values"].count(index)
            display = category or layer["label"]
            if link:
                display = view["axes"][1]["tick_labels"][index - 1] if scalar else layer["label"]
            binding = dict(
                plot_id=fig["plot_id"],
                dataset_id=sid,
                category=category,
                name=fig["name"],
                rule_id=fig["rule_id"],
                revision=fig["revision"],
                sample_id=key,
                match=via,
                confirmed=via == "sample_id",
                display=display,
                original_name=category or src["sample"],
                quantity=link.get("z")
                or (header(scalar["label"])[0] if scalar else src["y_quantity"]),
                unit=(scalar or cols["y"])["unit"],
                file=src["file"],
                sha256=origin["sha256"],
                sheet=origin["table_selection"]["sheet"],
                points=count,
                condition=link.get("condition", record.get("condition")),
                can_revise=not scalar and not link and "statistic_id" not in src,
                **(
                    {k: src[k] for k in ("binding_id", "specimen_id", "statistic_role") if k in src}
                    if "bindings" in fig
                    else {}
                ),
            )
            if link:
                binding["link"] = link
            if "dimensions" in record:
                binding.update(
                    dimensions={
                        d: dict(
                            quantity=r["quantity"],
                            unit=r["unit"],
                            replicates=r["n"],
                            statistic="mean ± SEM" if "sem" in r else "mean ± sample SD",
                        )
                        for d, r in record["dimensions"].items()
                    }
                )
            elif record:
                binding.update(
                    replicates=len(record["values"]),
                    statistic="mean ± SEM"
                    if "sem" in record
                    else src.get("interval", link.get("statistic", "mean ± sample SD")),
                )
                if "review_with" in record:
                    binding["review_with"] = record["review_with"]
            elif "boxes" in src:
                binding.update(replicates=count, statistic="external box")
                if "box_review" in src:
                    binding["review_with"] = src["box_review"][key]["review_with"]
            yield binding


def entries(doc):
    rows = [item for f in doc["figures"] for item in panel_entries(f)]
    counts = Counter(item["sample_id"] for item in rows)
    for item in rows:
        if not item["confirmed"] and counts[item["sample_id"]] > 1:
            item.update(can_revise=False, needs_binding=True)
    return rows


def matches(doc, sample_id):
    if not isinstance(sample_id, str) or not sample_id.strip():
        raise ValueError("Supply an exact sample ID.")
    return [item for item in entries(doc) if item["sample_id"] == sample_id]


def inventory(path, sample_id=None):
    from .snapshot import open_source

    path, doc, gen = open_source(path)
    result = {"project_id": doc["project_id"], "generation": gen}
    from .external_stats import pending

    rows = entries(doc)
    if sample_id is not None and (not isinstance(sample_id, str) or not sample_id.strip()):
        raise ValueError("Supply an exact sample ID.")
    hits = [r for r in rows if sample_id is None or r["sample_id"] == sample_id]
    affected = {}
    downstream = {}
    for item in hits:
        if ref := item.get("review_with"):
            downstream.setdefault((ref["plot_id"], ref["dataset_id"]), []).append(item["name"])
    for hit in hits:
        if "link" in hit:
            table = hit["link"]["table"]
            users = affected.setdefault(table, dict(panels=[], review_panels=[]))
            if hit["name"] not in users["panels"]:
                users["panels"].append(hit["name"])
            for name in downstream.get((hit["plot_id"], hit["dataset_id"]), []):
                if name not in users["review_panels"]:
                    users["review_panels"].append(name)
    result.update(
        tables=affected,
        workbooks=[
            group
            for group in doc.get("paper", {}).get("workbooks", [])
            if any(k in affected for k in group)
        ],
        statistics_pending=[
            s for s in pending(doc) if sample_id is None or s.get("sample_id") == sample_id
        ],
    )
    if sample_id is None:
        return {**result, "entries": hits}
    return {
        **result,
        "sample_id": sample_id,
        "matches": hits,
        "also_named": [
            item
            for item in rows
            if item["sample_id"] != sample_id
            and sample_id in (item["original_name"], item["display"])
        ],
    }


def bind(path, request):
    from .changes import run

    return run("bind", path, request)


def restyle(edit, request):
    from .linked import profiles
    from .paper_style import style_panel
    from .figure import fit

    doc = edit.doc
    if "paper" not in doc:
        raise ValueError("No linked paper profiles.")
    styles = doc["paper"]["samples"]
    edits = []
    seen = set()
    for patch in request["profiles"]:
        only_keys(patch, {"sample_id", "color", "marker", "label", "conditions"})
        sid = patch["sample_id"]
        if sid not in styles or sid in seen:
            raise ValueError("Select each existing paper sample once.")
        seen.add(sid)
        before = styles[sid]
        after = {**before, **{k: v for k, v in patch.items() if k != "sample_id"}}
        if "conditions" in patch:
            after["conditions"] = {
                **before.get("conditions", {}),
                **patch["conditions"],
            }
        edits.append(dict(sample_id=sid, before=before, after=after))
        styles[sid] = after
    profiles({"samples": styles})
    plots = []
    for fig in doc["figures"]:
        old = token(fig)
        if any(
            "link" in s and any(key in seen for _, key, _ in identities(s)) for s in fig["sources"]
        ):
            style_panel(fig, styles, restyle=True)
            from .view_graph import bind_series

            bind_series(fig, doc)
        elif fig.get("sample_contract"):
            from .view_graph import restyle_profiles

            restyle_profiles(fig, doc, seen)
        else:
            continue
        if token(fig) == old:
            continue
        warnings = fit(fig)
        edit.touch(fig, warnings)
        new = token(fig)
        kinds = change_kinds(old, new)
        if "source" in kinds:
            raise ValueError("A paper style must not change the measurements.")
        plots.append(dict(**new, name=fig["name"], change_kinds=kinds, warnings=warnings))
    if not plots:
        raise ValueError("No linked figure would change.")
    return dict(plots=plots, changes=edits)


def rebind(edit, request):
    doc = edit.doc
    available = {(e["plot_id"], e["dataset_id"], e["category"]): e for e in entries(doc)}
    changed, edits = {}, []
    for b in request["bindings"]:
        only_keys(b, {"plot_id", "dataset_id", "category", "sample_id"})
        pid, sid, cat = b["plot_id"], b["dataset_id"], b.get("category")
        entry = available.pop((pid, sid, cat), None)
        value = b["sample_id"]
        if not entry or not isinstance(value, str) or not value or value.strip() != value:
            raise ValueError("Choose each existing entry once and give it a nonempty ID.")
        if "link" in entry:
            raise ValueError("Linked identities are bound to the sample row.")
        if entry["confirmed"] and entry["sample_id"] == value:
            raise ValueError("This binding already exists.")
        fig = project.select(doc, pid)
        src = next(s for s in fig["sources"] if s["dataset_id"] == sid)
        if cat is None:
            src["sample_id"] = value
        else:
            src.setdefault("category_ids", {})[cat] = value
        edits.append({**entry, "new_sample_id": value})
        changed[pid] = fig
    for fig in changed.values():
        if not series_bindings(fig):
            raise ValueError("Use replace to change a named graph's identities.")
        from .view_graph import bind_series

        bind_series(fig, doc)
        for src in fig["sources"]:
            counts = Counter(key for _, key, _ in identities(src))
            if any(n > 1 for n in counts.values()):
                raise ValueError("Distinct categories in the same table require distinct IDs.")
        edit.touch(fig)
    return {"changes": edits, "plots": [token(f) for f in changed.values()]}
