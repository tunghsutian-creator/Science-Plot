"""Read final vector paths in points. IR estimates alone cannot certify a print."""

from math import dist, exp
import pymupdf
import pytest

from sciplot_core.current.figure import compile_plot
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence
from test_scientific_modules import make, series_styles, STYLES

MM = 25.4 / 72


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as worker:
        yield worker


def paint(renderer, tmp_path, fig):
    out = tmp_path / fig["name"]
    out.mkdir()
    render = renderer.paint(compile_plot(fig), out, False)
    qa = render["publication_qa"]
    for gaps in qa.get("legend_clearance", {}).values():
        assert gaps["axis_mm"] >= 1.8 and gaps["data_mm"] >= 1.5
    return pymupdf.open(render["pdf"])[0]


def phase(count=4):
    return "Sample,Modulus (Pa),Phase angle (°)\n" + "".join(
        f"{s},{10 ** (4 * i / count)},{88 - 12 * j - 39 / (1 + exp((0.5 - i / count) * 15))}\n"
        for j, s in enumerate(STYLES)
        for i in range(count)
    )


@pytest.mark.parametrize(
    "opts", [{}, {"line_width_pt": 1.0, "marker_diameter_pt": 4.8}, {"line_width_pt": 1.3}]
)
def test_native_key_paths(renderer, tmp_path, opts):
    _, (fig,) = make(
        tmp_path,
        {"p": phase()},
        [dict(name="A1", rule_id="van_gurp_palmen", table="p")],
    )
    from sciplot_core.study.adjust import style as apply_style

    for layer in fig["spec"]["views"][0]["layers"]:
        for key, value in opts.items():
            apply_style(layer, key, value, fig["spec"]["rendering_contract"])
    page = paint(renderer, tmp_path, fig)
    paths = page.get_drawings()
    (left,) = [
        d for d in paths if d["type"] == "s" and d["rect"].height > 80 and not d["rect"].width
    ]
    assert left["width"] == pytest.approx(0.75)
    weight = opts.get("line_width_pt", 1.0)
    (bottom,) = [
        d["rect"]
        for d in paths
        if d["type"] == "s" and d["rect"].width > 80 and not d["rect"].height
    ]
    for style in STYLES.values():
        rgb = tuple(v / 255 for v in bytes.fromhex(style["color"][1:]))
        group = [d for d in paths if d["fill"] == pytest.approx(rgb)]
        # Opaque circles use a combined path. Squares use a separate outline.
        glyphs = [
            d["rect"] + (-0.375, -0.375, 0.375, 0.375)
            for d in paths
            if d["color"] == pytest.approx(rgb)
            and d["width"] == pytest.approx(0.75)
            and 2.8 < d["rect"].width < 4.1
            and d["rect"].height > 2.8
        ]
        assert (
            len(glyphs) == 5 and max(g.width for g in glyphs) - min(g.width for g in glyphs) <= 0.15
        )
        assert glyphs[0].width == pytest.approx(opts.get("marker_diameter_pt", 3.8), abs=0.02)
        (key,) = [d["rect"] for d in group if 10 < d["rect"].width < 15]
        (curve,) = [d for d in group if d["rect"].width > 60]
        assert key.height == pytest.approx(weight, abs=0.01)
        assert any(
            item[0] == "l" and abs(dist(*item[1:]) - weight) < 0.005 for item in curve["items"]
        )
        axis = left["rect"]
        assert (
            min(key.x0 - axis.x0, bottom.x1 - key.x1, key.y0 - axis.y0, axis.y1 - key.y1) * MM
            - 0.375 * MM
            >= 1.8
        )
    assert "90" in page.get_text().splitlines()


@pytest.mark.parametrize("n", [25, 275])
def test_reversing_series_preserves_all_marker_indices(tmp_path, n):
    _, (fig,) = make(
        tmp_path,
        {"p": phase(n)},
        [dict(name="A1", rule_id="van_gurp_palmen", table="p")],
    )
    ir = compile_plot(fig)
    view = ir["views"][0]
    layers = view["layers"]

    def select(order, ir=ir, view=view):
        result = physical_marker_occurrence(ir, dict(view, layers=order))
        return [result.indices(layer["marks"][1]["id"]) for layer in view["layers"]]

    forward = select(layers)
    assert forward == select(layers[::-1])
    for chosen in forward:
        assert len(chosen) == 25 if n == 25 else 6 <= len(chosen) < n
        assert chosen[0] == 0 and chosen[-1] == n - 1


def test_strip_caps_and_boxes(renderer, tmp_path):
    fmt = "Sample,Condition,Statistic,Impact strength (kJ/m2)\n"
    vals = [("value", 10), ("value", 12), ("value", 14), ("mean", 12), ("sd", 2)]
    rows = fmt + "".join(
        f"{s},{c},{k},{v}\n" for s in STYLES for c in ("dry", "wet") for k, v in vals
    )
    raw = "Sample,Statistic,Impact strength (kJ/m2)\n" + "".join(
        f"{s},{k},{v}\n"
        for s in STYLES
        for k, v in [
            *(("value", v) for v in (4, 6, 8, 10, 12)),
            ("mean", 8),
            ("whisker_low", 4),
            ("q1", 6),
            ("median", 8),
            ("q3", 10),
            ("whisker_high", 12),
        ]
    )
    base = dict(rule_id="impact_metric", table="p", conditions=["dry", "wet"])
    _, (bar, box, trend) = make(
        tmp_path,
        {"p": rows, "q": raw},
        [
            dict(base, name="A1", marks="bar"),
            dict(name="A2", rule_id="impact_metric", table="q"),
            dict(
                base,
                name="A3",
                marks="point",
                connect=True,
                mean_marker=False,
                show_values=True,
            ),
        ],
        series_styles(),
    )
    page = paint(renderer, tmp_path, bar)
    paths = page.get_drawings()
    strips = [
        d["rect"] for d in paths if d["type"] == "f" and abs(d["rect"].height * MM - 1.8) < 0.01
    ]
    assert len(strips) == 4
    caps = [d for d in paths if d["type"] == "s" and abs(d["rect"].width - 4) < 0.05]
    assert len(caps) == 8 and all(abs(d["width"] - 0.75) < 0.01 for d in caps)
    (axis,) = [
        d["rect"]
        for d in paths
        if d["type"] == "s" and not d["rect"].width and d["rect"].height > 80
    ]
    labels = [pymupdf.Rect(w[:4]) for w in page.get_text("words") if w[4] in ("dry", "wet")]
    assert len(labels) == 2
    assert (min(r.x0 for r in strips) - axis.x0 - 0.375) * MM >= 1.8
    assert (
        min(d["rect"].y0 for d in caps) - 0.375 - max(r.y1 for r in strips + labels)
    ) * MM >= 1.5
    paths = paint(renderer, tmp_path, box).get_drawings()
    outlines = [
        d for d in paths if d["type"] == "s" and 10 < d["rect"].width < 35 and d["rect"].height > 2
    ]
    assert len(outlines) == 2 and all(
        (d["rect"].width + d["width"]) * MM <= 6.501 for d in outlines
    )
    assert (
        len(
            [
                d
                for d in paths
                if abs(d["rect"].width + (d["width"] or 0) - 2.4) < 0.01 and d["type"] == "fs"
            ]
        )
        == 10
    )
    paths = paint(renderer, tmp_path, trend).get_drawings()
    assert sum(d["type"] == "s" and abs(d["width"] - 1.0) < 0.01 for d in paths) >= 2
    assert not any(abs(d["rect"].width - 4.8) < 0.01 for d in paths)


def test_horizontal_profile_grid(renderer, tmp_path):
    rows = "Sample,Thickness position (mm),S (decades/mm)\n" + "".join(
        f"{s},{x},{j + 1}\n" for s in STYLES for j, x in enumerate((-2, -1.8, -0.3, 0))
    )
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="A1",
                rule_id="slope_map",
                table="p",
                facet="horizontal",
                panel_size="180x55",
            )
        ],
    )
    page = paint(renderer, tmp_path, fig)
    assert page.rect.width * MM == pytest.approx(180, abs=0.01)
    assert page.get_text().splitlines().count("Thickness position (mm)") == 2
    (grid,) = compile_plot(fig)["scalar_grids"].values()
    assert grid["x_values"] == [-2, -1.8, -0.3, 0]


def horizontal_profiles(root, count=4, size="180x55", steps=40):
    """Unordered rows, independent position spans and a real negative endpoint."""
    names = ["R1", "R11", "Poly", "S4", "S5"][:count]
    rows = {}
    for i, name in enumerate(names):
        start = -1.72 if count == 4 else -1.82 + i * 0.06
        for j in range(steps + i % 2 + 1):
            t = j / (steps + i % 2)
            rows[name, round(start * (1 - t), 8)] = round(-0.437 + (44 - i) * t, 8)
    path = root / "field.csv"
    path.write_text(
        "Thickness position (mm),Sample,S (decades/mm)\n"
        + "".join(f"{x},{name},{z}\n" for (name, x), z in reversed(rows.items()))
    )
    paper = dict(tables=dict(data=dict(layout="records", source=str(path))))
    req = dict(
        name="Field",
        table="data",
        rule_id="slope_map",
        samples=names,
        x=0,
        y=1,
        z=2,
        facet="horizontal",
        limits=dict(x=[-2, 0]),
        color_range=[-0.438012345, 46],
        panel_size=size,
    )
    return paper, req, rows


def check_print_ramp(pdf, svg, gradient, pix):
    from pypdf import PdfReader

    page = PdfReader(pdf, strict=True).pages[0]
    (pattern,) = page["/Resources"]["/Pattern"].values()
    shade = pattern.get_object()["/Shading"]
    fn = shade["/Function"]
    samples = [bytes.fromhex(stop.get("stop-color")[1:]) for stop in gradient]
    assert shade["/ShadingType"] == 2 and fn["/FunctionType"] == 0
    assert fn["/Size"] == [len(samples)] and fn.get_data() == b"".join(samples)
    assert fn["/Encode"] == [-0.5, len(samples) - 0.5]
    assert b"/Pattern cs" in page.get_contents().get_data()
    # Independent of the PDF function, measure actual ink at SVG stop positions.
    bar = svg.find(f".//{{*}}rect[@fill='url(#{gradient.get('id')})']")
    x, y, width, height = (float(bar.get(k)) for k in ("x", "y", "width", "height"))
    assert height * MM == pytest.approx(31, abs=0.1)
    for i in range(9, len(samples) - 9, 13):
        t = float(gradient[i].get("offset"))
        rgb = pix.pixel(int((x + width / 2) * 10), int((y + t * height) * 10))
        assert max(abs(a - b) for a, b in zip(rgb, samples[i], strict=True)) <= 5


@pytest.mark.parametrize("count", [3, 4, 5])
def test_profile_ink_and_source_keys(tmp_path, renderer, count):
    from xml.etree import ElementTree as ET
    from openpyxl import load_workbook
    from sciplot_core.current import project, service, public_data, workbook, observations
    from sciplot_core.study import panel_points, statistical_report

    config, req, expected = horizontal_profiles(tmp_path, count)
    (fig,), _, _ = service.assemble(project.new(), dict(paper=config), [req])
    ir = compile_plot(fig)
    result = renderer.paint(ir, tmp_path, False, svg={})
    page = pymupdf.open(result["pdf"])[0]
    svg = ET.parse(tmp_path / "figure.svg")
    assert (page.rect.width * MM, page.rect.height * MM) == pytest.approx((180, 55), abs=0.01)
    assert not page.get_images() and not svg.findall(".//{*}image")
    (gradient,) = svg.findall(".//{*}linearGradient")
    assert svg.find(".//{*}g[@data-facet='horizontal']") is not None
    assert list(gradient)[-1].get("stop-color") == "#440154"
    assert next(iter(ir["scalar_grids"].values()))["color_range"] == [-0.438012345, 46]
    assert page.get_text().count("Thickness position (mm)") == count
    # Inspect the actual PDF's painted cross section, including native clipping.
    dpi = 720
    pix = page.get_pixmap(dpi=dpi)
    check_print_ramp(result["pdf"], svg, gradient, pix)

    def spans(horizontal):
        on = False
        out = []
        for i in range(pix.width if horizontal else pix.height):
            x, y = (i, round(25 * dpi / 25.4)) if horizontal else (round(30 * dpi / 25.4), i)
            colored = max(pix.pixel(x, y)) - min(pix.pixel(x, y)) > 20
            if colored != on:
                out.append(i * 25.4 / dpi)
                on = colored
        return list(zip(out[::2], out[1::2], strict=True))

    scale, *bands = spans(True)
    assert len(bands) == count and scale[1] < 13
    top, bottom = spans(False)[0]
    # The bottom axis covers half a stroke of the nominal field.
    axes = sorted(
        (d["rect"].x0 * MM, d["rect"].x1 * MM, d["rect"].y0 * MM, d["width"] * MM)
        for d in page.get_drawings()
        if d["type"] == "s" and d["rect"].height < 0.001 and d["rect"].width * MM > 20
    )
    assert len(axes) == count
    assert (top, bottom) == pytest.approx((9.6, 44 - axes[0][3] / 2), abs=0.06)
    width = (180 - 13 - 4.48 - 4.32 * (count - 1)) / count
    hits = panel_points.snapshot(fig)["layers"][0]["points"]
    assert len(hits) == len(expected)
    assert {(p["y"], p["x"]): p["z"] for p in hits} == expected
    for i, (ink_left, ink_right) in enumerate(bands):
        sid = req["samples"][i]
        left = 13 + i * (width + 4.32)
        assert axes[i][:3] == pytest.approx((left, left + width, 44), abs=0.01)
        start = min(x for s, x in expected if s == sid)
        assert (ink_left, ink_right) == pytest.approx(
            (left + width * (1 + start / 2), left + width), abs=0.1
        )
        marks = [p for p in hits if p["y"] == sid]
        assert min(p["bounds"][0] for p in marks) == pytest.approx(ink_left, abs=0.1)
        assert max(p["bounds"][2] for p in marks) == pytest.approx(ink_right, abs=0.1)
        if count == 4:
            assert (
                ink_right - ink_left >= 30 and 0.9 < (ink_right - ink_left) / (bottom - top) < 1.1
            )
            if i:
                assert ink_left - bands[i - 1][1] < 10 and left - bands[i - 1][1] < 5
    path = tmp_path / "observations.xlsx"
    workbook.write(path, dict(Field=public_data.sheet(fig)))
    names, headings, *rows = list(load_workbook(path).active.values)
    assert headings == ("Thickness position (mm)", "S (decades mm⁻¹)") * count
    assert list(names[::2]) == req["samples"]
    actual = [
        ((names[i], row[i]), row[i + 1])
        for row in rows
        for i in range(0, len(names), 2)
        if row[i] is not None
    ]
    assert len(actual) == len(expected) and dict(actual) == expected
    trace = list(observations.trace_graph_rows(fig))[1:]
    assert all(r[9] is None for r in trace) and {(r[1], r[7]): r[13] for r in trace} == expected
    report = statistical_report.audit_panel(fig, "Fig 1a", [])
    assert not report.sizes and "Confirm independent n" in report.pending[0]
