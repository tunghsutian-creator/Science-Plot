"""Read-only reverse lookup over recorded identities and the current paper outline."""

from collections import Counter, defaultdict
from itertools import islice

from . import inventory as inv

_ID = ("sample", "experiment", "condition", "specimen")
FIELDS = {"key", *_ID}
_LIMITS = {"sources": 8, "direct": 24, "review": 24}


def _safe(key):
    # Index keys are opaque, never filenames to resolve or open here.
    return (
        isinstance(key, str)
        and len(key) <= 4096
        and "/" in key
        and "\\" not in key
        and key.isprintable()
        and all(p and not p.startswith(".") for p in key.split("/"))
    )


def _filter(req):
    inv.fields(req, {"op", *FIELDS})
    if req.get("op", "impact") != "impact":
        raise ValueError("请使用 impact 查询")
    where = {k: inv.text(req[k], 500) for k in _ID if k in req}
    if "key" in req and (where or not _safe(req["key"])):
        raise ValueError("请单独提供资料库键或绘图表相对路径")
    return where


def _rows(targets, limit):
    """Keep the first explanation per source, in the original lookup order."""
    rows = []
    for target, evidence in islice(targets.items(), limit):
        items = iter(evidence.items())
        key, reason = next(items)
        row = dict(target=target, key=key, reason=reason)
        if len(evidence) > 1:
            row["also"] = [dict(key=k, reason=r) for k, r in islice(items, 3)]
            omitted = len(evidence) - 1 - len(row["also"])
            if omitted:
                row["moreKeys"] = omitted
        rows.append(row)
    return rows


def analyze(config, files, catalog, req):
    """Preview a specific change, or report already stale evidence without a filter.

    Exact panel tags and saved inputs are distinct from document references.
    One-hop processing links cannot propagate between sibling specimens.
    """
    where = _filter(req)
    links = config.get("links", {})
    edges = defaultdict(list)
    changed, old_labels, archived = set(), set(), set()
    targets, shared, unknown = {}, set(), set()
    parents, figure_sources = {}, defaultdict(set)
    catalog = list(catalog)
    historical = {r["path"] for r in catalog if not r["current"]}
    catalog = [r for r in catalog if r["current"]]
    registered = {}
    for row in catalog:
        key = row["path"]
        registered[key] = row["sha256"]
        if row["outdated"]:
            changed.add(key)

    def compare(pins):
        bad = inv.stale(pins, files)
        changed.update(bad)
        return bad

    def add(key, tag, reason, *, review=False):
        if not key or not tag:
            return
        target = targets.get(tag.casefold())
        if target is None:
            unknown.add(key)
            return
        edges[key].append((target, reason, review or target in shared))

    for item in config.get("paper", []):
        number = item["number"]
        target = "表" + number if item["kind"] == "table" else number
        targets[target.casefold()] = target
        if item.get("panels"):
            shared.add(target)
            figure_sources[target].update(item["pins"])
            for part in item["panels"]:
                panel = number + part["label"]
                parents[panel] = target
                targets[panel.casefold()] = panel
        compare(item["pins"])
        for key in item["pins"]:
            add(key, target, "提纲引用，需核对具体内容", review=True)

    for key, link in links.items():
        if compare(link["pins"]):
            old_labels.add(key)
        add(key, link.get("figure"), "资料库登记")
        figure = targets.get(link.get("figure", "").casefold())
        if figure in shared:
            figure_sources[figure].add(key)
    for topic in config.get("topics", {}).values():
        compare(topic["pins"])
        changed.update(topic.get("relinked", ()))
    for row in catalog:
        add(row["path"], row["figure"], "当前绘图表")

    drafts = config.get("redraws", {})
    review_assets = set(config.get("review_redraws", ()))
    for number, layout in config.get("canvases", {}).items():
        pins = layout["pins"]
        archived.update(k for k in pins if k.startswith("成果/"))
        compare({k: v for k, v in pins.items() if k not in archived})
        reference = layout["reference"]
        counts = Counter(t["asset"] for t in layout["tiles"])
        add(reference, number, "参考整图", review=True)
        for tile in layout["tiles"]:
            asset = tile["asset"]
            if not asset:
                continue
            target = number + tile["label"]
            if counts[asset] > 1 or asset == reference:
                add(asset, number, "画布共用素材", review=True)
            else:
                add(asset, target, "画布素材")
            rec = drafts.get(asset)
            if not rec:
                continue
            if asset in review_assets:
                changed.add(asset)
            for key, digest in rec["tables"].items():
                add(key, target, "已采纳重绘的来源表")
                actual = (
                    files.get(key, {}).get("sha256")
                    if rec["source"] == "ExamplePlots表" or "linked" in rec
                    else registered.get(key)
                )
                if actual != digest:
                    changed.add(key)
            for key, digest in rec.get("linked", {}).items():
                if key not in rec["tables"]:
                    add(key, target, "已采纳重绘的核对表")
                if files.get(key, {}).get("sha256") != digest:
                    changed.add(key)
            for key, digest in rec["crosscheck"].items():
                add(key, target, "已采纳重绘的核对表")
                if registered.get(key) != digest:
                    changed.add(key)

    # A shared processing table is evidence to review, not proof that a
    # particular row or another specimen contributed to the same panel.
    prior = {key: {t for t, _, _ in items} for key, items in edges.items()}
    for key, link in links.items():
        related = link.get("related")
        if related and related != key:
            for left, right in ((key, related), (related, key)):
                for target in sorted(prior.get(right, ())):
                    add(left, target, "登记的处理表关联，需核对具体行", review=True)

    def status(key):
        # A superseded drawing table may still exist in the archive.
        if key in historical and key not in registered and key not in files:
            return "stale"
        if key not in files and key not in archived and key not in registered:
            return "missing"
        if key in changed or key in old_labels:
            return "stale"
        return "current"

    preview = bool(where or "key" in req)
    if "key" in req:
        key = req["key"]
        if not (key in files or key in registered or key in archived or key in changed):
            raise ValueError("未找到已登记的来源或当前绘图表")
        matches = [key]
    elif where:
        matches = [
            k
            for k, link in links.items()
            if _safe(k) and all(link.get(f) == v for f, v in where.items())
        ]
    else:
        matches = [k for k in changed if _safe(k)]

    matches.sort(key=lambda k: (not bool(edges.get(k)), k))
    direct, review, warnings = {}, {}, []
    for key in matches:
        for target, reason, indirect in edges.get(key, ()):
            rows = review if indirect else direct
            rows.setdefault(target, {}).setdefault(key, reason)
    # As in trace.shared, only figure pins and explicit whole-figure tags
    # qualify. Never walk related rows, sibling specimens or a second book.
    if preview and len(matches) == 1 and direct:
        candidates = {
            key
            for panel in direct
            if panel in parents
            for key in figure_sources[parents[panel]]
        }
        books = {
            key
            for key in candidates
            if links.get(key, {}).get("category", files.get(key, {}).get("category"))
            in inv.DATA_CATEGORIES
        }
        if any(
            k not in files and not links.get(k, {}).get("category") for k in candidates
        ):
            warnings.append("整图有缺失且分类未知的来源，复核范围可能不全。")
        for key in sorted(books):
            for target in sorted(prior.get(key, ())):
                if target in direct:
                    continue
                review.setdefault(target, {}).setdefault(
                    key, "共用数据表，需核对引用范围"
                )
        if any(status(key) != "current" for key in books):
            warnings.append("共用数据表已变化或缺失，待核范围按旧登记列出。")
        if unknown.intersection(books):
            warnings.append("共用数据表有登记图号未匹配当前提纲。")
    for target in direct:
        review.pop(target, None)
    if where and len(matches) > 1:
        warnings.append("匹配多条记录，按来源分别核对，未合并样品。")
    if preview and any(status(k) != "current" for k in matches):
        warnings.append("含已变化或缺失的来源，身份和关联按先前登记列出。")
    if unknown.intersection(matches):
        warnings.append("部分登记图号未匹配当前论文提纲。")
    if preview and not matches:
        warnings.append("没有匹配的登记记录。")
    elif any(not edges.get(k) for k in matches):
        warnings.append("部分来源未关联当前图表，不能据此排除影响。")

    # Hints are not evidence. Preserve the exact, empty result and offer
    # only condition values recorded for the other matching identifiers.
    hints = {}
    if not matches and "condition" in where and len(where) > 1:
        other = {k: v for k, v in where.items() if k != "condition"}
        options = sorted(
            {
                link["condition"]
                for k, link in links.items()
                if _safe(k)
                and status(k) == "current"
                and link.get("condition")
                and not link["condition"].startswith("/")
                and all(link.get(f) == v for f, v in other.items())
            }
        )
        if options:
            hints = dict(
                conditions=options[:8], moreConditions=max(0, len(options) - 8)
            )
            warnings.append("其他字段符合的登记条件仅供重查，尚未匹配。")

    def source(key):
        meta = links.get(key, {})
        identity = {
            f: meta[f] for f in _ID if f in meta and not meta[f].startswith("/")
        }
        return dict(key=key, status=status(key), **identity)

    rows = {
        "sources": [source(k) for k in matches[: _LIMITS["sources"]]],
        "direct": _rows(direct, _LIMITS["direct"]),
        "review": _rows(review, _LIMITS["review"]),
    }
    if any("also" in r for role in ("direct", "review") for r in rows[role]):
        warnings.append("同一图表有多份依据，另见 also。moreKeys 表示该项未列出的来源数。")
    sizes = dict(sources=len(matches), direct=len(direct), review=len(review))
    return dict(
        mode="preview" if preview else "review",
        total=len(matches),
        **rows,
        warnings=warnings,
        **hints,
        more={k: max(0, sizes[k] - limit) for k, limit in _LIMITS.items()},
    )
