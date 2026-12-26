"""Structural checks applied equally to published and regenerated plates."""

from math import isclose
from xml.etree import ElementTree as ET
import csv
import pymupdf
from openpyxl import load_workbook
from sciplot_core.studio_core import svg_interop_audit

from .showcase import WIDTHS, NAMES, CELLS

PT = 72 / 25.4


def vector(stem, w, h=55):
    root = ET.parse(stem.with_suffix(".svg")).getroot()
    svg_interop_audit.audit(root)
    assert root.get("width") == f"{w}mm" and root.get("height") == f"{h}mm"
    assert not root.findall(".//{*}image") and root.findall(".//{*}text")
    ids = [g.get("id") for g in root.iter() if g.get("id")]
    assert len(ids) == len(set(ids))
    if h == 55:
        assert "axes" in ids and any(
            g.get("data-target", "").startswith("layer:") for g in root.iter()
        )
    with pymupdf.open(stem.with_suffix(".pdf")) as pdf:
        assert len(pdf) == 1 and not pdf[0].get_images()
        assert len(pdf[0].get_drawings()) > 5 and pdf[0].get_text()
        assert all(
            isclose(x, mm * PT, abs_tol=0.55) for x, mm in zip(pdf[0].rect[2:], (w, h), strict=True)
        )
    return root


def verify_key(root, name):
    text = root.findall(".//{*}text")
    title, count = ("Order", 10) if name == "phase" else ("Yield", 5)
    right = next(float(t.get("x")) for t in text if t.text == title)
    ticks = sorted((float(t.text), float(t.get("y"))) for t in text if float(t.get("x")) > right)
    assert [v for v, _ in ticks] == [i / count for i in range(count + 1)]
    low, high = ticks[0][1], ticks[-1][1]
    assert all(isclose(y, low + v * (high - low), abs_tol=0.02) for v, y in ticks)
    if name == "ternary":
        labels = {t.text: t for t in text if t.text in ("A", "B", "C")}
        assert set(labels) == set("ABC") and all(
            "transform" not in t.attrib for t in labels.values()
        )


def geometry(folder, published=False):
    for name, width, cell in zip(NAMES, WIDTHS, CELLS, strict=True):
        stem = folder / name if published else folder / "figures" / cell["panel"]
        panel = vector(stem, width)
        ids = [g.get("data-target", "") for g in panel.iter()]
        if name in ("phase", "ternary"):
            verify_key(panel, name)
        if name == "phase":
            assert next(i for i, k in enumerate(ids) if k.startswith("layer:main:Field")) < next(
                i for i, k in enumerate(ids) if k.startswith("layer:main:Domain")
            )
        if name == "raincloud":
            assert "***" in "".join(panel.itertext())
    root = vector(folder / ("showcase_plate" if published else "plates/Figure1"), 180, 170)
    assert "".join(root.find("./*[@id='labels']").itertext()) == "abcde"
    for key, cell, width in zip("abcde", CELLS, WIDTHS, strict=True):
        node = root.find(f"./{{*}}g[@id='panel-{key}']")
        assert node.get("data-panel") == cell["panel"] and not node.findall(".//{*}svg")
        x, y = cell["col"] * 30 * PT, cell["row"] * 57.5 * PT
        assert node.get("transform") == (f"translate({x:.6f},{y:.6f})" if x or y else None)
        paper = node.find(".//{*}g[@data-target='panel']/{*}rect")
        for axis, mm in (("width", width), ("height", 55)):
            assert isclose(float(paper.get(axis)), mm * PT, abs_tol=1e-5)


def source_data(folder, prepared):
    book = load_workbook(folder / "Source Data.xlsx", read_only=True)
    try:
        assert book.sheetnames == [f"Fig 1{k}" for k in "abcde"]
        files = ["response", "orientation", "field", "mixtures", "spectra"]
        for page, name in zip(book, files, strict=True):
            with (prepared / (name + ".csv")).open() as f:
                rows = csv.reader(f)
                headers = next(rows)
                raw = [list(map(float, row)) for row in rows]
            data = iter(page.values)
            groups = next(data)
            titles = next(data)
            if name == "response":
                assert groups == ("Response",)
                assert titles == tuple(str(i) for i in range(1, 5))
                values = [[y for x, y in raw if x == i] for i in range(1, 5)]
                raw = [list(row) for row in zip(*values, strict=True)]
            elif name == "spectra":
                assert list(groups[::2]) == [f"{k[1:]} °C" for k in headers[1:]]
                assert titles == ("Wavenumber (cm⁻¹)", "Intensity") * (len(headers) - 1)
                raw = [[v for y in row[1:] for v in (row[0], y)] for row in raw]
            else:
                assert all(k in title for k, title in zip(headers, titles, strict=True))
            for expected, record in zip(raw, data, strict=True):
                assert list(record) == expected
    finally:
        book.close()
