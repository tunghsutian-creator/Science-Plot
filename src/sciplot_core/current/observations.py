"""Pure comparisons shared by data binding, revision plans and handoff proofs."""

from collections import defaultdict
from itertools import zip_longest
from math import isclose, isfinite
from statistics import mean, stdev

from sciplot_core.plot_grammar.views import sole_view
from sciplot_core.rendering_contract.quantities import catalog, normalize_label, unit_suffix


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
    sources = [s for s in fig["sources"] if s.get("series_role") not in ("fit", "baseline")]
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


def channels(data, src):
    """Return only populated measurement channels, in physical or declared source order."""
    if src.get("y_quantity") == "offset_heat_flow" and "raw_y" not in src:
        raise ValueError(
            "DSC display offsets cannot be exported as observations. Bind an unshifted Heat flow column with raw_y."
        )
    cols = data["columns"]
    positions = data.get("provenance", {}).get("sources", [{}])[0].get("column_indices", {})
    # Textual flow records keep their input order, including their measured weight.
    order = () if src.get("dictionaries") else ("x", "y", "c", "z", "y_low", "y_high")
    keys = sorted(cols, key=lambda k: (positions.get(k, float("inf")), k))
    result = {}
    for key in dict.fromkeys((*order, *keys)):
        if key not in cols or key in {
            "sample_id",
            "specimen_id",
            "binding_id",
            "sha256",
            "source_sha256",
            "source_row",
            "row_number",
        }:
            continue
        col = cols[key]
        values = src.get("raw_y", col["values"]) if key == "y" else col["values"]
        if not any(v is not None and v != "" for v in values):
            continue
        if key in src.get("dictionaries", {}):
            names = src["dictionaries"][key]
            values = [names[v] if v is not None else None for v in values]
        result[key] = dict(col, values=values)
    return result


def composite_records(fig):
    """One measurement block per bound observation set, independent of display projections."""
    from .project import digest

    plan = fig["composition"]
    records = {}
    bindings = {}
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
        cols = channels(ds, source)
        names = {k: normalize_label(c["label"], unit=c["unit"]) for k, c in cols.items()}
        if "waterfall" in plan:
            names["y"] = sole_view(fig["spec"])["axes"][1]["label"]
        names = {k: f"{k} · {v}" if v == "Sample" else v for k, v in names.items()}
        if len(set(names.values())) != len(names):
            raise ValueError("Use distinguishable measurement headings.")
        fields = records.setdefault(identity, (source, {}))[1]
        for k, col in cols.items():
            values = col["values"]
            if fields.setdefault(names[k], values) != values:
                raise ValueError("Conflicting observations in a shared measurement column.")
    if not records:
        raise ValueError("Supply measured inputs for a source data table.")
    return list(records.values())


def composite_rows(fig):
    """Long-form trace for internal audit and user-specified reference mappings."""
    records = composite_records(fig)
    headers = list(dict.fromkeys(k for _, channels in records for k in channels))
    series = needs_series(src for src, _ in records)
    if series and "Series" in headers:
        raise ValueError("Use distinct headings for series labels and measured columns.")
    yield (["Sample", "Series"] if series else ["Sample"]) + headers
    for src, channels in records:
        keys = [src.get("sample_id", src["sample"])]
        if series:
            keys.append(src["sample"])
        for i in range(len(next(iter(channels.values())))):
            yield keys + [channels[n][i] if n in channels else None for n in headers]


def is_observation(fig, src):
    if (
        "media" in src
        or src.get("statistic_role") == "summary"
        or src.get("series_role") in ("fit", "baseline")
    ):
        return False
    if "bindings" in fig:
        raw = fig["bindings"][src["binding_id"].partition(":")[0]]["input"]
        return "derived" not in raw and raw.get("space") != "layout"
    return True


def origin_key(src, ref):
    """Coincident values from two specimens must stay separate."""
    from .project import digest

    return digest(
        [
            src.get("relative_path", src["file"]),
            src.get("sample_id"),
            src.get("specimen_id"),
            ref["sha256"],
            ref["table_selection"]["sheet"],
            ref["column_indices"],
        ]
    )


def _name(fig, src, layer):
    sid = src.get("sample_id")
    profile = fig.get("sample_contract", {}).get(sid, {})
    label = (
        profile.get("legend_label")
        or layer.get("legend", {}).get("label")
        or layer.get("label")
        or src.get("sample")
        or sid
    )
    # A hidden input for derived geometry need not carry a sample at all.
    if not label or label == src.get("specimen_id") or (not sid and label == src.get("binding_id")):
        return sid or "Observations"
    return str(label)


def _group(label, record):
    for key in ("condition", "component"):
        detail = record.get(key)
        if detail is not None and (text := str(detail).strip()) and label != text:
            if label.endswith(f" ({text})"):
                continue
            for sep in (" · ", " ", " – "):
                if label.endswith(sep + text):
                    label = label.removesuffix(sep + text)
                    break
            text = record.get("condition_labels", {}).get(detail, text)
            label += f" ({text})"
    return label


def _headings(fig, view, layer, src, cols):
    labels = {k: normalize_label(c["label"], unit=c["unit"]) for k, c in cols.items()}
    coord = view.get("coordinate", {})
    if coord.get("kind") == "polar" and not cols["x"]["unit"]:
        labels["x"] += unit_suffix("°" if coord.get("unit", "deg") == "deg" else "rad")
    if not coord and not src.get("dictionaries"):
        for key, axis in zip(("x", "y"), view.get("axes", ()), strict=False):
            if key in cols and axis.get("label"):
                labels[key] = axis["label"]
    for scale in fig.get("spec", {}).get("scales", ()):
        if len(scale.get("quantity_members", ())) > 1 and scale["id"] == layer.get("y_scale"):
            labels["y"] = catalog()["axes"][src["y_quantity"]][0] + unit_suffix(scale["unit"])
    quantity = catalog()["axes"].get(src.get("y_quantity"))
    if (
        quantity
        and "y" in cols
        and not cols["y"]["unit"]
        and not quantity[1]
        and not view.get("axes")
    ):
        labels["y"] = quantity[0] + " (1)"
    if src.get("y_quantity") in ("heat_flow", "offset_heat_flow"):
        labels["y"] = "Heat flow" + unit_suffix(cols["y"]["unit"])
    for key, prefix in (("y_low", "Lower"), ("y_high", "Upper")):
        if key in labels:
            labels[key] = prefix + " · " + labels["y"]
    return labels


def fields_by_role(cols, labels, *, exclude=None):
    """Use the displayed headings, preserving coincident names on different axes."""
    fields = {}
    for key, col in cols.items():
        if key != exclude:
            title = labels[key]
            if title in fields:
                title = f"{title} ({key.upper()})"
            if title in fields:
                raise ValueError("Use distinguishable measurement headings.")
            fields[title] = col["values"]
    return fields


def _data(fig, view, layer, src, distributions):
    """Yield (kind, group, heading-to-values) without any projected mark coordinates."""
    cols = channels(fig["datasets"][src["dataset_id"]], src)
    if not cols:
        return
    link = src.get("link", {})
    label = _name(fig, src, layer)
    coord = view.get("coordinate", {})
    if coord.get("kind") == "radar":
        fields = {}
        for spoke, value in zip(cols["x"]["values"], cols["y"]["values"], strict=True):
            axis = coord["axes"][int(spoke) - 1]
            fields.setdefault(axis["name"] + unit_suffix(axis["unit"]), []).append(value)
        yield "series", label, fields
        return
    if "radar_values" in src:
        yield (
            "series",
            label,
            {
                a["name"] + unit_suffix(a["unit"]): [v]
                for a, v in zip(link["axes"], src["radar_values"], strict=True)
                if v is not None
            },
        )
        return
    labels = _headings(fig, view, layer, src, cols)
    if "row_samples" in link:
        names = view["axes"][1]["tick_labels"]
        for slot, name in enumerate(names, 1):
            row = grid_row(cols, slot)
            yield "series", _group(name, link), fields_by_role(row, labels, exclude="y")
        return
    if src.get("statistic_role") == "replicates":
        record = fig["statistics"][src["statistic_id"]]
        yield "group", _group(label, record), {labels["y"]: record["values"]}
        return
    if "categories" in src:
        cats = src["categories"]
        ticks = view["axes"][0]["tick_labels"]
        pos = defaultdict(list)
        for i, x in enumerate(cols["x"]["values"]):
            pos[int(x) - 1].append(i)
        responses = fields_by_role(cols, labels, exclude="x")
        for slot, indices in pos.items():
            cat = cats[0 if len(cats) == 1 else slot]
            name = ticks[slot] if not link else label
            name = _group(name, link)
            if rec := src.get("statistics", {}).get(cat):
                yield "group", name, {labels["y"]: rec["values"]}
            else:
                fields = {
                    title: [values[i] for i in indices] for title, values in responses.items()
                }
                yield "group" if len(fields) == 1 else "series", name, fields
        return
    name = label if layer else _group(label, link)
    if evidence := src.get("mean_evidence"):
        values = evidence["values"]
        yield (
            "series",
            name,
            {labels["x"]: [cols["x"]["values"][0]] * len(values), labels["y"]: values},
        )
        return
    if (
        "bindings" in fig
        and "x" in cols
        and (
            cols["x"]["label"].lower() in ("sample", "group", "category")
            or src["binding_id"] in distributions
        )
        and len(set(cols["x"]["values"])) == 1
        and set(cols) == {"x", "y"}
    ):
        yield "group", name, {labels["y"]: cols["y"]["values"]}
        return
    yield "series", name, fields_by_role(cols, labels)


def _combine(fig, parts):
    """Restore points split for display only when the source and specimen agree."""
    flagged = {"flagged", "masked"}
    groups = defaultdict(list)
    if any(src.get("series_role") in flagged for src, *_ in parts):
        for i, (src, kind, _, fields) in enumerate(parts):
            if kind != "series" or not src.get("sample_id"):
                continue
            ref = fig["datasets"][src["dataset_id"]]["provenance"]["sources"][0]
            groups[origin_key(src, ref), tuple(fields)].append((i, ref["rows"]))
    for group in groups.values():
        parents = [i for i, _ in group if parts[i][0].get("series_role") not in flagged]
        if len(group) == 1 or len(parents) != 1:
            continue
        src, kind, label, fields = parts[parents[0]]
        rows = {}
        for i, indices in group:
            for row, point in zip(indices, zip(*parts[i][3].values(), strict=True), strict=True):
                if rows.setdefault(row, point) != point:
                    raise ValueError("Inconsistent masked measurements.")
            parts[i] = None
        ordered = sorted(rows)
        columns = {k: [rows[n][j] for n in ordered] for j, k in enumerate(fields)}
        parts[group[0][0]] = (src, kind, label, columns)
    return [p[1:] for p in parts if p]


def _composite(fig):
    """Handle original box replicates and independent facets before visual projection."""
    plan = fig["composition"]
    view = fig["spec"]["views"][0]
    layers = {layer["dataset_id"]: layer for layer in view["layers"] if layer["role"] != "guide"}
    records = composite_records(fig)
    stack = plan.get("stack", {})
    for facet in stack.get("facets", [{}]):
        items = []
        for src, channels in records:
            fields = channels
            if facet and src["binding_id"] not in facet["layers"]:
                continue
            key = src["dataset_id"]
            layer = layers[key]
            name = _name(fig, src, layer)
            cols = fig["datasets"][key]["columns"]
            if any(m["type"] == "boxplot" for m in layer["marks"]):
                slots = defaultdict(list)
                for position, y in zip(cols["x"]["values"], cols["y"]["values"], strict=True):
                    slots[int(position) - 1].append(y)
                for pos, values in slots.items():
                    tick = view["axes"][0]["tick_labels"][pos]
                    items.append(("group", tick, {view["axes"][1]["label"]: values}))
                continue
            if plan.get("coordinate") == "polar" and not cols["x"]["unit"]:
                x = next(iter(fields))
                symbol = "°" if plan["polar"].get("unit", "deg") == "deg" else "rad"
                fields = {k + unit_suffix(symbol) if k == x else k: v for k, v in fields.items()}
            if facet:
                axis = 1 if stack["share"] == "x" else 0
                titles = list(fields)
                titles[axis] = facet["label"]
                if len(set(titles)) == len(titles):
                    fields = dict(zip(titles, fields.values(), strict=True))
            items.append(("series", name, fields))
        if items:
            yield facet, items


def _fitted_peaks(fig):
    """Recognize untagged DSC components only if they reconstruct the declared model."""
    if fig.get("rule_id") != "dsc_curve":
        return set()
    sources = fig["sources"]

    def keys(role):
        return [s["dataset_id"] for s in sources if s.get("series_role") == role]

    fit, baseline = keys("fit"), keys("baseline")
    peaks = [
        s["dataset_id"]
        for s in sources
        if str(s.get("link", {}).get("condition") or "").casefold().endswith(" peak")
    ]
    if (
        len(fit) != 1
        or len(baseline) != 1
        or not peaks
        or not any(s.get("link", {}).get("condition") == "Measured" for s in sources)
        or len({s.get("sample_id") for s in sources}) != 1
    ):
        return set()
    model, *parts = [fig["datasets"][k]["columns"] for k in [*fit, *baseline, *peaks]]
    if any(part["x"]["values"] != model["x"]["values"] for part in parts):
        return set()
    vectors = [part["y"]["values"] for part in [model, *parts]]
    if all(
        isclose(total, sum(terms), abs_tol=1e-10) for total, *terms in zip(*vectors, strict=True)
    ):
        return set(peaks)
    return set()


def views(fig):
    """Yield independent views of original observations, before any display projection."""
    seen = set()
    if "composition" in fig:
        yield from _composite(fig)
        return
    sources = fig["sources"]
    graph = "bindings" in fig
    fitted = _fitted_peaks(fig)
    distributions = {
        key
        for binding in fig.get("bindings", {}).values()
        if (d := binding["input"].get("derived"))
        and d.get("method", "").casefold() in ("kde", "quantiles", "violin")
        for key in d["inputs"]
    }
    by_id = {s["dataset_id"]: s for s in sources}
    for view in fig.get("spec", {}).get("views", [{}]):
        if view.get("zoom_of"):
            continue
        parts = []
        layers = {
            layer["dataset_id"]: layer
            for layer in view.get("layers", [])
            if layer.get("role") != "guide" and "dataset_id" in layer
        }
        pairs = (
            ((by_id[k], layer) for k, layer in layers.items())
            if layers
            else ((s, {}) for s in sources if not graph)
        )
        for src, layer in pairs:
            if src["dataset_id"] in fitted or not is_observation(fig, src):
                continue
            if graph:
                ref = fig["datasets"][src["dataset_id"]]["provenance"]["sources"][0]
                identity = (origin_key(src, ref), tuple(ref["rows"]))
                if identity in seen:
                    continue
                seen.add(identity)
            for kind, label, fields in _data(fig, view, layer, src, distributions):
                parts.append((src, kind, label, fields))
        if parts:
            yield view, _combine(fig, parts)


def graph_rows(fig):
    """The public projection, shared with ordinary curves and manuscript export."""
    from .public_data import sheet

    yield from sheet(fig).rows()


def trace_graph_rows(fig):
    """One row per observed input row. Zoom, reused layers and derived means add none."""
    from sciplot_core.plot_grammar.views import unique_bindings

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
        if not is_observation(fig, src):
            continue
        key = src["binding_id"]
        ds = fig["datasets"][src["dataset_id"]]
        record = fig["statistics"].get(src.get("statistic_id"), {})
        columns = ds["columns"]
        ref = ds["provenance"]["sources"][0]
        origin = origin_key(src, ref)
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
