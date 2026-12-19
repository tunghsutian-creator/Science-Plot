"""Pure comparisons shared by data binding, revision plans and handoff proofs."""

from itertools import zip_longest
from math import isclose, isfinite
from statistics import mean, stdev


def validate_statistics(item):
    values = item["values"]
    if (
        not isinstance(values, list)
        or len(values) < 2
        or not all(
            type(v) in (int, float) and isfinite(v)
            for v in [*values, item["mean"], item["sd"]]
        )
        or item["sd"] < 0
    ):
        raise ValueError("Supply numeric replicates, mean and nonnegative sample SD.")
    if not (
        isclose(mean(values), item["mean"], rel_tol=1e-9, abs_tol=1e-12)
        and isclose(stdev(values), item["sd"], rel_tol=1e-9, abs_tol=1e-12)
    ):
        raise ValueError("External mean or sample SD differs from the observations.")


def _matching_rows(old, new):
    """Align insertions/deletions only for an exact, order-preserving X subset."""
    a, b = old["x"]["values"], new["x"]["values"]
    if len(a) != len(b) and old["x"]["unit"] == new["x"]["unit"]:
        short, long = (a, b) if len(a) < len(b) else (b, a)
        index = {x: i for i, x in enumerate(short)}
        if (
            len(index) == len(short)
            and len(set(long)) == len(long)
            and [x for x in long if x in index] == short
        ):
            for i, x in enumerate(long):
                yield (index.get(x), i) if short is a else (i, index.get(x))
            return
    yield from zip_longest(range(len(a)), range(len(b)))


def changed_cells(old, new):
    for i, j in _matching_rows(old, new):
        for key, col in old.items():
            a = None if i is None else col["values"][i]
            b = None if j is None else new[key]["values"][j]
            if a != b:
                yield key, (i if j is None else j) + 1, a, b, col["unit"]


def statistic_changes(old, new, category, unit):
    def evidence(src):
        return src.get("statistics", {}).get(category, src.get("mean_evidence", {}))

    left, right = evidence(old), evidence(new)
    for i, (a, b) in enumerate(
        zip_longest(left.get("values", []), right.get("values", [])), 1
    ):
        if a != b:
            yield "replicates", i, a, b, unit
    for field in ("mean", "sd"):
        if left.get(field) != right.get(field):
            yield field, 1, left.get(field), right.get(field), unit
    for field, a in old.get("boxes", {}).get(category, {}).items():
        b = new["boxes"][category][field]
        if a != b:
            yield field, 1, a, b, unit


def summarize(cells):
    changes = {}
    for key, index, a, b, unit in cells:
        delta = changes.setdefault(key, {"unit": unit, "count": 0, "examples": []})
        delta["count"] += 1
        if len(delta["examples"]) < 20:
            delta["examples"].append([index, a, b])
    return changes


def differences(old, new):
    return summarize(changed_cells(old, new))


def grid_row(cols, slot):
    indices = sorted(
        (i for i, y in enumerate(cols["y"]["values"]) if y == slot),
        key=cols["x"]["values"].__getitem__,
    )
    return {
        k: {**c, "values": [c["values"][i] for i in indices]} for k, c in cols.items()
    }
