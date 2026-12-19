"""One isolated, read-only panel preview; only an explicit local accept archives it."""

from collections import deque
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
from threading import Lock
from unicodedata import normalize

from . import (
    appearance,
    archive,
    board,
    canvas,
    curve,
    discuss,
    inventory,
    paneldata,
    panelseries,
    paper,
    plotdata,
    sheettrace,
)


_ALTERNATES = {
    "points": "mean-sd",
    "mean-sd": "points",
    "curve": "curve-points",
    "curve-points": "curve",
}
_MODES = {
    "points": "实测点",
    "mean-sd": "实测点和均值 ± 样本标准差",
    "curve": "曲线",
    "curve-points": "曲线与标记",
    "scatter": "散点",
}


def validate(req):
    action = req.get("action")
    required = {"op", "number", "label", "style", "generation", "action"}
    if action == "accept":
        required.add("digest")
        if not isinstance(req.get("digest"), str) or not re.fullmatch(
            r"[a-f0-9]{64}", req["digest"]
        ):
            raise ValueError("请重新预览分图")
    if (
        action not in ("preview", "accept")
        or req.keys() != required
        or not isinstance(req["style"], str)
        or (
            req["style"] not in _MODES
            and not (action == "preview" and req["style"] == "auto")
        )
        or not isinstance(req["generation"], str)
        or paper._number(req["number"]) != req["number"]
        or (req["label"] != "" and paper._label(req["label"]) != req["label"])
    ):
        raise ValueError("请选择单个分图和有效的重绘样式")


def _unit(heading):
    unit = re.search(r"\(([^()]+)\)\s*$", normalize("NFKC", heading))
    if not unit:
        return None
    value = re.sub(r"\s+|·", "", unit[1]).replace("−", "-")
    return value.replace("Jg-1", "J/g")


def _corroborate(source, registered):
    """Account for every current table exactly once. Never append duplicate points."""
    if not _unit(source["heading"]) or _unit(source["heading"]) != _unit(
        registered["heading"]
    ):
        raise ValueError("登记表与ExamplePlots表的单位需要先核对")

    def quantity(heading):
        title = normalize("NFKC", heading).rsplit("(", 1)[0]
        return " ".join(title.casefold().split())

    full, short = quantity(source["heading"]), quantity(registered["heading"])
    if not full or (
        full != short
        and not (
            full == "specific tensile toughness"
            and short == "specific toughness"
            and _unit(source["heading"]) == "J/g"
        )
    ):
        raise ValueError("登记表与ExamplePlots表的物理量需要先核对")
    remaining = list(source["groups"])
    for entry in registered["groups"]:
        name = normalize("NFKC", entry["name"])
        matches = [
            group
            for group in remaining
            if all(
                re.search(
                    r"(?<![a-zA-Z0-9.])" + re.escape(part) + r"(?![a-zA-Z0-9.])", name
                )
                for part in normalize("NFKC", group["name"]).split(" · ")
            )
            and len(group["values"]) == len(entry["values"])
            and all(
                isclose(a, b, rel_tol=1e-10, abs_tol=0)
                for a, b in zip(
                    sorted(group["values"]), sorted(entry["values"]), strict=True
                )
            )
        ]
        if len(matches) != 1:
            raise ValueError("登记表和ExamplePlots表的组别或点值不一致，请先核对")
        remaining.remove(matches[0])


def _coverage(figure, label, groups):
    # Only an explicit per-panel count may establish completeness for a
    # registered subset of a pre-existing picture. Never guess from its pixels.
    if not label:
        return False
    match = re.findall(
        rf"(?<![0-9A-Za-z]){re.escape(label)}\s*共\s*(\d{{1,3}})\s*组[，,]\s*每组\s*(\d{{1,4}})\s*点",
        figure.get("note", ""),
    )
    if not match:
        return False
    if (
        len(match) != 1
        or int(match[0][0]) != len(groups)
        or any(len(group["values"]) != int(match[0][1]) for group in groups)
    ):
        raise ValueError("绘图表的分组或样本数与提纲不符，请核对后重绘")
    return True


def verify(folder, req, config, files):
    keys = discuss.references(req, config)
    for key in tuple(keys):
        if link := config["links"].get(key):
            keys.update(link["pins"])
    try:
        inventory.verify_sources(folder, config, files, keys)
    except (ValueError, OSError) as exc:
        raise board.Conflict("图表来源发生变化，请重新核对") from exc


def refresh(config, files, catalog):
    """Flag linked drafts without blocking the next proposal or changing a receipt."""
    links = config.get("redraws", {})
    if not links:
        return False
    review = set()
    for number, layout in config.get("canvases", {}).items():
        for tile in layout["tiles"]:
            asset = tile["asset"]
            if not (record := links.get(asset)):
                continue
            target = record["target"]
            rows = [
                r
                for r in catalog
                if r["current"] and r["figure"].casefold() == target.casefold()
            ]
            current = {r["path"]: r["sha256"] for r in rows}
            tables = record["tables"]
            if "linked" in record:
                if rows or curve.stale(
                    record, canvas._figure(config, number), tile["label"], config, files
                ):
                    review.add(asset)
                continue
            if record["source"] == "ExamplePlots表":
                pins = canvas._figure(config, number)["pins"]
                if inventory.stale(tables, files) or any(
                    pins.get(k) != v for k, v in tables.items()
                ):
                    review.add(asset)
                tables = record["crosscheck"]
            if (
                len(current) != len(rows)
                or current != tables
                or any(r["outdated"] for r in rows)
            ):
                review.add(asset)
    if sorted(review) == config.get("review_redraws", []):
        return False
    if review:
        config["review_redraws"] = sorted(review)
    else:
        config.pop("review_redraws", None)
    return True


def _verify_section(official, section):
    # Both readers must agree on a single, contiguous title + header +
    # complete four-column series. Never draw points outside the cited range.
    bounds = section and re.fullmatch(r"A(\d+):D(\d+)", section["range"])
    if bounds:
        start, end = map(int, bounds.groups())
        groups = official["groups"]
        rows = sum(2 + len(group["values"]) for group in groups)
        addresses = (
            {f"{section['sheet']}!D{row}" for row in range(start + 2, end + 1)}
            if end == start + 1 + rows
            else set()
        )
        if addresses and all(
            address in addresses for group in groups for address in group["specimens"]
        ):
            return
    raise ValueError("ExamplePlots表标题或范围不明确，请核对分图与数据行")


def resolve_data(folder, config, files, number, label, tile, catalog):
    """Use identical evidence and group coverage in the inspector and the renderer."""
    figure = canvas._figure(config, number)
    official = panelseries.read(folder, config, files, number, label)
    if official:
        _verify_section(
            official, sheettrace.inspect(folder, config, files, number).get(label)
        )
    rows = [
        row
        for row in catalog
        if row["current"] and row["figure"].casefold() == (number + label).casefold()
    ]
    registered = paneldata.read(folder, rows, number, label) if rows else None
    if not official and not registered:
        raise ValueError(f"图 {number}{label} 缺少可核验的分组绘图表")
    if official and registered:
        _corroborate(official, registered)
    data = official or registered
    counts = _coverage(figure, label, data["groups"])
    # Do not replace an existing illustration with an unconfirmed subset.
    previous = config.get("redraws", {}).get(tile["asset"], {})
    same_groups = (
        previous.get("target") == number + label
        and previous.get("heading") == data["heading"]
        and previous.get("source") == "登记绘图表"
        and previous.get("groups") == [g["name"] for g in data["groups"]]
    )
    verified = bool(official or counts or not tile["asset"] or same_groups)
    return data, official, rows, verified


def prepare(folder, req, config, files, topics, records):
    number, label = req["number"], req["label"]
    style = req["style"]
    catalog = plotdata.catalog(folder, records, config, topics)
    if style == "auto":
        catalog = list(catalog)
        refresh(config, files, catalog)
    _, _, layout = discuss._scope(config, number, files, {"labels": [label]})
    tile = next(t for t in layout["tiles"] if t["label"] == label)
    aspect = layout["aspect"] * tile["w"] / tile["h"]
    # Automatic resolution checks aspect after evidence, to avoid prompting
    # a layout change when no verified table exists in the first place.
    if style != "auto" and not 0.65 <= aspect <= 2.4:
        raise ValueError("请先调整分图的宽高比")
    from . import trace

    if style != "auto" and trace.stale_links(
        config, files, trace._tags(config), number, label
    ):
        raise ValueError("分图来源或共用数据表已变化，请先核对版本")
    if style == "auto":
        data, source, rows = trace.automatic(
            folder, config, files, catalog, number, label, layout
        )
        style = data.get("kind", "mean-sd")
        verified = True
    elif style in ("curve", "curve-points", "scatter"):
        resolved = curve.read(folder, config, files, number, label, catalog)
        if not resolved:
            raise ValueError("未找到可核验的成对坐标，请检查分图数据和绘图样式")
        data, source = resolved
        if style not in curve.STYLES[data["kind"]]:
            raise ValueError("坐标类型与样式不符，散点不能跨样品连线")
        verified = data.get("complete", True)
        rows = []
    else:
        data, official, rows, verified = resolve_data(
            folder, config, files, number, label, tile, catalog
        )
        source = "ExamplePlots表" if official else "登记绘图表"
    if "kind" in data:
        identifiers = "来源坐标区段"
        corroborated = []
    else:
        official = source == "ExamplePlots表"
        identifiers = "来源单元格" if official else "试样编号"
        corroborated = (
            [dict(path=r["path"], sha256=r["sha256"]) for r in rows] if official else []
        )
    return dict(
        number=number,
        label=label,
        generation=req["generation"],
        style=style,
        aspect=aspect,
        original=tile,
        source=source,
        identifiers=identifiers,
        corroborated=corroborated,
        data=appearance.bind(data, config, files),
        canAccept=verified,
    )


class Session:
    """Opaque, generation-bound tickets. Never send raw point values to the agent."""

    def __init__(self, folder=None):
        self._folder = folder
        self._lock = Lock()
        # Evict whole proposals, never one half of a pair. At most 12 PNGs.
        self._pending = deque(maxlen=6)

    def close(self):
        with self._lock:
            self._pending.clear()

    def _registered_tables(self, recipe):
        # Project-local tables are outside the source inventory. Their contents
        # may change without changing the study generation. Pin only this
        # panel's primary or corroborating tables, once for both image styles.
        stamps = {}
        if self._folder is None:
            return stamps
        rows = (
            recipe["data"]["groups"]
            if recipe["source"] == "登记绘图表"
            else recipe["corroborated"]
        )
        for row in rows:
            path = self._folder / row["path"]
            try:
                stamps[path] = path.lstat()
            except OSError as exc:
                raise board.Conflict("绘图表已失效，请核对后重新预览") from exc
            if not plotdata.intact(self._folder, row):
                raise board.Conflict("绘图表已失效，请核对后重新预览")
        return stamps

    def _ticket(self, key):
        with self._lock:
            item = next((pair[key] for pair in self._pending if key in pair), None)
        if item is not None:
            try:
                for path, expected in item[2].items():
                    inventory._verify(path.lstat(), expected)
            except (OSError, ValueError) as exc:
                raise board.Conflict("绘图表已失效，请核对后重新预览") from exc
        return item

    def image(self, key, generation):
        item = self._ticket(key)
        if item is None or item[0]["generation"] != generation:
            raise board.Conflict("预览已失效，请重新选择分图")
        return item[1]

    def _rendered(self, recipe):
        # Only compare after the caller has re-read and verified the sources.
        # The existing six proposals bound memory. Reuse pixels, never a ticket.
        with self._lock:
            for pair in reversed(self._pending):
                for previous, png, _ in pair.values():
                    if previous == recipe:
                        return png
        return None

    def preview(self, recipe):
        from . import panelart

        data = recipe["data"]
        stamps = self._registered_tables(recipe)
        pair = {}

        if "kind" in data:
            from . import curveart

            renderer = curveart.render
            summary = curve.describe(data)
        else:
            renderer = panelart.render
            summary = dict(
                heading=data["heading"],
                groups=[
                    dict(name=g["name"], n=len(g["values"])) for g in data["groups"]
                ],
            )

        def render(style):
            selected = dict(recipe, style=style)
            raw = self._rendered(selected)
            if raw is None:
                raw = renderer(data, style, recipe["label"], recipe["aspect"])
            if len(raw) > 3 * 1024 * 1024:
                raise ValueError("分图过大，请简化分组")
            key = secrets.token_hex(32)
            pair[key] = selected, raw, stamps
            return dict(style=style, asset=f"@redraw/{key}.png", digest=key)

        primary = render(recipe["style"])
        try:
            other = _ALTERNATES.get(recipe["style"])
            alternate = render(other) if other else None
        except (ArithmeticError, OSError, RuntimeError, ValueError):
            # Only the requested style is required for a usable preview.
            alternate = None
        with self._lock:
            self._pending.append(pair)
        return dict(
            **primary,
            **({"alternate": alternate} if alternate else {}),
            **{
                k: recipe[k]
                for k in (
                    "generation",
                    "number",
                    "label",
                    "source",
                    "canAccept",
                )
            },
            **summary,
            warning="" if recipe["canAccept"] else "尚未核实完整分组，仅供预览。",
        )

    def accept(self, folder, digest, recipe, config, files, records):
        stored = self._ticket(digest)
        if not stored or stored[0] != recipe:
            raise board.Conflict("建议、数据或分图已变化，请重新预览")
        if not recipe["canAccept"]:
            raise ValueError("尚未核实完整分组，仅供预览。")
        raw = stored[1]
        number, label = recipe["number"], recipe["label"]
        target = number + label
        current = canvas.state(config, number, files)
        before = config.get("canvases", {}).get(number, {})
        keys = {current["reference"], *(t["asset"] for t in current["tiles"])}
        pins = canvas._pin_assets(keys, files, records)
        if before and pins != before["pins"]:
            raise board.Conflict("原画布素材已变化，请重新预览")
        data = recipe["data"]
        names = [g["name"] for g in data["groups"]]
        mode = _MODES[recipe["style"]]
        if (
            recipe["original"]["asset"] not in config.get("review_redraws", [])
            and before.get("pins", {}).get(recipe["original"]["asset"])
            == sha256(raw).hexdigest()
            and recipe["original"]["crop"] == [0, 0, 1, 1]
        ):
            raise ValueError("分图没有变化")
        with TemporaryDirectory(dir=folder, prefix=".分图-") as tmp:
            png = Path(tmp) / f"图 {target}.png"
            meta = Path(tmp) / f"图 {target} 重绘记录.json"
            png.write_bytes(raw)
            meta.write_text(
                json.dumps(recipe, ensure_ascii=False, indent=2, allow_nan=False),
                encoding="utf-8",
            )
            receipt = archive.write(
                folder,
                dict(
                    topic="分图草稿",
                    generation=recipe["generation"],
                    summary=f"图 {target} · {mode} · {len(names)} 组，{sum(len(g['values']) for g in data['groups'])} 个点",
                    files=[str(png), str(meta)],
                ),
            )
        asset = next(f["path"] for f in receipt["files"] if f["path"].endswith(".png"))
        tiles = [
            dict(t, asset=asset, crop=[0, 0, 1, 1]) if t["label"] == label else t
            for t in current["tiles"]
        ]
        # Preserve exact floating-point coordinates, order, reference and other crops.
        keys = {current["reference"], *(t["asset"] for t in tiles)}
        config.setdefault("canvases", {})[number] = dict(
            aspect=current["aspect"],
            reference=current["reference"],
            tiles=tiles,
            pins=canvas._pin_assets(keys, files, [receipt, *records]),
        )
        config.setdefault("redraws", {})[asset] = dict(
            target=target,
            groups=names,
            heading=data["heading"],
            source=recipe["source"],
            tables={g["path"]: g["sha256"] for g in data["groups"]},
            crosscheck={r["path"]: r["sha256"] for r in recipe["corroborated"]},
            **(
                {k: data[k] for k in ("kind", "linked", "books", "basis")}
                if "kind" in data
                else {}
            ),
        )
        config["canvas_revision"] = config.get("canvas_revision", 0) + 1
        discuss.invalidate(config)
        return receipt["path"]
