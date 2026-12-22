"""Explicit review dependencies. Representative traces never generate statistics."""

from math import isclose
from .observations import validate_statistics
from . import project
from .contracts import rule_for
from .prepare import only_keys
from .figure import token


def fingerprint(doc, ref, sample, condition):
    only_keys(ref, {"plot_id", "dataset_id"})
    f = project.select(doc, ref["plot_id"])
    src = next((s for s in f["sources"] if s["dataset_id"] == ref["dataset_id"]), None)
    if (
        not src
        or src.get("sample_id") != sample
        or src.get("link", {}).get("condition") not in (None, condition)
    ):
        raise ValueError("Review source must identify the same sample and condition.")
    return project.digest([src["y_quantity"], f["datasets"][ref["dataset_id"]]["columns"]])


def bind_dependencies(doc, added, origin=None):
    """Resolve each explicit review link to one immutable curve identity."""
    for f in added:
        for src in f["sources"]:
            link = src.get("link", {})
            code = link.get("review_panel")
            if not code:
                continue
            sid, condition = src["sample_id"], link["condition"]
            if sid not in src.get("statistics", src.get("box_review", {})):
                raise ValueError("review_with requires individual values with a summary or box.")
            required = rule_for(f["rule_id"])[1].get("review_from")
            candidates = [
                {"plot_id": other["plot_id"], "dataset_id": s["dataset_id"]}
                for other in doc["figures"]
                if other["name"] == code and other is not f
                for s in other["sources"]
                if "link" in s
                and (required is None or s["y_quantity"] == required)
                and "categories" not in s
                and "z" not in s["link"]
                and s["sample_id"] == sid
                and s["link"]["condition"] == condition
            ]
            if len(candidates) != 1:
                raise ValueError(
                    f"{f['name']}: expected one linked {code} {required or 'measurement'} trace for {sid} / {condition}."
                )
            ref = candidates[0]
            stats = src.get("statistics", src.get("box_review"))[sid]
            if origin:
                # Repeating a drawing never certifies a different experiment.
                prior = origin["reviews"][f["recipe_origin"]["plot_id"], sid, condition]
                checked = (
                    prior.get("checked_hash") if all(prior[k] == stats[k] for k in stats) else None
                )
            else:
                checked = fingerprint(doc, ref, sid, condition)
            stats.update(review_with=ref, checked_hash=checked)


def matches(cols, i, record):
    m = record["mean"]
    sd = record["sd"]
    return (
        all(
            k in cols and isclose(cols[k]["values"][i], v, rel_tol=1e-9, abs_tol=1e-12)
            for k, v in (("y", m), ("y_low", m - sd), ("y_high", m + sd))
        )
        and cols["y"]["unit"] == record["unit"]
    )


def pending(doc):
    issues = []
    for f in doc["figures"]:
        for key, rule in f.get("composition", {}).get("dependencies", {}).items():
            if any(
                project.digest(f["datasets"][sid]["columns"]) != expected
                for sid, expected in rule["inputs"].items()
            ):
                issues.append(
                    dict(name=f["name"], plot_id=f["plot_id"], method=rule["method"], layer=key)
                )
        for src in f["sources"]:
            for category, r in src.get("statistics", src.get("box_review", {})).items():
                i = src["categories"].index(category)
                sid = src["category_ids"][category]
                try:
                    cols = f["datasets"][src["dataset_id"]]["columns"]
                    if "box_review" in src:
                        aligned = r["values"] == cols["y"]["values"]
                    else:
                        validate_statistics(r)
                        aligned = matches(cols, i, r)
                    link = src.get("link", {})
                    valid = (
                        sid == r["sample_id"]
                        and aligned
                        and (not link or link["condition"] == r["condition"])
                        and (
                            fingerprint(doc, r["review_with"], sid, r["condition"])
                            == r.get("checked_hash")
                            if "review_with" in r
                            else bool(link) and not link.get("review_panel")
                        )
                    )
                except ValueError:
                    valid = False
                if not valid:
                    issues.append(
                        dict(
                            plot_id=f["plot_id"],
                            name=f["name"],
                            category=category,
                            sample_id=sid,
                            condition=r["condition"],
                            review_with=r.get("review_with"),
                            table=src.get("link", {}).get("table"),
                            upstream=src.get("link", {}).get("review_panel"),
                        )
                    )
    return issues


def require_current(doc, figures):
    selected = {f["plot_id"] for f in figures}
    stale = [i for i in pending(doc) if i["plot_id"] in selected]
    if stale:
        error = ValueError("Review external statistics before exporting affected panels.")
        error.reason_code = "statistics_pending"
        error.issues = stale
        raise error


def attach(edit, request):
    doc = edit.doc
    touched = {}
    seen = set()
    for item in request["statistics"]:
        only_keys(
            item,
            {
                "plot_id",
                "sample_id",
                "condition",
                "review_with",
                "values",
                "mean",
                "sd",
                "unit",
            },
        )
        pid = item["plot_id"]
        f = project.select(doc, pid)
        src = f["sources"][0]
        sid = item["sample_id"]
        labels = [k for k, v in src.get("category_ids", {}).items() if v == sid]
        if len(labels) != 1 or (pid, sid) in seen or not item["condition"].strip():
            raise ValueError("Select a distinct bound bar sample with an explicit condition.")
        seen.add((pid, sid))
        category = labels[0]
        if "link" in src:
            raise ValueError("Refresh the linked statistics table with review=true.")
        validate_statistics(item)
        cols = f["datasets"][src["dataset_id"]]["columns"]
        if not matches(cols, src["categories"].index(category), item):
            raise ValueError(
                "External mean, sample SD, unit or plotted interval differs from the observations."
            )
        checked = fingerprint(doc, item["review_with"], sid, item["condition"])
        record = {k: v for k, v in item.items() if k != "plot_id"}
        record["checked_hash"] = checked
        stats = src.setdefault("statistics", {})
        if stats.get(category) != record:
            stats[category] = record
            touched[pid] = f
    if not touched:
        raise ValueError("Statistics already current.")
    for f in touched.values():
        edit.touch(f)
    return dict(plots=[token(f) for f in touched.values()], changes=request["statistics"])
