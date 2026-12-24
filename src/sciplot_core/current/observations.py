"""Pure comparisons shared by data binding, revision plans and handoff proofs."""

from sciplot_core.plot_grammar.views import sole_view
from itertools import zip_longest
from math import isclose, isfinite
from statistics import mean, stdev


def validate_statistics(item):
    values = item["values"]
    if (
        not isinstance(values, list)
        or len(values) < 2
        or not all(
            type(v) in (int, float) and isfinite(v) for v in [*values, item["mean"], item["sd"]]
        )
        or item["sd"] < 0
    ):
        raise ValueError("Supply numeric replicates, mean and nonnegative sample SD.")
    if not (
        isclose(mean(values), item["mean"], rel_tol=1e-9)
        and isclose(stdev(values), item["sd"], rel_tol=1e-9)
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
    for i, (a, b) in enumerate(zip_longest(left.get("values", []), right.get("values", [])), 1):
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
    return {k: {**c, "values": [c["values"][i] for i in indices]} for k, c in cols.items()}


def measured_sources(fig):
    """A fitted series is a model output, never another experimental replicate."""
    sources = [s for s in fig["sources"] if s.get("series_role") != "fit"]
    if not sources:
        raise ValueError("Supply measured inputs for a source data table.")
    return sources


def sample_fields(src):
    fields = {"Sample": src.get("sample_id", src["sample"])}
    for name in ("condition", "component"):
        value = src.get("link", {}).get(name)
        if value is not None and str(value).strip():
            fields[name.title()] = value
    return fields


def needs_series(sources):
    """Keep a series label only where the same specimen fields describe different curves."""
    labels = {}
    for src in sources:
        key = tuple(sample_fields(src).items())
        if labels.setdefault(key, src["sample"]) != src["sample"]:
            return True
    return False


def composite_rows(fig):
    """One measurement block per bound observation set, independent of display projections."""
    from sciplot_core.rendering_contract.quantities import normalize_label
    from .project import digest

    plan = fig["composition"]
    records = {}
    bindings = {}
    headers = []
    for source in measured_sources(fig):
        key = source["dataset_id"]
        if not plan.get("dependencies", {}).get(key, {}).get("observed", True):
            continue
        ds = fig["datasets"][key]
        path = source.get("relative_path", source["file"])
        # Dataset ids distinguish drawing layers, not experiments.
        ref = ds["provenance"]["sources"][0]
        # A scatter overlay can be a strict subset of a field, e.g. ABC over ABCZ.
        selection = ref["table_selection"]
        # A refresh may update only an overlay. The same observation can have
        # different file digests and column positions, but keeps its named axes.
        identity = (
            path,
            source.get("table_id"),
            digest(selection),
            source.get("sample_id"),
            tuple(
                (k, c["label"], c["unit"])
                for k in ("x", "y", "c")
                if (c := ds["columns"].get(k)) is not None
            ),
        )
        # Repeated headings within one table still identify distinct measurement columns.
        # Across revisions a column can move, so keep the ordinal among equal headings.
        positions = tuple(ref["column_indices"].get(k) for k in ("x", "y", "c"))
        peers = bindings.setdefault((identity, ref["sha256"]), {})
        identity = identity, peers.setdefault(positions, len(peers))
        cols = {
            k: ds["columns"][k]
            for k in ("x", "y", "c", "z", "y_low", "y_high", "upper", "group")
            if k in ds["columns"]
        }
        names = {k: normalize_label(c["label"], unit=c["unit"]) for k, c in cols.items()}
        if "waterfall" in plan:
            names["y"] = sole_view(fig["spec"])["axes"][1]["label"]
        names = {k: f"{k} · {v}" if v == "Sample" else v for k, v in names.items()}
        if len(set(names.values())) != len(names):
            raise ValueError("Use distinguishable measurement headings.")
        for name in names.values():
            if name not in headers:
                headers.append(name)
        channels = records.setdefault(identity, (source, {}))[1]
        for k, col in cols.items():
            values = col["values"]
            if channels.setdefault(names[k], values) != values:
                raise ValueError("Conflicting observations in a shared measurement column.")
    if not records:
        raise ValueError("Supply measured inputs for a source data table.")
    series = needs_series(src for src, _ in records.values())
    if series and "Series" in headers:
        raise ValueError("Use distinct headings for series labels and measured columns.")
    yield (["Sample", "Series"] if series else ["Sample"]) + headers
    for src, channels in records.values():
        keys = [src.get("sample_id", src["sample"])]
        if series:
            keys.append(src["sample"])
        for i in range(len(next(iter(channels.values())))):
            yield keys + [channels[n][i] if n in channels else None for n in headers]


def graph_rows(fig):
    """One row per observed input row. Zoom, reused layers and derived means add none."""
    from sciplot_core.plot_grammar.views import unique_bindings
    from .project import digest

    headers = [
        "Binding",
        "Sample",
        "Specimen",
        "Condition",
        "Component",
        "Quantity",
        "X unit",
        "X",
        "Y unit",
        "Y",
        "Lower",
        "Upper",
        "Z unit",
        "Z",
    ]
    extras = sorted(
        {
            k
            for ds in fig["datasets"].values()
            for k in ds["columns"]
            if k not in ("x", "y", "z", "y_low", "y_high")
        }
    )
    yield headers + extras
    seen = set()
    for _, src in unique_bindings(fig):
        if (
            "media" in src
            or "derived" in fig["bindings"][src["binding_id"].partition(":")[0]]["input"]
            or src.get("statistic_role") == "summary"
            or src.get("series_role") in ("fit", "baseline")
        ):
            continue
        key = src["binding_id"]
        ds = fig["datasets"][src["dataset_id"]]
        record = fig["statistics"].get(src.get("statistic_id"), {})
        columns = ds["columns"]
        ref = ds["provenance"]["sources"][0]
        origin = digest([ref["sha256"], ref["table_selection"]["sheet"], ref["column_indices"]])
        for index, row in enumerate(ref["rows"]):
            ident = (origin, row)
            if ident in seen:
                continue
            seen.add(ident)
            specimen = record["specimens"][index] if record else src.get("specimen_id")

            def value(role, cols=columns, i=index):
                return cols[role]["values"][i] if role in cols else None

            yield [
                key.split(":")[0],
                src.get("sample_id", src["sample"]),
                specimen,
                record.get("condition"),
                record.get("component"),
                src["y_quantity"],
                None if record else (columns["x"]["unit"] or None),
                None if record else value("x"),
                columns["y"]["unit"] or None,
                value("y"),
                value("y_low"),
                value("y_high"),
                columns.get("z", {}).get("unit") or None,
                value("z"),
                *(
                    src["dictionaries"][k][value(k)]
                    if k in src.get("dictionaries", {})
                    else value(k)
                    for k in extras
                ),
            ]
