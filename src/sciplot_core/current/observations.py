"""Pure comparisons shared by data binding, revision plans and handoff proofs."""

from collections import defaultdict
from itertools import zip_longest
from math import isclose, isfinite, sqrt
from statistics import mean, quantiles, stdev

from sciplot_core.rendering_contract.quantities import catalog, normalize_label, unit_suffix


def moments(values):
    sd = stdev(values)
    return dict(mean=mean(values), sd=sd, sem=sd / sqrt(len(values)))


def box_method(definition):
    if definition == "minmax":
        return "linear quartiles, min–max whiskers"
    if definition == "iqr":
        return "linear quartiles, 1.5 IQR whiskers"
    raise ValueError("Choose whisker_definition iqr or minmax.")


def box_summary(values, center, definition="iqr"):
    """Linear interpolation at (n - 1) p. Never extend a whisker through the box."""
    q1, median, q3 = quantiles(values, n=4, method="inclusive")
    reach = 1.5 * (q3 - q1)
    if definition not in ("iqr", "minmax"):
        raise ValueError("Choose whisker_definition iqr or minmax.")
    return dict(
        mean=center,
        whisker_low=min(values)
        if definition == "minmax"
        else min(q1, min(x for x in values if x >= q1 - reach)),
        q1=q1,
        median=median,
        q3=q3,
        whisker_high=max(values)
        if definition == "minmax"
        else max(q3, max(x for x in values if x <= q3 + reach)),
    )


def matches(value, expected):
    # The same tolerance must apply when a source changes its physical unit.
    return isclose(value, expected, rel_tol=1e-6)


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
    if not all(matches(item[k], v) for k, v in moments(values).items() if k in ("mean", "sd")):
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
    sources = [
        s
        for s in fig["sources"]
        if s.get("series_role")
        not in ("fit", "fit_component", "baseline", "reference", "literature")
    ]
    if not sources:
        raise ValueError("Supply measured inputs for a source data table.")
    return sources


def sample_fields(src):
    fields = {"Sample": src.get("sample_id", src["sample"])}
    for name in ("condition", "component"):
        value = src.get("link", src).get(name)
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
    order = (
        ()
        if "matrix_plot" in src
        or (src.get("dictionaries") and "z" not in cols)
        or cols.keys() & {"theta_high", "sector_width"}
        else ("x", "y", "c", "z", "y_low", "y_high")
    )
    if "x_low" in cols:
        order = ("x", "x_low", "x_high", "x_err", "y", "y_low", "y_high", "y_err")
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


def is_observation(fig, src):
    if (
        "media" in src
        or src.get("statistic_role") in ("summary", "x_summary", "y_summary")
        or src.get("series_role") in ("fit", "fit_component", "baseline", "reference", "literature")
    ):
        return False
    if "bindings" in fig:
        from .view_graph import binding_key

        raw = fig["bindings"][binding_key(src["binding_id"])]["input"]
        return "derived" not in raw and raw.get("space") != "layout"
    return True


def origin_key(src, ref):
    """Coincident values from two specimens must stay separate."""
    from .project import digest

    return digest(
        [
            src.get("relative_path", src.get("source_group", src["file"])),
            src.get("sample_id"),
            src.get("specimen_id"),
            src.get("condition"),
            ref["sha256"],
            ref["table_selection"]["sheet"],
            ref["column_indices"],
        ]
    )


def _name(fig, src, layer):
    sid = src.get("sample_id")
    profile = fig.get("sample_contract", {}).get(sid, {})
    # One material can have several explicitly named measurements, for example
    # temperatures. The paper-level color identity is not a series identifier.
    if (
        "condition" in src
        and not src.keys() & {"categories", "statistic_id"}
        and layer.get("label")
    ):
        return layer["label"]
    if sid and not ({"specimen_id", "statistic_id", "link"} & src.keys()):
        from sciplot_core.rendering_contract.registry import unified

        if (
            unified(fig["spec"].get("rendering_contract"))
            and layer.get("label")
            and sum(s.get("sample_id") == sid for s in fig["sources"]) > 1
        ):
            return layer["label"]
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
    if (
        not coord
        and "z" not in cols
        and (not src.get("dictionaries") or view.get("orientation") == "vertical")
    ):
        for key, axis in zip(("x", "y"), view.get("axes", ()), strict=False):
            if (
                key in cols
                and axis.get("visible", True)
                and axis.get("label_visible", True)
                and axis.get("label")
            ):
                labels[layer["mappings"][key] if view.get("orientation") == "vertical" else key] = (
                    axis["label"]
                )
    for scale in fig.get("spec", {}).get("scales", ()):
        if len(scale.get("quantity_members", ())) > 1 and scale["id"] == layer.get(
            "x_scale" if view.get("orientation") == "vertical" else "y_scale"
        ):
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
    if "x_low" in cols:
        for d in "xy":
            title = labels[d]
            if d + "_low" not in cols:
                continue
            prefix = d.upper()
            defn = src.get(d + "_error_definition")
            labels[d] = (
                f"{prefix} {'Mean' if defn in ('SD', 'SEM', 'min_max') else 'Center'} · {title}"
            )
            for suffix in ("low", "high", "err"):
                key = d + "_" + suffix
                if key in labels:
                    label = (
                        (defn if defn in ("SD", "SEM") else "Half-width")
                        if suffix == "err"
                        else suffix.title()
                    )
                    labels[key] = f"{prefix} {label} · {title}"
        return labels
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
    if "facet_strip" in view and "factors" in src:
        length = len(cols["x"]["values"])
        fields = {k: [value] * length for k, value in src["factors"].items()}
        fields.update({col["label"]: col["values"] for col in cols.values()})
        yield "series", label, fields
        return
    if "record_plot" in view:
        yield "series", label, {c["label"]: c["values"] for c in cols.values()}
        return
    if "matrix_plot" in view:
        from .matrix_plot import fields as matrix_fields

        yield "series", label, matrix_fields(cols, src)
        return
    if "pathway" in view:
        fields = {cols["x"]["label"]: src["categories"]}
        if "state_kind" in cols:
            col = cols["state_kind"]
            fields[col["label"]] = ["ts" if k else "state" for k in col["values"]]
        fields[cols["y"]["label"]] = cols["y"]["values"]
        yield "series", src["pathway"], fields
        return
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
    if "color_value" in layer:
        labels["parameter"] = view["continuous"]["title"]
        cols["parameter"] = dict(values=[layer["color_value"]] * len(cols["x"]["values"]))
    if view.get("orientation") == "horizontal_bars":
        labels["y"] = view["axes"][0]["label"]
    if view.get("orientation") == "vertical":
        cols = {"y": cols["y"], "x": cols["x"], **cols}
    if (
        "categories" not in src
        and "statistic_id" not in src
        and any(m["type"] == "boxplot" for m in layer.get("marks", []))
    ):
        positions = defaultdict(list)
        for slot, y in zip(cols["x"]["values"], cols["y"]["values"], strict=True):
            positions[int(slot) - 1].append(y)
        for i, values in positions.items():
            yield "group", view["axes"][0]["tick_labels"][i], {labels["y"]: values}
        return
    if "row_samples" in link:
        names = view["axes"][1]["tick_labels"]
        for slot, name in enumerate(names, 1):
            row = grid_row(cols, slot)
            yield "series", _group(name, link), fields_by_role(row, labels, exclude="y")
        return
    if src.get("statistic_role") == "replicates":
        record = fig["statistics"][src["statistic_id"]]
        if "condition_name" in layer:
            label = (
                fig.get("sample_contract", {})
                .get(src["sample_id"], {})
                .get("legend_label", src["sample_id"])
            )
        if "computed" in record:
            key = "Observation number" if "observation_ids" in record else "Specimen ID"
            yield (
                "series",
                _group(label, record),
                {key: record["specimens"], labels["y"]: record["values"]},
            )
        else:
            yield "group", _group(label, record), {labels["y"]: record["values"]}
        return
    if "categories" in src:
        cats = src["categories"]
        ticks = view["axes"][int(view.get("orientation") == "horizontal_bars")]["tick_labels"]
        pos = defaultdict(list)
        for i, x in enumerate(cols["x"]["values"]):
            pos[int(x) - 1].append(i)
        responses = fields_by_role(cols, labels, exclude="x")
        from .samples import ordered_sample

        if ordered_sample(src):
            stages = [cats[int(x) - 1] for x in cols["x"]["values"]]
            yield "series", label, {cols["x"]["label"]: stages, **responses}
            return
        for slot, indices in pos.items():
            cat = cats[0 if len(cats) == 1 else slot]
            name = ticks[slot] if not link else label
            name = _group(name, link or src)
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
    fields = fields_by_role(cols, labels)
    status = src.get("quality_flag", {})
    if status.get("policy") and any(status["values"]):
        header = status["header"]
        if header in fields:
            header += " (instrument status)"
        fields[header] = [v or None for v in status["values"]]
    yield "series", name, fields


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


def covered_observations(fig, ids):
    """A richer overlay can supply the same observation with its intervals or scalar."""
    if not fig.get("bindings"):
        return set()
    by_id = {s["dataset_id"]: s for s in fig["sources"]}
    keys = [key for key in ids if is_observation(fig, by_id[key])]
    covered = set()
    for key in keys:
        data = fig["datasets"][key]
        ref = data["provenance"]["sources"][0]
        for other in keys:
            richer = fig["datasets"][other]
            if not data["columns"].keys() < richer["columns"].keys():
                continue
            base = richer["provenance"]["sources"][0]
            if (
                all(
                    by_id[other].get(k) == by_id[key].get(k)
                    for k in (
                        "sample_id",
                        "specimen_id",
                        "condition",
                        "relative_path",
                        "source_group",
                        "file",
                        "raw_y",
                        "dictionaries",
                    )
                )
                and ref["rows"] == base["rows"]
                and ref["table_selection"]["sheet"] == base["table_selection"]["sheet"]
                and all(c == richer["columns"][k] for k, c in data["columns"].items())
                and (
                    ref["sha256"] != base["sha256"]
                    or ref["column_indices"].items() <= base["column_indices"].items()
                )
            ):
                covered.add(key)
                break
    return covered


def views(fig):
    """Yield independent views of original observations, before any display projection."""
    seen = set()
    sources = fig["sources"]
    graph = bool(fig.get("bindings"))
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
        covered = covered_observations(fig, layers)
        for src, layer in pairs:
            surface = view.get("coordinate", {}).get("surface_binding") == src["dataset_id"]
            if src["dataset_id"] in covered or (
                not surface
                and not view.keys() & {"matrix_plot", "record_plot"}
                and not is_observation(fig, src)
            ):
                continue
            if graph:
                ref = fig["datasets"][src["dataset_id"]]["provenance"]["sources"][0]
                identity = (origin_key(src, ref), tuple(ref["rows"]))
                if identity in seen:
                    continue
                seen.add(identity)
            for kind, label, fields in _data(fig, view, layer, src, distributions):
                parts.append((src, "grid" if surface else kind, label, fields))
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
    # A linked radar binds one wide source row. The plotted x/y vertices
    # have neither the original units nor a one-to-one source row mapping.
    axes = next((s["link"]["axes"] for s in fig["sources"] if "radar_values" in s), ())
    yield headers + extras + [a["name"] + unit_suffix(a["unit"]) for a in axes]
    seen = set()
    covered = covered_observations(fig, fig["datasets"])
    for src in fig["sources"]:
        if src.get("statistic_role") not in ("x_replicates", "y_replicates"):
            continue
        dim = src["statistic_role"][0]
        r = fig["statistics"][src["statistic_id"]]["dimensions"][dim]
        for specimen, value in zip(r["specimens"], r["values"], strict=True):
            xy = [r["unit"], value, None, None] if dim == "x" else [None, None, r["unit"], value]
            yield [
                src["binding_id"].split(":")[0],
                r["sample_id"],
                specimen,
                r.get("condition"),
                r.get("component"),
                r["quantity"],
                *xy,
                *[None] * (4 + len(extras)),
            ]
    for _, src in unique_bindings(fig):
        if src["dataset_id"] in covered or not is_observation(fig, src):
            continue
        key = src["binding_id"]
        ds = fig["datasets"][src["dataset_id"]]
        record = fig["statistics"].get(src.get("statistic_id"), {})
        context = record or src.get("link", src)
        columns = (
            channels(ds, src)
            if src["y_quantity"] == "offset_heat_flow"
            or (src.get("dictionaries") and "z" in ds["columns"])
            else ds["columns"]
        )
        ref = ds["provenance"]["sources"][0]
        origin = origin_key(src, ref)
        cells = ref["rows"]
        if cols := src.get("matrix_columns"):
            cells = [(r, c) for r in cells for c in cols]
        for index, row in enumerate(cells):
            ident = (origin, row)
            if ident in seen:
                continue
            seen.add(ident)
            specimen = record["specimens"][index] if record else src.get("specimen_id")

            def value(role, cols=columns, i=index):
                return cols[role]["values"][i] if role in cols else None

            binding = key if key.startswith("source:") else key.split(":")[0]
            sample = src.get("sample_id", src["sample"])
            if "radar_values" in src:
                yield [
                    binding,
                    sample,
                    specimen,
                    context.get("condition"),
                    None,
                    "Radar",
                    *[None] * (8 + len(extras)),
                    *src["radar_values"],
                ]
                continue
            profiles = context.get("row_samples")
            if profiles:
                sample = profiles[int(value("y")) - 1]
            yield [
                binding,
                sample,
                specimen,
                context.get("condition"),
                context.get("component"),
                context["z"] if profiles else src["y_quantity"],
                None if record else (columns["x"]["unit"] or None),
                None if record else value("x"),
                None if profiles else columns["y"]["unit"] or None,
                None if profiles else value("y"),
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
