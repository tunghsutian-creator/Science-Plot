"""Resolve an XY figure from explicit, current evidence shared by trace and redraw."""

import csv
from hashlib import sha256
import json
from math import isclose, isfinite
from pathlib import Path
import re
from unicodedata import normalize

from . import canvas, curvebook, inventory, panelseries, sheettrace, tablepeek

STYLES = {"curve": ("curve", "curve-points"), "scatter": ("scatter",)}
SOURCE = "分图绘图表"


def _direct(config, target):
    return {
        path: link
        for path, link in config.get("links", {}).items()
        if link.get("figure", "").casefold() == target.casefold()
    }


def _tables(direct):
    return {
        path: link["pins"].get(path)
        for path, link in direct.items()
        if link.get("category") == "绘图数据"
    }


def _axis_unit(heading):
    match = re.search(r"\(([^()]+)\)$", heading)
    return normalize("NFKC", match[1]) if match else None


def _verify_matrix(data, raw):
    """Verify a second table of shared X and named Y columns without assigning identities.

    A numerical match does not authorize inferring specimen IDs, opening distances
    or other metadata from a second source. Only the primary table supplies labels.
    """
    error = "附表与论文源表的坐标、单位或覆盖范围不一致，请核对"
    groups = data["groups"]
    width = len(groups) + 1
    size = len(groups[0]["x"])
    if (
        data["kind"] != "scatter"
        or not size
        or any(len(g["x"]) != size for g in groups)
    ):
        raise ValueError(error)
    try:
        rows = csv.reader(tablepeek._lines(raw), strict=True)
        headings, units = next(rows), next(rows)
        if (
            len(headings) != width
            or len(set(headings)) != width
            or any(not cell.strip() or not tablepeek._safe(cell) for cell in headings)
            or [normalize("NFKC", c.strip()) for c in units]
            != [_axis_unit(data["xheading"])]
            + [_axis_unit(data["heading"])] * len(groups)
        ):
            raise ValueError(error)
        # Column order can differ between exports. Match an entire series,
        # never individual ordinates and never a sorted bag of values.
        candidates = [set(range(len(groups))) for _ in groups]
        count = 0
        for i, row in enumerate(rows):
            if i >= size or len(row) != width:
                raise ValueError(error)
            x, *ys = map(float, row)
            if not all(isfinite(v) for v in (x, *ys)):
                raise ValueError(error)
            for col, y in enumerate(ys):
                candidates[col] = {
                    j
                    for j in candidates[col]
                    if isclose(groups[j]["x"][i], x, rel_tol=1e-12)
                    and isclose(groups[j]["values"][i], y, rel_tol=1e-12)
                }
            count += 1
        if (
            count != size
            or any(len(c) != 1 for c in candidates)
            or len(set.union(*candidates)) != len(groups)
        ):
            raise ValueError(error)
    except (StopIteration, csv.Error, ValueError, OverflowError) as exc:
        raise ValueError(error) from exc


def _pending(figure, label, direct, files):
    part = next((p for p in figure["panels"] if p["label"] == label), figure)
    return "待核" in part.get("text", figure["title"]) or any(
        "待核" in meta.get("note", "") or inventory.stale(meta["pins"], files)
        for meta in direct.values()
    )


def _basis(figure, label, direct):
    """Track the declarations that establish coverage, even when file hashes agree."""
    text = next((p["text"] for p in figure["panels"] if p["label"] == label), "")
    entries = [
        figure["title"],
        text,
        figure.get("note", ""),
        {k: direct[k] for k in _tables(direct)},
    ]
    # Residual series are also checked against the sibling fits.
    if "拟合残差" in text:
        entries.append([p["text"] for p in figure["panels"]])
    return sha256(
        json.dumps(entries, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def stale(record, figure, label, config, files):
    """Linked tables are independent of the registered end-of-task workbooks."""
    direct = _direct(config, record["target"])
    if record["target"] != figure["number"] + label or _pending(
        figure, label, direct, files
    ):
        return True
    if _tables(direct) != record["linked"] or inventory.stale(record["tables"], files):
        return True
    if record.get("basis") != _basis(figure, label, direct):
        return True
    if record["source"] == SOURCE:
        return (
            _books(figure) != record.get("books", {})
            or record["tables"] != record["linked"]
        )
    return record["tables"] != _books(figure)


def _books(figure):
    return {
        k: v
        for k, v in figure["pins"].items()
        if panelseries._SOURCE.fullmatch(Path(k).name)
    }


def read(folder, config, files, number, label, catalog):
    """An unrecognized schema is inspectable, but never a license to guess axes."""
    figure = canvas._figure(config, number)
    target = number + label
    direct = _direct(config, target)
    if _pending(figure, label, direct, files):
        raise ValueError("分图版本或来源待核，请先核对")
    linked = _tables(direct)
    section = (
        sheettrace.inspect(folder, config, files, number).get(label)
        if _books(figure)
        else None
    )
    if section:
        data = curvebook.read(folder, config, files, number, label)
        if not data:
            return None
        source = "ExamplePlots表"
        if linked:
            if len(linked) != 1:
                raise ValueError("附表版本不唯一，需核对分组和用途")
            path, digest = next(iter(linked.items()))
            if (
                Path(path).suffix.lower() != ".csv"
                or files[path]["size"] > tablepeek._MAX_BYTES
            ):
                raise ValueError("附表需单独核对")
            _verify_matrix(
                data, panelseries._source(folder, config, files, path, digest)
            )
    elif linked:
        from . import curvecsv

        data = curvecsv.read(folder, config, files, number, label)
        if not data:
            return None
        source = SOURCE
    else:
        return None
    if any(
        row["current"] and row["figure"].casefold() == target.casefold()
        for row in catalog
    ):
        raise ValueError("同时有登记组表，须先确认覆盖范围和版本")
    pins = {g["path"]: g["sha256"] for g in data["groups"]}
    expected = _books(figure) if section else linked
    if pins != expected or inventory.stale(pins, files):
        raise ValueError("曲线来源未覆盖当前分图的全部绘图表")
    data["linked"] = linked
    data["books"] = _books(figure)
    data["basis"] = _basis(figure, label, direct)
    return data, source


def describe(data, *, values=False):
    """Bound the payload even when there are tens of thousands of points."""
    info = {key: data[key] for key in ("kind", "xheading", "heading", "xlog", "ylog")}
    groups = []
    for g in data["groups"]:
        item = dict(name=g["name"], n=len(g["values"]), locator=g["locator"])
        if values:
            if g["path"] in data.get("linked", {}):
                item["locator"] = Path(g["path"]).name + " · " + item["locator"]
            cols = [g["x"], g["values"]]
            if "labels" in g:
                cols.append(g["labels"])
            item["preview"] = [
                list(pair) for pair in zip(*(c[:4] for c in cols), strict=True)
            ]
        groups.append(item)
    return dict(**info, groups=groups)
