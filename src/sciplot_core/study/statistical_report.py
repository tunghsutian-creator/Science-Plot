"""Compile the accepted manuscript's reporting evidence without inferring tests or sample sizes."""

from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from html import escape
import json
import re

from sciplot_core import __version__
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.rendering_contract.quantities import quantity_title
from . import derivation, manuscript_ledger, source_data

NAME = "Statistical_Reporting_Summary.md"
DEFINITIONS = {
    "SD": ("Mean ± SD (ddof=1)", "mean ± s.d.", "均值 ± 样本标准差"),
    "SEM": ("Mean ± SEM", "mean ± s.e.m.", "均值 ± 均值标准误"),
    "min_max": ("Mean, min–max", "the mean and range", "均值和极差范围"),
    "IQR": ("Median, IQR (Q1–Q3)", "the median and interquartile range", "中位数和四分位距"),
    "explicit_bounds": ("Explicit interval", "explicit intervals", "外部指定区间"),
}


def clean(value):
    """Keep labels, methods and exclusion reasons inside one Markdown cell."""
    text = escape(" ".join(str(value).split()), quote=False)
    return re.sub(r"([\\|*\[\]\x60])", r"\\\1", text)


def method_text(title, params):
    def value(v):
        return clean(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, sort_keys=True))

    details = ", ".join(f"{clean(k)}={value(v)}" for k, v in sorted(params.items()))
    return clean(title) + (f" ({details})" if details else "")


def number(title):
    match = re.fullmatch(r"Fig (S?)(\d+)([a-z]*)", title)
    if not match:
        raise ValueError("Invalid source data panel number.")
    return match[1], int(match[2]), len(match[3]), match[3]


@dataclass
class Audit:
    title: str
    units: list = field(default_factory=list)
    counts: list = field(default_factory=list)
    centers: list = field(default_factory=list)
    methods: list = field(default_factory=list)
    tests: list = field(default_factory=list)
    comparisons: list = field(default_factory=list)
    excluded: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    sizes: list = field(default_factory=list)
    definitions: list = field(default_factory=list)
    whiskers: list = field(default_factory=list)
    clauses: list = field(default_factory=list)

    def cells(self):
        excluded = f"{len(self.excluded)} ({', '.join(self.excluded)})" if self.excluded else "None"
        return [
            self.title,
            unique(self.units),
            unique(self.counts, "Not registered"),
            unique(self.centers),
            unique(self.tests, "Not registered"),
            excluded,
            unique(self.notes),
        ]


def unique(items, fallback="N/A"):
    return " · ".join(dict.fromkeys(items)) or fallback


def evidence(fig, audit):
    """Keep external calculation methods separate from inferential test declarations."""
    derivation.validate(fig)
    excluded = {}
    for item in fig.get("derivations", {}).values():
        data = decode_json(item["text"])
        method = data["method"]
        parameters = method.get("parameters", {})
        audit.methods.append(method_text(method["title"], parameters))
        test = method.get("test", parameters.get("test"))
        if isinstance(test, str) and test.strip():
            description = method_text(test, {k: v for k, v in parameters.items() if k != "test"})
            audit.tests.append(description)
            audit.comparisons.append(description)
        bound = {b["sample_id"] for b in item["bindings"]}
        for row in [
            *data.get("excluded", []),
            *[s for s in data["specimens"] if not s["included"]],
        ]:
            key = row["sample_id"], row["specimen_id"]
            if key[0] in bound and row.get("reason"):
                excluded.setdefault(key, []).append(clean(row["reason"]))
    for (sid, specimen), reasons in excluded.items():
        audit.excluded.append(f"{clean(sid)}/{clean(specimen)} — {unique(reasons)}")
    if audit.methods:
        audit.notes.append("Derivation — " + unique(audit.methods))
    for view in fig["declaration"]["views"]:
        for d in view["decorations"]:
            if d["type"] != "bracket":
                continue
            evidence = d.get("derived", {})
            title = evidence.get("method", "").strip()
            label = clean(d["text"])
            if not title or title.casefold() in {"bracket", "significance", "unknown", "n/a"}:
                audit.pending.append(
                    f"Supply the statistical test and parameters for bracket {label}."
                )
                continue
            params = evidence.get("params", {})
            description = method_text(title, params)
            audit.tests.append(f"{description} [{label}]")
            audit.comparisons.append(description)
            if not any(
                k in params
                for k in ("sidedness", "tails", "alternative", "tail", "sides", "two_sided")
            ) and not re.search(r"(one|two)[ -](sided|tailed)", title, re.I):
                audit.pending.append(f"Confirm parameters and sidedness for {clean(title)}.")


def references(fig, audit):
    literature = 0
    roles = []
    for s in fig["sources"]:
        role = s.get("series_role")
        if s.get("link", {}).get("role") == "reference" and "radar_values" in s:
            literature += sum(v is not None for v in s["radar_values"])
        elif role == "reference":
            raw = fig.get("bindings", {}).get(s["binding_id"], {}).get("input", {})
            audit.notes.append("Reference — " + clean(raw.get("label") or s["sample"]))
        elif role == "literature":
            literature += len(fig["datasets"][s["dataset_id"]]["columns"]["x"]["values"])
        elif role in {"fit", "fit_component", "baseline"}:
            roles.append(role)
    if literature:
        audit.notes.append(
            f"{literature} literature point{'s' if literature != 1 else ''} excluded from n"
        )
    if roles:
        audit.notes.append("Excluded from n — " + unique(roles))


def linked_summaries(figures, mapping):
    links = defaultdict(list)
    for name in mapping:
        fig = figures[name]
        ids = set()
        for s in fig["sources"]:
            for record in s.get("statistics", s.get("box_review", {})).values():
                if "review_with" in record:
                    ids.add(record["review_with"]["plot_id"])
        for item in fig.get("derivations", {}).values():
            ids.update(item["traces"].values())
        for key in ids:
            links[key].append(mapping[name].replace("Fig ", "Fig. "))
    return links


def sizes(group):
    values = list(group.values())
    if len(set(values)) == 1:
        n = f"n = {values[0]}"
        if len(group) > 1:
            n += f" per group ({len(group)} groups)"
        return n
    return ", ".join(f"{label}: n = {n}" for label, n in group.items())


def reporting_marks(fig):
    """Include measured inputs to displayed derivations, even when raw dots are hidden."""
    layers = [layer for view in fig["spec"]["views"] for layer in view["layers"]]
    dependencies = {
        key: binding.get("input", {}).get("derived", {}).get("inputs", [])
        for key, binding in fig["bindings"].items()
    }
    needed = set()
    queue = [layer.get("binding_id") for layer in layers if layer.get("visible", True)]
    while queue:
        for source in dependencies.get(queue.pop(), []):
            if source not in needed:
                needed.add(source)
                queue.append(source)
    return {
        layer["id"]: {m["type"] for m in layer["marks"]}
        for layer in layers
        if layer.get("visible", True) or layer.get("binding_id") in needed
    }


def audit_panel(fig, title, links):
    audit = Audit(title.replace("Fig ", "Fig. "))
    references(fig, audit)
    evidence(fig, audit)
    marks = reporting_marks(fig)
    displayed = {
        layer["id"]: layer.get("dataset_id")
        for view in fig["spec"]["views"]
        for layer in view["layers"]
    }
    if any("row_samples" in src.get("link", {}) for src in fig["sources"]):
        audit.notes.append("Profile positions do not establish independent specimen counts.")
    groups = defaultdict(dict)
    shared = {}
    traces = defaultdict(set)
    trace_units = []
    sample_units = []
    unknown = set()
    single_values = 0
    samples = defaultdict(set)
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    for fact in manuscript_ledger.panel_facts(fig):
        if fact["target"] not in marks:
            continue
        src = sources[fact["dataset_id"]]
        if "radar_values" in src and src["link"]["role"] == "reference":
            continue
        label = " / ".join(
            clean(fact[k]) for k in ("sample_id", "condition", "component") if fact[k] is not None
        )
        quantity = clean(quantity_title(fact["quantity"], fact["unit"]))
        if fact["unit"]:
            quantity += f" ({clean(fact['unit'])})"
        audit.units.append(quantity)
        definition = fact["error_definition"]
        center, phrase, _ = DEFINITIONS.get(definition, ("N/A", "", ""))
        if definition:
            audit.definitions.append(definition)
        record = fig.get("statistics", {}).get(src.get("statistic_id"), {})
        if record.get("summary_only"):
            audit.notes.append("External summary. Individual measurements unavailable.")
        if definition == "IQR" and fact["box"]:
            from sciplot_core.current import observations, view_graph

            binding = (
                fig["bindings"].get(view_graph.binding_key(src["binding_id"]), {}).get("input", {})
            )
            if record.get("values") and "boxes" not in binding and "external_box" not in record:
                method = binding.get("whisker_definition", "iqr")
                whiskers = observations.box_method(method).replace(", ", " and ")
            else:
                method = "external"
                whiskers = "external whiskers (method unverified)"
                audit.pending.append("Confirm the external quartile and whisker definitions.")
            audit.whiskers.append(method)
            center += ", " + whiskers
            phrase += " with " + whiskers
        if definition == "explicit_bounds":
            audit.pending.append(
                "Confirm interval definition and supply replicate or derivation evidence."
            )
        if fact["n"] is not None:
            if src.get("statistic_role") == "x_summary":
                from sciplot_core.current.bivariate import paired

                if paired(fig, src["statistic_id"]):
                    shared.setdefault(fact["dataset_id"], {})[fact["channel"]] = (
                        quantity,
                        center,
                        phrase,
                        label,
                        fact["n"],
                    )
                    continue
                quantity = fact["channel"].upper() + " · " + quantity
            if (
                not definition
                and displayed[fact["target"]] == fact["dataset_id"]
                and (
                    src.get("statistic_role") == "summary"
                    or src.get("statistics")
                    or src.get("mean_evidence")
                )
            ):
                center, phrase = "Mean", "the mean"
            group = groups[quantity, center, phrase]
            if label in group and group[label] != fact["n"]:
                label += " / " + clean(fact["view_id"])
            group[label] = fact["n"]
            continue
        if definition:
            if "x_low" in fig["datasets"][fact["dataset_id"]]["columns"]:
                center = quantity + " — " + center
            audit.centers.append(center)
        kinds = marks[fact["target"]]
        if (
            "bar" in kinds
            or fact["bounds"]
            or "z" in fig["datasets"][fact["dataset_id"]]["columns"]
        ):
            unknown.add(quantity)
        elif "line" in kinds:
            trace_units.append(quantity)
            # A reaction pathway contributes a fact per state, but one trace per series.
            if "state_kind" in fig["datasets"][fact["dataset_id"]]["columns"]:
                label = ""
            traces[label].add(fact["dataset_id"])
        elif fact["specimen_id"]:
            sample_units.append(quantity)
            samples[label].add(fact["specimen_id"])
        else:
            if fact["point_count"] == 1 and "point" in kinds:
                single_values += 1
            unknown.add(quantity)
    for pair in shared.values():
        (qx, cx, px, label, n), (qy, cy, py, _, _) = pair.values()
        quantity = qx + " and " + qy + " (same specimens)"
        center = cx if cx == cy else f"{qx} — {cx} · {qy} — {cy}"
        phrase = px if px == py else f"{px} for {qx} and {py} for {qy}"
        groups[quantity, center, phrase][label] = n
    mixed = len(groups) + bool(traces) + bool(samples) + bool(unknown) > 1
    for (quantity, center, phrase), group in groups.items():
        count = sizes(group)
        prefix = quantity + " — " if mixed or shared else ""
        audit.counts.append(prefix + count)
        audit.sizes.extend(group.values())
        audit.centers.append(prefix + center)
        statement = (
            "values are shown as " + phrase if phrase else "individual measurements are shown"
        )
        if mixed:
            statement = f"for {quantity}, {statement}"
        legend_n = re.sub(r" per group \((\d+) groups\)$", r" in each of \1 groups", count)
        audit.clauses.append(statement + f" ({legend_n})")
    if traces:
        total = sum(map(len, traces.values()))
        text = (
            "Representative trace (n = 1 shown)"
            if total == 1
            else f"{total} traces shown (one per group)"
            if all(len(g) == 1 for g in traces.values())
            else f"{total} traces shown"
        )
        prefix = unique(trace_units) + " — " if mixed else ""
        audit.counts.append(prefix + text)
        clause = (
            "one representative trace is shown"
            if total == 1
            else text.replace("traces shown", "traces are shown")
        )
        audit.clauses.append(clause)
        if links:
            audit.notes.append("Related statistics — " + unique(links))
            audit.clauses.append("related statistics are given in " + unique(links))
    if samples:
        count = sizes({label: len(ids) for label, ids in samples.items()})
        prefix = unique(sample_units) + " — " if mixed else ""
        audit.counts.append(prefix + count + " shown")
        audit.clauses.append(f"individual observations are shown ({count} shown)")
    if single_values:
        audit.notes.append(
            f"{single_values} single value{'s' if single_values != 1 else ''} shown without specimen IDs. "
            f"Display only (n = {single_values} shown), independent n unknown."
        )
        audit.clauses.append(f"individual observations are shown (n = {single_values} shown)")
    if unknown:
        audit.counts.append("Not registered — " + unique(sorted(unknown)))
        audit.pending.append("Confirm independent n for " + unique(sorted(unknown)) + ".")
    if audit.tests:
        audit.clauses.append("comparisons used " + ", ".join(dict.fromkeys(audit.comparisons)))
    return audit


def methods(rows):
    en, zh = [], []
    definitions = list(dict.fromkeys(d for a in rows for d in a.definitions))
    if definitions:
        en.append(
            "As indicated in the figure legends, data are presented as "
            + " or ".join(DEFINITIONS[d][1] for d in definitions).rstrip(".")
            + "."
        )
        zh.append("各图按图注采用" + "、".join(DEFINITIONS[d][2] for d in definitions) + "。")
    for a in rows:
        for method in dict.fromkeys(a.whiskers):
            if method == "external":
                en.append(
                    f"{a.title} uses external boxes with unverified quartile and whisker methods."
                )
                zh.append(f"{a.title} 箱线由外部提供，四分位和须定义未核。")
            else:
                from sciplot_core.current.observations import box_method

                en.append(f"{a.title} uses {box_method(method).replace(', ', ' and ')}.")
                ends = "实测极值" if method == "minmax" else "1.5 IQR 范围内最远观测"
                zh.append(f"{a.title} 用线性插值计算四分位，须端取{ends}。")
    counts = [n for a in rows for n in a.sizes]
    if counts:
        span = str(min(counts)) if min(counts) == max(counts) else f"{min(counts)}–{max(counts)}"
        en.append(
            f"For measurements with replicate data, sample sizes were {span} specimens per group."
        )
        zh.append(f"有复测记录的组每组纳入 {span} 个试样。")
    tests = list(dict.fromkeys(t for a in rows for t in a.comparisons))
    if tests:
        en.append("Registered comparisons used " + ", ".join(tests) + ".")
        zh.append("已登记的组间比较采用" + "、".join(tests) + "。")
    if any(a.excluded for a in rows):
        en.append(
            "Excluded specimens and the reasons for exclusion are listed by panel in the statistical reporting summary."
        )
        zh.append("剔除试样及其原因按分图列于统计与复现声明中。")
    en.append(
        f"Figures were prepared with SciPlot {__version__}. The measurements are available in the accompanying source data."
    )
    zh.append(f"使用 SciPlot {__version__} 制图，绘图测量值见 Source Data.xlsx。")
    return [" ".join(en), "".join(zh)]


CHECKLIST = [
    "Verify the number of independent units in every group and condition against Section 1.",
    "Distinguish independent specimens from repeated measurements on each specimen.",
    "Check each test, its sidedness and the methods for any nonstandard analyses.",
    "List the covariates examined.",
    "Describe assumptions, diagnostic checks and adjustments for multiple comparisons.",
    "Check central estimates and definitions of variability or uncertainty against the legend.",
    "Where relevant, report test statistics, degrees of freedom, confidence intervals and exact P values.",
    "For Bayesian analyses, document priors and sampling settings.",
    "For nested designs, report the analysis level and outcomes at each relevant level.",
    "Describe effect size estimates and how they were obtained.",
    "Confirm exclusions, software versions, replication, randomization and blinding where applicable.",
]


def compile_summary(figures, mapping):
    ordered = sorted(mapping, key=lambda name: number(mapping[name]))
    links = linked_summaries(figures, mapping)
    rows = [
        audit_panel(figures[name], mapping[name], links[figures[name]["plot_id"]])
        for name in ordered
    ]
    lines = [
        "# Statistical Reporting Summary · 统计与复现声明",
        "",
        "## 1. Per-Panel Statistical Audit Table · 逐分图统计口径",
        "",
        "| Figure / Panel | Measurement & Unit | Exact Sample Size (n) | Center & Error Bar Definition | Statistical Test & Parameters | Excluded Specimens | Notes |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        *["| " + " | ".join(a.cells()) + " |" for a in rows],
        "",
        "Counts marked ‘shown’ describe the display only. None means no exclusion was recorded. "
        "标注 shown 的数量仅指图中展示数，None 表示未登记剔除记录。检验仅转述冻结记录，未经重新计算。",
        "",
        "## 2. Methods — Statistical Analysis · 统计方法",
        "",
        "\n\n".join(methods(rows)),
        "",
        "## 3. Figure Legend Statistical Clauses · 整图图注",
        "",
    ]
    figures_text = defaultdict(list)
    for a in rows:
        code = re.fullmatch(r"Fig\. (S?\d+)([a-z]*)", a.title)
        lead = f"In {code[2]}, " if code[2] else ""
        clauses = a.clauses or ["the source data are supplied separately"]
        figures_text[code[1]].append(
            lead
            + ". ".join(
                c if i == 0 and lead else c[:1].upper() + c[1:] for i, c in enumerate(clauses)
            )
            + "."
        )
    for key, clauses in figures_text.items():
        lines.extend([f"**Figure {key}.** " + " ".join(clauses), ""])
    lines.extend(
        [
            "## 4. Nature Portfolio Reporting Summary Checklist & Action Items · 作者核查",
            "",
            "Confirm applicable items in the manuscript before submission. [Reporting form](https://www.nature.com/documents/nr-reporting-summary.pdf)",
            "",
            *["- [ ] " + s for s in CHECKLIST],
            "",
            "### Pending Author Confirmation · 待作者确认",
            "",
        ]
    )
    from sciplot_core.current.unit_review import pending as unit_issues

    pending = [f"- {a.title} — {msg}" for a in rows for msg in dict.fromkeys(a.pending)]
    for issue in unit_issues(figures[n] for n in ordered):
        panels = ", ".join(mapping[n] for n in issue["panels"])
        matched = " " + clean(issue["matched_unit"]) if "matched_unit" in issue else ""
        pending.append(
            f"- {panels} — Confirm unit{matched} for {clean(issue['header'])} ({clean(issue['table'])}, column {issue['column'] + 1}) before submission."
        )
    lines.extend(
        pending or ["No additional panel-specific flags. Author review is still required."]
    )
    return ("\n".join(lines) + "\n").encode()


def summary(study, expected=None, grid_hash=None):
    from sciplot_core.current.unit_review import receipt

    def build(figures, mapping):
        return compile_summary(figures, mapping), receipt(figures[n] for n in mapping)

    gen, (raw, units) = source_data.read_publication(study, expected, grid_hash, build)
    return dict(
        generation=gen,
        filename=NAME,
        sha256=sha256(raw).hexdigest(),
        markdown=raw.decode(),
        **units,
    )
