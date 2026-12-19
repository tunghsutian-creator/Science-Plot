"""A paper outline. Only explicit figure tags connect a panel to data."""

from collections import Counter, defaultdict
import re

from . import inventory as inv

FIELDS = {"kind", "number", "panel", "entries", "generation", "offset", "limit"}
ENTRY = {"kind", "number", "title", "panels", "layout", "note", "refs"}


def _kind(kind):
    if kind not in ("figure", "table"):
        raise ValueError("kind 须为 figure 或 table")
    return kind


def _number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[Ss]?[1-9][0-9]{0,3}", value):
        raise ValueError("图表编号应为 1、2、S1 等")
    return value.upper()


def _label(value):
    if not isinstance(value, str) or not re.fullmatch("[a-zA-Z]", value):
        raise ValueError("分图编号应为单个英文字母")
    return value.lower()


def _line(value, limit):
    if not inv.text(value, limit).isprintable():
        raise ValueError("请用单行文字描述图表")
    return value.strip()


def references(request):
    """Only fingerprint the documents explicitly used to draft an entry."""
    if set(request) - {"op", "generation", "entries"}:
        raise ValueError("提纲修改与查询请分开")
    entries = request["entries"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
        raise ValueError("请指定本轮要整理的 1 至 100 项图表")
    result = []
    for e in entries:
        inv.fields(e, ENTRY)
        refs = e.get("refs", [])
        if not isinstance(refs, list) or len(refs) > 32:
            raise ValueError("refs 应为最多 32 个资料库键")
        result.extend(inv.text(k, 4096) for k in refs)
    return result


def _entry(raw, files):
    kind = _kind(raw.get("kind"))
    number = _number(raw.get("number"))
    title = _line(raw.get("title"), 160)
    note = _line(raw["note"], 400) if raw.get("note") != "" and "note" in raw else ""
    parts = raw.get("panels", [])
    if not isinstance(parts, list) or (parts and kind != "figure"):
        raise ValueError("仅图片可设置分图列表")
    panels = []
    labels = set()
    for part in parts:
        inv.fields(part, {"label", "text"})
        label = _label(part.get("label"))
        if label in labels:
            raise ValueError("分图编号重复")
        labels.add(label)
        panels.append(dict(label=label, text=_line(part.get("text"), 240)))
    layout = raw.get("layout", [])
    if not isinstance(layout, list) or not all(
        isinstance(x, str) and re.fullmatch("[a-z]+", x) for x in layout
    ):
        raise ValueError("每行填一串小写分图编号")
    if layout and Counter("".join(layout)) != Counter(labels):
        raise ValueError("拼图安排须恰好覆盖每个分图一次，未确定可留空")
    return dict(
        kind=kind,
        number=number,
        title=title,
        note=note,
        panels=panels,
        layout=layout,
        pins=inv.pin(raw.get("refs", []), files),
    )


def _key(entry):
    n = entry["number"]
    return (n.startswith("S"), entry["kind"], int(n.removeprefix("S")))


def write(config, request, files):
    before = config.get("paper", [])
    entries = {_key(e): e for e in before}
    seen = set()
    for raw in request["entries"]:
        e = _entry(raw, files)
        key = _key(e)
        if key in seen:
            raise ValueError("同一图表只提供一份提纲")
        seen.add(key)
        entries[key] = e
    after = [entries[k] for k in sorted(entries)]
    if after != before:
        config["paper"] = after
        config["paper_revision"] = config.get("paper_revision", 0) + 1


def outline(config, files, plot_data):
    tagged = Counter(f["figure"] for f in files.values() if "figure" in f)
    current = defaultdict(list)
    for item in plot_data:
        if item["current"]:
            current[item["figure"].casefold()].append(item)
    result = []
    for e in config.get("paper", []):
        prefix = ("表" if e["kind"] == "table" else "") + e["number"]
        panels = []
        for p in e["panels"] or [dict(label="", text=e["title"])]:
            target = prefix + p["label"]
            items = current[target.casefold()]
            review = sum(t["outdated"] for t in items)
            panels.append(
                dict(
                    **p,
                    target=target,
                    sources=tagged[target],
                    tables=len(items) - review,
                    review=review,
                )
            )
        result.append(
            dict(
                kind=e["kind"],
                number=e["number"],
                title=e["title"],
                layout=e["layout"],
                note=e["note"],
                outdated=bool(inv.stale(e["pins"], files)),
                panels=panels,
                refs=list(e["pins"]),
            )
        )
    return result


def read(request, data, page):
    if "entries" in request:
        return dict(updated=len(request["entries"]), total=len(data["paper"]))
    kind = _kind(request["kind"]) if "kind" in request else None
    number = _number(request["number"]) if "number" in request else None
    panel = _label(request["panel"]) if "panel" in request else None
    if panel and (not number or kind == "table"):
        raise ValueError("请先指定分图所属的图片编号")
    rows = []
    for entry in data["paper"]:
        if (kind and kind != entry["kind"]) or (number and number != entry["number"]):
            continue
        if not number:
            rows.append(
                dict(
                    kind=entry["kind"],
                    number=entry["number"],
                    title=entry["title"],
                    layout=entry["layout"],
                    outdated=entry["outdated"],
                )
            )
            continue
        parts = [p for p in entry["panels"] if not panel or p["label"] == panel]
        if not parts:
            continue
        if panel or len(parts) == 1:
            target = parts[0]["target"].casefold()
            tables = [
                t
                for t in data["plot_data"]
                if t["current"] and t["figure"].casefold() == target
            ]
            parts = [
                dict(
                    parts[0],
                    inputs=[
                        {k: t[k] for k in ("topic", "series", "path", "outdated")}
                        for t in tables[:5]
                    ],
                )
            ]
        rows.append(dict(entry, panels=parts))
    return dict(draft=True, **page(request, rows))
