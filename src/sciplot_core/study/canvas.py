"""Editable, relative panel placements. Never bake previews into the study index."""

from itertools import combinations
from math import isfinite
from pathlib import Path
from . import inventory as inv, paper

FIELDS = {"number", "generation", "tiles", "reference", "aspect", "compact", "moves"}
GEOMETRY = ("x", "y", "w", "h")
SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".pdf"}
TILE = {"label", "x", "y", "w", "h", "crop", "asset"}


def _coordinate(value, lo=0, hi=1):
    if type(value) not in (int, float) or not lo <= value <= hi or not isfinite(value):
        raise ValueError("请检查画布尺寸或坐标")
    return round(value, 7)


def _rect(values):
    if not isinstance(values, list) or len(values) != 4:
        raise ValueError("区域须用相对坐标 [x,y,w,h]")
    x, y, w, h = (_coordinate(v, 0 if i < 2 else 0.001) for i, v in enumerate(values))
    if max(x + w, y + h) > 1.000001:
        raise ValueError("分图或裁剪范围超出边界")
    return [x, y, min(w, round(1 - x, 7)), min(h, round(1 - y, 7))]


def check_overlap(tiles):
    # Generated thirds stay exact while the wire format rounds to seven places.
    for a, b in combinations(tiles, 2):
        if all(
            min(a[p] + a[size], b[p] + b[size]) - max(a[p], b[p]) > 5.0001e-8
            for p, size in (("x", "w"), ("y", "h"))
        ):
            raise ValueError(f"建议中的分图 {a['label']} 与 {b['label']} 重叠")


def _asset(name):
    if name == "":
        return ""
    if (
        not inv.text(name, 4096).isprintable()
        or "\\" in name
        or Path(name).suffix.lower() not in SUFFIXES
        or any(not p or p.startswith(".") for p in name.split("/"))
    ):
        raise ValueError("请选择已登记的 PDF、PNG、JPEG 或 WebP")
    return name


def references(req, config):
    if "compact" in req:
        raise ValueError("compact 只用于读取画布")
    if "moves" in req:
        inv.fields(req, {"op", "number", "generation", "moves"})
        number = paper._number(req.get("number"))
        saved = config.get("canvases", {}).get(number)
        pins = (saved or _figure(config, number))["pins"]
        return {k for k in pins if not k.startswith("成果/")}
    rows = req.get("tiles")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 26:
        raise ValueError("请提交整张图的分图列表")
    assets = {_asset(req.get("reference", ""))}
    for t in rows:
        inv.fields(t, TILE)
        assets.add(_asset(t.get("asset", "")))
    return {k for k in assets if k and not k.startswith("成果/")}


def _figure(config, number):
    for e in config.get("paper", []):
        if e["kind"] == "figure" and e["number"] == number:
            return e
    raise ValueError("请先在论文图表中建立这张图")


def _labels(figure):
    return [p["label"] for p in figure["panels"]] or [""]


def _template(figure):
    layout = figure["layout"] or [_labels(figure)]
    tiles = []
    for y, row in enumerate(layout):
        for x, label in enumerate(row):
            tiles.append(
                dict(
                    label=label,
                    x=x / len(row),
                    y=y / len(layout),
                    w=1 / len(row),
                    h=1 / len(layout),
                    crop=[0, 0, 1, 1],
                    asset="",
                )
            )
    return dict(
        aspect=1.4,
        tiles=tiles,
        reference=next(
            (k for k in figure["pins"] if Path(k).suffix.lower() in SUFFIXES), ""
        ),
    )


def _pin_assets(keys, files, records):
    attachments = {f["path"]: f["sha256"] for rec in records for f in rec["files"]}
    pins = {}
    for key in keys:
        if not key:
            continue
        digest = (
            attachments.get(key)
            if key.startswith("成果/")
            else files.get(key, {}).get("sha256")
        )
        if not digest:
            raise ValueError("请从资料库或已归档的图中选取素材")
        pins[key] = digest
    return pins


def _moved(config, number, files, moves):
    """Only replace named coordinates. Keep the exact crop and layer order."""
    current = state(config, number, files)
    if current["outdated"]:
        raise ValueError("提纲或素材已变动，请先复核画布")
    tiles = {t["label"]: t for t in current["tiles"]}
    if not isinstance(moves, list) or not 1 <= len(moves) <= len(tiles):
        raise ValueError("moves 须为非空分图调整列表，每个分图至多一次")
    seen = set()
    for change in moves:
        inv.fields(change, {"label", *GEOMETRY})
        label = change.get("label")
        if (
            not isinstance(label, str)
            or label not in tiles
            or label in seen
            or len(change) < 2
        ):
            raise ValueError("请提供已有分图的唯一 label 和要调整的坐标")
        seen.add(label)
        tile = tiles[label]
        proposed = tile | change
        actual = _rect([proposed[k] for k in GEOMETRY])
        if any(
            round(proposed[k], 7) != v for k, v in zip(GEOMETRY, actual, strict=True)
        ):
            raise ValueError("分图范围超出边界")
        tiles[label] = tile | {
            k: v for k, v in zip(GEOMETRY, actual, strict=True) if k in change
        }
    return current["aspect"], current["reference"], list(tiles.values())


def _full(fig, req):
    aspect = _coordinate(req.get("aspect"), 0.2, 5)
    expected = _labels(fig)
    reference = _asset(req.get("reference", ""))
    tiles = []
    for t in req["tiles"]:
        label = t.get("label")
        if label not in expected:
            raise ValueError("分图缺失、重复或编号与提纲不符，请刷新")
        expected.remove(label)
        x, y, w, h = _rect([t.get(k) for k in ("x", "y", "w", "h")])
        tiles.append(
            dict(
                label=label,
                x=x,
                y=y,
                w=w,
                h=h,
                crop=_rect(t.get("crop", [0, 0, 1, 1])),
                asset=_asset(t.get("asset", "")),
            )
        )
    if expected:
        raise ValueError("画布不能漏掉提纲中的分图")
    return aspect, reference, tiles


def write(config, req, files, records):
    number = paper._number(req.get("number"))
    if "moves" in req:
        aspect, reference, tiles = _moved(config, number, files, req["moves"])
    else:
        aspect, reference, tiles = _full(_figure(config, number), req)
    keys = {reference, *(t["asset"] for t in tiles)}
    saved = dict(
        aspect=aspect,
        tiles=tiles,
        reference=reference,
        pins=_pin_assets(keys, files, records),
    )
    canvases = config.setdefault("canvases", {})
    if saved != canvases.get(number):
        canvases[number] = saved
        config["canvas_revision"] = config.get("canvas_revision", 0) + 1


def state(config, number, files):
    fig = _figure(config, number)
    saved = config.get("canvases", {}).get(number)
    stale = bool(inv.stale(fig["pins"], files))
    if not saved:
        return dict(**_template(fig), outdated=stale)
    # Archive attachments have already been verified by archive.history().
    source = {k: v for k, v in saved["pins"].items() if not k.startswith("成果/")}
    stale = stale or bool(inv.stale(source, files))
    tiles = saved["tiles"]
    if set(_labels(fig)) != {t["label"] for t in tiles}:
        # Never associate an old image with a new panel by its position.
        prior = {t["label"]: t for t in tiles}
        tiles = [prior.get(t["label"], t) for t in _template(fig)["tiles"]]
        stale = True
    review = [
        t["label"] for t in tiles if t["asset"] in config.get("review_redraws", [])
    ]
    return dict(
        **({"reviewPanels": review} if review else {}),
        aspect=saved["aspect"],
        tiles=tiles,
        reference=saved["reference"],
        outdated=stale,
    )


def read(config, req, files):
    number = paper._number(req.get("number"))
    if "tiles" in req or "moves" in req:
        return dict(number=number, saved=True)
    if type(req.get("compact", False)) is not bool:
        raise ValueError("compact 须为布尔值")
    if "aspect" in req or "reference" in req:
        raise ValueError("修改画布请提交完整 tiles")
    result = state(config, number, files)
    if req.get("compact"):
        result.pop("reference")
        result["tiles"] = [
            dict(label=t["label"], **{k: round(t[k], 7) for k in GEOMETRY})
            for t in result["tiles"]
        ]
        return dict(number=number, **result)
    return dict(
        number=number, title=_figure(config, number)["title"], draft=True, **result
    )
