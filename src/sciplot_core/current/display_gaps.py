"""Temporary XY channels for display only. The signed observations remain immutable."""

from sciplot_core.rendering_contract.registry import ink
from copy import deepcopy
import re

from sciplot_core.plot_grammar.house import series_layers
from sciplot_core.rendering_contract import contract_value
from .tables import index_for


_QUALITY = {"quality_flag", "quality flag"}
_STATUS = _QUALITY | {"status", "status code", "instrument status", "状态", "状态码"}
_GOOD = {"", "0", "0.0", "ok", "normal", "good", "valid", "pass", "stable", "正常", "有效"}
_CONTROLS = {"trustrain", "dy_auto", "ar+"}
_WARNING = re.compile(
    r"\b(?:wma|warning|warn|bad|invalid|fault|error|unstable|overload(?:ed)?|over[- ]?range|"
    r"clip(?:ped|ping)?|saturat(?:ed|ion)|fail(?:ed)?)\b|超限|超量程|失稳|剪裁|削波|警告|异常|故障",
    re.I,
)


def classify(code, policy):
    """Unfamiliar instrument modes are evidence, not automatically measurement failures."""
    value = code.strip().casefold()
    if value in _GOOD:
        return "normal"
    if not policy:
        return "warning"  # Frozen projects used every non-normal code as a flag.
    parts = set(re.split(r"[\s,;|/、，；]+", value.replace("™", "").replace("®", "")))
    if parts <= _CONTROLS | _GOOD:
        return "control"
    if policy == "quality" or _WARNING.search(value):
        return "warning"
    return "unclassified"


def diagnostics(table, rows):
    for i, h in enumerate(table.headers):
        if h.casefold() not in _STATUS:
            continue
        status = quality(table, {}, rows, index=i)
        groups = {"control": {}, "unclassified": {}, "warning": {}}
        warnings = []
        for n, code in zip(rows, status["values"], strict=True):
            kind = classify(code, status["policy"])
            if kind == "warning":
                warnings.append(n + 1)
            if kind in groups and len(groups[kind]) < 6:
                groups[kind][code] = None
        yield dict(
            column=i,
            header=h,
            controls=list(groups["control"]),
            warning_codes=list(groups["warning"]),
            warning_count=len(warnings),
            warning_rows=warnings[:5],
            unclassified=list(groups["unclassified"]),
        )


def has_status(table):
    return any(h.casefold() in _STATUS for h in table.headers)


def preserve_status(old, new):
    previous = old.get("quality_flag")
    if previous and previous["header"] != new.get("quality_flag", {}).get("header"):
        raise ValueError(f"Preserve the measured status column {previous['header']!r}.")


def check_display(layer, source):
    if "warning_display" not in layer:
        return
    if (
        layer["warning_display"] not in ("continuous", "isolated")
        or "quality_flag" not in source
        or not {m["type"] for m in layer["marks"]} <= {"line", "point"}
    ):
        from .contracts import invalid_field

        raise invalid_field(
            "warning_display",
            "Use warning_display continuous or isolated on an XY trace with Status or quality_flag.",
            layer["warning_display"],
            ["continuous", "isolated"],
        )


def quality(table, opts, rows, *, index=None, policy=None):
    headers = table.headers
    if index is None:
        if "quality_flag" in opts:
            index = index_for(headers, opts["quality_flag"])
        else:
            matches = [i for i, h in enumerate(headers) if h.casefold() in _STATUS]
            if not matches:
                return None
            if len(matches) > 1:
                from .contracts import invalid_field

                candidates = {str(i): headers[i] for i in matches}
                raise invalid_field(
                    "quality_flag",
                    f"Several status columns match {candidates}. Select one with quality_flag.",
                    candidates,
                    matches,
                    code="ambiguous_status",
                )
            index = matches[0]
    values = [
        str(table.rows[i][index]).strip() if table.rows[i][index] is not None else "" for i in rows
    ]
    if policy is None:
        policy = (
            "quality"
            if headers[index].casefold() in _QUALITY or "quality_flag" in opts
            else "instrument"
        )
    return dict(header=headers[index], column=index, values=values, policy=policy)


def flagged(source):
    status = source.get("quality_flag", {})
    return {
        i
        for i, code in enumerate(status.get("values", ()))
        if classify(code, status.get("policy")) == "warning"
    }


def invalid_rows(cols, axes):
    return {i for d in axes for i, v in enumerate(cols[d]["values"]) if v is not None and v <= 0}


def masked(col, exclude):
    return dict(col, values=[None if i in exclude else v for i, v in enumerate(col["values"])])


def positive(cols, axes):
    invalid = invalid_rows(cols, axes)
    if not invalid:
        return cols
    if not any(
        i not in invalid and x is not None and y is not None
        for i, (x, y) in enumerate(zip(cols["x"]["values"], cols["y"]["values"], strict=True))
    ):
        raise ValueError("No positive pairs on the requested log axes. Show the signed range.")
    return {k: masked(col, invalid) for k, col in cols.items()}


def _segments(fig, spec, data):
    logs = {s["id"] for s in spec["scales"] if s["transform"] == "log"}
    if not logs and not any("quality_flag" in src for src in fig["sources"]):
        return
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    for i, view in enumerate(spec["views"]):
        for j, (slot, layer) in enumerate(series_layers(view["layers"])):
            key = layer["dataset_id"]
            if key not in sources or not layer.get("visible", True) or layer["role"] == "guide":
                continue
            src = sources[key]
            axes = {layer["mappings"][d] for d in "xy" if layer[d + "_scale"] in logs}
            invalid = invalid_rows(data[key]["columns"], axes)
            flags = flagged(src) - invalid
            if not invalid and not flags:
                continue
            if not any(m["type"] in ("line", "point") for m in layer["marks"]):
                continue
            yield i, j, slot, invalid, flags


def _weak_marks(styles, status, flags, display):
    """Use exactly the same mark choices for painting and caption evidence."""
    if display:
        return False, False, display == "isolated"
    dense = (
        bool(status.get("policy"))
        and len(flags) > 5
        and any(all(i + k in flags for k in range(1, 6)) for i in flags)
    )
    dashed = "line" in styles and any(k + 1 in flags for k in flags)
    hollow = (
        not dense
        or "point" in styles
        or any(k - 1 not in flags and k + 1 not in flags for k in flags)
    )
    return dense, dashed, hollow


def receipt(figures):
    result, notes = {}, {}
    for fig in figures:
        codes = set()
        marks = set()
        continuous = set()
        for i, j, _, bad, flags in _segments(fig, fig["spec"], fig["datasets"]):
            view = fig["spec"]["views"][i]
            layer = view["layers"][j]
            rows = fig["datasets"][layer["dataset_id"]]["provenance"]["sources"][0]["rows"]
            info = dict(view=view["id"], layer=layer["id"])
            display = layer.get("warning_display")
            if display:
                info["warning_display"] = display
            for field, indices in (("nonpositive", bad), ("flagged", flags)):
                if indices:
                    info[field + "_count"] = len(indices)
                    info[field + "_rows"] = [rows[n] + 1 for n in sorted(indices)[:5]]
            result.setdefault(fig["name"], []).append(info)
            if flags:
                status = next(
                    s["quality_flag"]
                    for s in fig["sources"]
                    if s["dataset_id"] == layer["dataset_id"]
                )
                _, dashed, hollow = _weak_marks(
                    {m["type"] for m in layer["marks"]}, status, flags, display
                )
                if display == "continuous":
                    continuous.add(layer["label"])
                if hollow:
                    marks.add("hollow markers")
                if dashed:
                    marks.add("faint dashed segments")
                for code in {status["values"][n] for n in flags}:
                    # Preserve the source column, but don't call an adjacent control mode a warning.
                    codes.update(
                        token.strip()
                        for token in re.split(r"[,;|/、，；]+", code)
                        if classify(token, status.get("policy")) == "warning"
                    )
        if codes:
            key = " and ".join(sorted(marks, reverse=True)).capitalize()
            prefix = f"{key} indicate flagged" if key else "Flagged"
            message = f"{prefix} instrument status ({', '.join(sorted(codes))})."
            if continuous:
                message += (
                    f" Flagged readings stay on the main trace for {', '.join(sorted(continuous))}."
                )
            notes[fig["name"]] = dict(codes=sorted(codes), message=message)
    return {
        **({"display_gaps": result} if result else {}),
        **({"quality_notes": notes} if notes else {}),
    }


def quality_note(fig):
    if any("quality_flag" in src for src in fig["sources"]):
        return receipt([fig]).get("quality_notes", {}).get(fig["name"])


def _islands(layer, data, slot, view, add):
    """Draw singleton runs without adding markers to the continuous parts of a line."""
    if not any(m["type"] == "line" for m in layer["marks"]):
        return
    mapping = layer["mappings"]
    columns = data[layer["dataset_id"]]["columns"]
    x = columns[mapping["x"]]["values"]
    y = columns[mapping["y"]]["values"]
    runs = columns[mapping["group_id"]]["values"] if "group_id" in mapping else [0] * len(x)
    visible = [
        g if a is not None and b is not None else None for a, b, g in zip(x, y, runs, strict=True)
    ]
    isolated = {
        i
        for i, g in enumerate(visible)
        if g is not None
        and (not i or visible[i - 1] != g)
        and (i + 1 == len(visible) or visible[i + 1] != g)
    }
    if not isolated:
        return
    marks = layer["marks"]
    only_points = len(isolated) == sum(g is not None for g in visible)
    if only_points:
        layer["marks"] = [m for m in marks if m["type"] != "line"]
    if any(m["type"] == "point" for m in marks):
        return
    line = next(m for m in marks if m["type"] == "line")
    color = line["style"].get("line_color", layer["style"].get("line", {}).get("line_color"))
    style = {"marker_color": color} if color else {}
    point = dict(id=line["id"] + ":isolated", type="point", style=style)
    if only_points:
        layer["marks"].append(point)
        return
    extra = dict(
        layer,
        id=f"aux:{layer['id']}:isolated",
        role="guide",
        palette_slot=slot,
        legend=dict(visible=False, label=""),
        marks=[point],
        mappings={},
    )
    for d in "xy":
        col = columns[mapping[d]]
        values = [v if i in isolated else None for i, v in enumerate(col["values"])]
        add(
            extra,
            d,
            f"isolated_{len(data[layer['dataset_id']]['columns'])}_{d}",
            dict(col, values=values),
        )
    view["layers"].append(extra)


def project(fig, spec, data):
    changes = list(_segments(fig, spec, data))
    if not changes:
        return spec, data
    spec, data = deepcopy(spec), dict(data)

    def add(layer, k, name, column):
        key = layer["dataset_id"]
        ds = data[key]
        data[key] = dict(ds, columns={**ds["columns"], name: column})
        layer["mappings"][k] = name

    for i, j, slot, invalid, warnings in changes:
        view = spec["views"][i]
        layer = view["layers"][j]
        display = layer.get("warning_display")
        # Only the drawing mask changes. Log exclusions still split the trace.
        flags = set() if display == "continuous" else warnings
        if not flags and not invalid:
            continue
        columns = data[layer["dataset_id"]]["columns"]
        original = dict(layer["mappings"])
        n = len(columns[original["x"]]["values"])

        def select(target, excluded, suffix, i=i, j=j, columns=columns, original=original):
            for k, col in original.items():
                add(target, k, f"display_{i}_{j}_{suffix}_{k}", masked(columns[col], excluded))

        styles = {m["type"]: m["style"] for m in layer["marks"]}
        if len(invalid | flags) < n:
            select(layer, invalid | flags, "steady")
            _islands(layer, data, slot, view, add)
        if not flags:
            continue
        if len(invalid | flags) == n:
            weak = layer
        else:
            weak = dict(
                layer,
                id="aux:" + layer["id"] + ":flagged",
                role="guide",
                palette_slot=slot,
                legend=dict(visible=False, label=""),
                mappings={},
            )
            view["layers"].append(weak)
        select(weak, set(range(n)) - flags, "flagged")
        status = next(
            s["quality_flag"] for s in fig["sources"] if s["dataset_id"] == layer["dataset_id"]
        )
        if not status.get("policy"):
            styles = {m["type"]: m["style"] for m in layer["marks"]}
        dense, dashed, hollow = _weak_marks(styles, status, flags, display)
        line = styles.get("line", {})
        point = styles.get("point", {})
        color = line.get("line_color", point.get("marker_color"))
        stroke = ink(spec["rendering_contract"], "guide.line_width_pt", 0.5)
        diameter = contract_value("marker.diameter_pt", spec["rendering_contract"])
        weak["marks"] = []
        if dashed:
            weak["marks"].append(
                dict(
                    id=weak["id"] + ":line",
                    type="line",
                    style=dict(line, line_style="dashed", line_width_pt=stroke, line_opacity=0.45),
                )
            )
        if not hollow:
            continue  # A continuous weak line already represents every observation.
        automatic = (
            view.get("curve_policy") == "v3"
            and display != "isolated"
            and status.get("policy")
            and point.get("marker_density") == "physical"
        )
        style = dict(
            point,
            marker_line_width_pt=stroke,
            marker_size_pt=(diameter - stroke) / 2,
            marker_opacity=0.45,
            marker_fill_color="#FFFFFF",
            marker_density="physical" if dense or automatic else "manual",
            marker_thin_factor=1,
        )
        if color:
            style["marker_color"] = color
        marker = dict(id=weak["id"] + ":point", type="point", style=style)
        if status.get("policy"):
            marker["min_separation_diameters"] = 1.5
        if dense:
            marker["sparse"] = True
        weak["marks"].append(marker)
    return spec, data


def restore(view, original):
    """Only the saved column identities, never display-only columns, enter the project."""
    if not any(
        str(layer["mappings"].get("x", "")).startswith("display_") for layer in view["layers"]
    ):
        return
    raw = {layer["id"]: layer for v in original["views"] for layer in v["layers"]}
    for layer in view["layers"]:
        if layer["id"] in raw:
            for key in ("mappings", "marks"):
                layer[key] = raw[layer["id"]][key]
