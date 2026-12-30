"""Measure rendered vectors in page points, after the native PDF/SVG transforms."""

from collections import Counter
from itertools import pairwise
from math import dist, isclose
from xml.etree import ElementTree as ET

import pymupdf

from sciplot_core.studio_core.svg_interop_audit import audit

MM = 25.4 / 72


def rgb(channels):
    return "#" + "".join(f"{round(v * 255):02x}" for v in channels) if channels else None


def close(actual, expected, tolerance=0.02):
    return isclose(actual, expected, abs_tol=tolerance)


def outer(path):
    r = path["rect"]
    return max(r.width, r.height) + (path["width"] or 0)


def geometry(page, *, specimen_pen=0.5):
    # MuPDF emits page-space paths and pen widths for both SVG (including
    # nested transforms and viewBox) and PDF (including graphics-state cm).
    paths = page.get_drawings()
    pens = [p["width"] for p in paths if p["color"] is not None]
    assert pens and all(any(close(w, v) for v in (specimen_pen, 0.5, 0.75, 1)) for w in pens), set(
        pens
    )
    return paths


def bounds(paths):
    # Measure the axis centrelines, independent of XML data-plot-mm.
    runs = [p["rect"] for p in paths if p["color"] and close(p["width"], 0.75)]
    horizontal = max((r for r in runs if r.height < 0.01), key=lambda r: r.width)
    vertical = max((r for r in runs if r.width < 0.01), key=lambda r: r.height)
    return pymupdf.Rect(horizontal.x0, vertical.y0, horizontal.x1, vertical.y1)


def dots(paths):
    for p in paths:
        r = p["rect"]
        if (
            p["color"]
            and min(r.width, r.height) > 1
            and max(r.width, r.height) < 6
            and (len(p["items"]) >= 3 or p["items"][0][0] in {"re", "qu"})
        ):
            yield p


def painted(image, rect, color):
    # Sample the final composited page too. A hidden point or a point behind
    # an opaque box cannot pass simply by occurring in a content stream.
    x, y = round(5 * (rect.x0 + rect.x1)), round(5 * (rect.y0 + rect.y1))
    target = bytes.fromhex(color[1:])
    return sum(
        max(abs(a - b) for a, b in zip(image.pixel(i, j), target, strict=True)) <= 2
        for i in range(x - 9, x + 10)
        for j in range(y - 9, y + 10)
    )


def check_solid_svg(root, colors, *, flags=False):
    # MuPDF may omit the dash array of a polyline when reading SVG.
    weak = False
    for line in root.findall(".//{*}polyline"):
        if line.get("stroke", "").lower() not in colors:
            continue
        dashed = line.get("stroke-dasharray", "none") != "none"
        if flags and close(float(line.get("stroke-opacity", 1)), 0.45):
            assert dashed and close(float(line.get("stroke-width", 1)), 0.5)
            weak = True
        else:
            assert not dashed, "Dashed measurement in SVG."
    assert weak == bool(flags), "Missing flagged segment in SVG."


def check_continuous_pdf(path):
    # Qt also paints strokes as filled outlines. A dashed trace contains separate
    # closed subpaths even when the PDF graphics state's dash array is empty.
    assert path["dashes"] in (None, "", "[] 0"), "Dashed measurement in PDF."
    if path["type"] == "f":
        assert all(a[-1] == b[1] for a, b in pairwise(path["items"])), (
            "Broken measurement outline in PDF."
        )


def measure(path, colors, *, statistics=False, box=False, require_points=False, labels=(), flags=0):
    svg = path.suffix == ".svg"
    if svg:
        root = ET.parse(path).getroot()
        audit(root)
        assert not root.findall(".//{*}image")
        assert not any(
            n.get("visibility") == "hidden" or n.get("display") == "none" for n in root.iter()
        )
        if not statistics:
            check_solid_svg(root, colors, flags=flags)
    with pymupdf.open(path) as doc:
        assert len(doc) == 1
        page = doc[0]
        assert not page.get_images(full=True)
        paths = geometry(page)
        frame = bounds(paths)
        size = [round(v * MM, 3) for v in (page.rect.width, page.rect.height)]
        plot = [round(v * MM, 3) for v in (frame.width, frame.height)]
        pens = {round(p["width"], 3) for p in paths if p["color"]}
        counts = Counter()
        bars = []
        palette = set(colors)
        shapes = []
        for p in paths:
            r = p["rect"]
            ink = rgb(p["color"] or p["fill"])
            if (
                statistics
                and p["color"]
                and r.width > 7
                and r.height > 1
                and close(p["width"], 0.75)
            ):
                if len(p["items"]) == 13:
                    bars.append(round((r.width + p["width"]) * MM, 3))
                if (
                    len(p["items"]) == 13
                    or p["items"][0][0] in {"re", "qu"}
                    or (box and len(p["items"]) == 4)
                ):
                    shapes.append((r.x0, ink))
            if not statistics and ink in palette and len(p["items"]) >= 10 and r.width > 15:
                # Qt can lower a stroked curve to a filled outline. The final
                # square cap crosses the true full thickness of that outline.
                width = p["width"]
                if p["type"] == "f":
                    kind, a, b = p["items"][-2]
                    assert kind == "l"
                    width = dist(a, b)
                if flags and close(p["stroke_opacity"] or p["fill_opacity"], 0.45):
                    assert close(width, 0.5)
                    continue
                if not svg:
                    check_continuous_pdf(p)
                assert close(width, 1), (path, ink, width)
                pens.add(round(width, 3))
                counts[ink] += 1
        if statistics:
            assert [c for _, c in sorted(shapes)] == colors, (path, shapes, colors)
            if not box:
                assert len(bars) == len(colors) and all(4.5 <= v <= 7.5 for v in bars), bars
        else:
            assert palette <= counts.keys(), (path, counts, palette)
        if flags:
            if svg:
                faint = [p for p in paths if p["color"] and close(p["stroke_opacity"], 0.45)]
                assert sum(close(outer(p), 3.8) and close(p["width"], 0.5) for p in faint) == flags
                assert any(close(p["width"], 0.5) and p["rect"].width > 4 for p in faint)
            else:
                faint = [p for p in paths if p["fill"] and close(p["fill_opacity"], 0.45)]
                assert sum(close(outer(p), 3.8) for p in faint) == flags
                assert any(
                    len(p["items"]) > 10 and close(dist(*p["items"][-2][1:]), 0.5) for p in faint
                )
            pens.add(0.5)
        markers = Counter()
        image = (
            page.get_pixmap(matrix=pymupdf.Matrix(10, 10))
            if statistics and require_points
            else None
        )
        for p in dots(paths):
            ink = rgb(p["color"])
            expected = 2.4 if statistics else 3.8
            assert close(outer(p), expected), (path, outer(p), expected)
            assert ink in palette and p["stroke_opacity"] > 0
            if statistics:
                assert close(p["width"], 0.5)
                r = p["rect"]
                idx = int(((r.x0 + r.x1) / 2 - frame.x0) / frame.width * len(colors))
                assert 0 <= idx < len(colors) and ink == colors[idx]
                assert frame.contains(r) and (image is None or painted(image, r, ink) >= 20), (
                    path,
                    ink,
                    r,
                )
            markers[ink] += 1
        if require_points:
            assert palette <= markers.keys()
        for name in labels:
            (label,) = page.search_for(name)
            assert frame.contains(label)
        return dict(
            size_mm=size,
            plot_mm=plot,
            pens_pt=sorted(pens),
            bars_mm=bars,
            points=dict(markers),
            text=page.get_text(),
        )


def pair(folder, fig, colors, **criteria):
    results = []
    for ext in ("pdf", "svg"):
        result = measure(folder / (fig["name"] + "." + ext), colors, **criteria)
        results.append(result)
    for key in ("size_mm", "plot_mm", "bars_mm"):
        assert all(close(a, b) for a, b in zip(results[0][key], results[1][key], strict=True))
    return results
