"""Panel provenance from explicit tags and pinned evidence. Never infer by filename."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from sciplot_core.rendering_contract.registry import writer_binding

from . import (
    appearance,
    canvas,
    curve,
    curvecsv,
    inventory,
    paper,
    redraw,
    sheettrace,
    tablepeek,
)

FIELDS = {"number", "panel", "values", "sources", "styles", "limit", "offset"}
_ENGINE = {".sciplot", ".vsz", ".ai"}
_DATA = inventory.DATA_CATEGORIES
_IDENTITIES = ("sample", "experiment", "condition", "specimen")


def _tags(config):
    tagged = defaultdict(list)
    for key, link in config["links"].items():
        if link.get("figure"):
            tagged[link["figure"].casefold()].append(key)
    return tagged


def stale_links(config, files, tagged, number, label):
    """Only the direct panel and whole-figure data sources can veto this panel."""
    bad = []
    for key in tagged[(number + label).casefold()]:
        bad.extend(inventory.stale(config["links"][key]["pins"], files))
    if label:
        for key in tagged[number.casefold()]:
            link = config["links"][key]
            if link.get("category", files.get(key, {}).get("category")) in _DATA:
                bad.extend(inventory.stale(link["pins"], files))
    return bad


def handoff_topics(config, files, topics, tables):
    """Mask stale summaries on read without changing receipts or blocking repairs."""
    if not tables:
        return topics
    tagged = _tags(config)
    panels = {
        (fig["number"] + p["label"]).casefold(): (fig, p["label"])
        for fig in config.get("paper", [])
        if fig["kind"] == "figure"
        for p in fig["panels"] or [{"label": ""}]
    }
    issues = defaultdict(list)
    outdated = defaultdict(list)
    source_issues = set()
    for row in tables:
        topic = row["topic"]
        if not row["current"] or topic not in topics or topics[topic]["stale"]:
            continue
        if row["outdated"]:
            issues[topic].append(row["path"])
            outdated[topic].append(row)
        target = panels.get(row["figure"].casefold())
        if target:
            figure, label = target
            bad = inventory.stale(figure["pins"], files)
            bad.extend(stale_links(config, files, tagged, figure["number"], label))
            if bad:
                source_issues.add(topic)
                issues[topic].extend(bad)
    masked = dict(topics)
    for key, keys in issues.items():
        masked[key] = dict(topics[key], stale=list(dict.fromkeys(keys)))
        if key not in source_issues:
            # Only for the resume reader. Never write these rows into the index.
            masked[key]["_table_review"] = outdated[key]
    return masked


def _evidence(key, config, files, pins=None):
    link = config["links"].get(key, {})
    meta = files.get(key, {})
    stale = key not in files or bool(inventory.stale(link.get("pins", {}), files))
    if pins and key in pins and pins[key] != meta.get("sha256"):
        stale = True
    return dict(
        key=key,
        category=link.get("category", meta.get("category", "资料")),
        stale=stale,
        **{k: link[k] for k in (*_IDENTITIES, "related", "note") if k in link},
    )


@dataclass(frozen=True)
class _Query:
    folder: Path
    config: dict
    files: dict
    rows: list
    tagged: dict
    detail: bool = False
    values: bool = False
    full: bool = False
    styles: bool = False


@dataclass(frozen=True)
class _Resolution:
    """Raw evidence is local to the resolver, never part of a trace response."""

    direct: list
    inputs: list
    status: str
    warning: str
    stale: bool
    separate_versions: bool
    source: str
    data: dict | None


def _resolve(query, figure, layout, part, sheet, sheet_issue):
    folder, config, files = query.folder, query.config, query.files
    tagged, rows = query.tagged, query.rows
    number, label = figure["number"], part["label"]
    target = number + label
    tile = next(t for t in layout["tiles"] if t["label"] == label)
    asset = tile["asset"]
    direct = [
        _evidence(k, config, files, figure["pins"]) for k in tagged[target.casefold()]
    ]
    inputs = [r for r in rows if r["figure"].casefold() == target.casefold()]
    linked = any(r["category"] in _DATA for r in direct)
    source = warning = ""
    dataset = None
    separate_versions = False
    status = (
        "有绘图表"
        if sheet or linked or inputs
        else "有记录"
        if any(r["category"] != "导出图" for r in direct)
        else "仅参考图"
        if direct or asset or layout["reference"]
        else "待关联"
    )
    stale = (
        layout["outdated"]
        or bool(stale_links(config, files, tagged, number, label))
        or any(t["outdated"] for t in inputs)
    )
    pending = "待核" in part["text"] or any("待核" in r.get("note", "") for r in direct)
    if pending:
        warning = "分图或来源标注为待核，请先确认版本和样品身份。"
        status = "待复核"
    elif stale or sheet_issue:
        warning = sheet_issue or "来源或画布已变化，请先核对版本。"
        status = "待复核"
    else:
        header = (sheet or {}).get("preview") or [[]]
        # A long-form worksheet section is not necessarily a replicate table.
        grouped = header[0][:3] in (
            ["Condition", "Statistic", "Sample"],
            ["relative change", "Statistic", "Sample"],
        )
        # A curve must never be interpreted as repeated samples or vice versa.
        plotting_csv = any(r["category"] == "绘图数据" for r in direct)
        if not grouped and (sheet or plotting_csv):
            try:
                resolved = curve.read(folder, config, files, number, label, inputs)
            except curvecsv.DuplicateSeries:
                status = "待复核"
                separate_versions = True
                warning = "同名曲线有多个版本。请分别核对来源，暂不合并。"
            except (OSError, ValueError):
                status = "待复核"
                warning = "请核对曲线的版本、分组、坐标和单位。"
            else:
                if resolved:
                    dataset, source = resolved
                    complete = dataset.get("complete", True)
        if (inputs or grouped) and dataset is None and not warning:
            try:
                dataset, official, _, complete = redraw.resolve_data(
                    folder, config, files, number, label, tile, inputs
                )
            except (ValueError, OSError) as exc:
                reason = str(exc)
                if not inputs and reason == "统计量重复或含无法识别的统计类型":
                    warning = "该区段含其他统计类型，暂不支持实测点重绘。"
                else:
                    status = "待复核"
                    warning = "分组、数值或单位尚未通过核对，请查看来源。"
            else:
                source = "ExamplePlots表" if official else "登记绘图表"
        if dataset and dataset["groups"]:
            aspect = layout["aspect"] * tile["w"] / tile["h"]
            if not 0.65 <= aspect <= 2.4:
                warning = "请先调整分图宽高比再重绘。"
            elif not complete:
                status = "仅预览"
                warning = "分组覆盖范围尚未核实，仅供预览。"
            else:
                status = "可重绘"
    if label in layout.get("reviewPanels", []):
        warning = warning or "已保存的重绘图使用了旧数据，请复核后重绘。"
        status = "待复核"
    return _Resolution(
        direct, inputs, status, warning, stale, separate_versions, source, dataset
    )


def _sections(folder, config, files, number):
    try:
        return sheettrace.inspect(folder, config, files, number), ""
    except (ValueError, OSError):
        return {}, "ExamplePlots源表版本或区段不明确，请先复核。"


def automatic(folder, config, files, catalog, number, label, layout):
    """Resolve a verified recipe using the inspector's rules without a second read."""
    figure = canvas._figure(config, number)
    part = next((p for p in figure["panels"] if p["label"] == label), None)
    if not part:
        if label or figure["panels"]:
            raise ValueError("分图不在当前提纲中")
        part = dict(label="", text=figure["title"])
    query = _Query(
        folder,
        config,
        files,
        [r for r in catalog if r["current"]],
        _tags(config),
    )
    sections, issue = _sections(folder, config, files, number)
    result = _resolve(query, figure, layout, part, sections.get(label), issue)
    if result.status != "可重绘" or not result.data:
        raise ValueError(result.warning or "此分图暂无可核验的绘图表，请查看分图数据。")
    return result.data, result.source, result.inputs


def _target(query, figure, layout, part, sheet, sheet_issue):
    result = _resolve(query, figure, layout, part, sheet, sheet_issue)
    folder, config, files = query.folder, query.config, query.files
    tagged, values = query.tagged, query.values
    number, label = figure["number"], part["label"]
    target = number + label
    asset = next(t["asset"] for t in layout["tiles"] if t["label"] == label)
    direct, inputs = result.direct, result.inputs
    status, warning, stale = result.status, result.warning, result.stale
    separate_versions = result.separate_versions
    dataset, source = result.data, result.source
    heading, groups, axes = "", [], {}
    if dataset:
        if "kind" in dataset:
            axes = curve.describe(dataset, values=values and query.detail)
            groups = axes.pop("groups")
            heading = axes.pop("heading")
        else:
            heading = dataset["heading"]
            for g in dataset["groups"]:
                group = dict(name=g["name"], n=len(g["values"]))
                if values:
                    group.update(values=g["values"], specimens=g["specimens"])
                groups.append(group)
    direct.sort(key=lambda x: (x["category"] not in _DATA, x["key"]))
    keys = {r["key"] for r in direct}
    shared = dict.fromkeys([*figure["pins"], *tagged[number.casefold()]])
    shared = [
        _evidence(k, config, files, figure["pins"]) for k in shared if k not in keys
    ]
    charts = [
        r
        for r in direct
        if r["category"] == "绘图工程" and Path(r["key"]).suffix.lower() in _ENGINE
    ]
    editable = any(not r["stale"] for r in charts)
    base = dict(target=target, status=status, editable=editable)
    if query.styles and status == "可重绘" and dataset:
        base["_slots"] = appearance.indices(dataset, config, files)
    if not query.detail:
        return dict(
            **base,
            **({"kind": axes["kind"]} if axes else {}),
            files=len(direct),
            sheet=bool(sheet),
            tables=len(inputs),
            samples=sum(bool(r.get("specimen")) for r in direct),
            groups=len(groups),
            n=sum(g["n"] for g in groups),
        )
    if sheet and (not values or stale or status == "待复核"):
        sheet = {k: v for k, v in sheet.items() if k != "preview"}
    tables = [
        {
            k: t[k]
            for k in ("path", "series", "topic", "included", "excluded", "outdated")
            if k in t
        }
        for t in inputs[:16]
    ]
    result = dict(
        **base,
        **axes,
        number=number,
        panel=label,
        title=part["text"],
        asset=asset,
        source=source,
        heading=heading,
        warning=warning,
        groups=groups,
        sheet=sheet,
        tables=tables,
        moreTables=max(0, len(inputs) - len(tables)),
    )
    if query.full:
        shown = direct[:32]
        if values and not stale and (separate_versions or status != "待复核"):
            for r in shown[:8]:
                if r["category"] == "绘图数据":
                    section = tablepeek.preview(folder, config, files, r["key"], target)
                    if section:
                        r["preview"] = section
        return dict(
            **result,
            files=shown,
            more=len(direct) - len(shown),
            shared=shared[:32],
            moreShared=max(0, len(shared) - 32),
        )
    # Default AI reply groups repeated identity fields, never sample values or raw paths.
    identities = defaultdict(list)
    for r in direct:
        if r.get("specimen") and not r["stale"]:
            identities[tuple(r.get(k, "") for k in _IDENTITIES[:3])].append(
                r["specimen"]
            )
    samples = [
        dict(zip(_IDENTITIES[:3], tag, strict=True), specimens=ids[:32], count=len(ids))
        for tag, ids in list(identities.items())[:8]
    ]
    return dict(
        **result,
        files=len(direct),
        shared=len(shared),
        identities=samples,
        **(
            {"scope": "identities 只表示已登记，纳入与排除按各表核对"}
            if samples
            else {}
        ),
        statistics="成对坐标，点数不代表独立试样数"
        if axes
        else "可据图表实测点复算均值和样本标准差"
        if groups
        else "未验证复算",
    )


def read(folder, config, files, catalog, req, page, *, browser=False):
    for k in ("values", "sources", "styles"):
        if type(req.get(k, False)) is not bool:
            raise ValueError(f"{k} 须为布尔值")
    number = paper._number(req["number"]) if "number" in req else None
    detail = "panel" in req
    if detail and not number or not detail and ("values" in req or "sources" in req):
        raise ValueError("请先指定图号和分图，整图单块的 panel 用空串")
    if number and ("offset" in req or "limit" in req):
        raise ValueError("仅全篇列表支持分页")
    label = paper._label(req["panel"]) if detail and req["panel"] != "" else ""
    tagged = _tags(config)
    rows = [r for r in catalog if r["current"]]
    values = browser or req.get("values", False)
    query = _Query(
        folder,
        config,
        files,
        rows,
        tagged,
        detail,
        values,
        values or req.get("sources", False),
        req.get("styles", False),
    )
    figures = [f for f in config.get("paper", []) if f["kind"] == "figure"]
    if number:
        figure = canvas._figure(config, number)
        if detail and label not in canvas._labels(figure):
            raise ValueError("分图不在当前提纲中")
        figures = [figure]
    else:
        batch = page({"limit": 25, **req}, figures)
        figures = batch.pop("items")
    items = []
    counts = Counter()
    indices = {}
    by_sample = defaultdict(list)
    local = []

    def report():
        if not query.styles:
            return {}
        return dict(
            styles=dict(
                rendering_contract=writer_binding(),
                samples=appearance.profiles(indices),
                targets=dict(by_sample),
                local=local,
            )
        )

    for fig in figures:
        n = fig["number"]
        layout = canvas.state(config, n, files)
        sections, issue = _sections(folder, config, files, n)
        panels = []
        for part in fig["panels"] or [dict(label="", text=fig["title"])]:
            if detail and part["label"] != label:
                continue
            result = _target(
                query, fig, layout, part, sections.get(part["label"]), issue
            )
            if "_slots" in result:
                slots = result.pop("_slots")
                if not slots:
                    local.append(result["target"])
                for name, idx in slots.items():
                    indices[name] = idx
                    by_sample[name].append(result["target"])
            if detail:
                return dict(**result, **report())
            panels.append(result)
            counts[result["status"]] += 1
        if number:
            return dict(number=n, title=fig["title"], panels=panels, **report())
        items.append(dict(number=n, panels={p["target"]: p["status"] for p in panels}))
    targets = set()
    for fig in config.get("paper", []):
        base = ("表" if fig["kind"] == "table" else "") + fig["number"]
        targets.add(base.casefold())
        targets.update((base + p["label"]).casefold() for p in fig["panels"])
    orphan = Counter(
        v["figure"]
        for v in config["links"].values()
        if v.get("figure") and v["figure"].casefold() not in targets
    )
    orphan.update(t["figure"] for t in rows if t["figure"].casefold() not in targets)
    return dict(
        **batch,
        items=items,
        counts=dict(counts),
        unmatched=dict(orphan.most_common(25)),
        unmatched_total=sum(orphan.values()),
        **report(),
    )
