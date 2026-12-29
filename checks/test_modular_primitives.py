"""Measure managed vector output. All input tables are local, disposable fixtures."""

from xml.etree import ElementTree as ET

import pytest
import pymupdf

from sciplot_core.current import figure, project, publication, linked, service
from sciplot_core.current.panel import candidate_widths, canvas_dimensions
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.study import composer, plate_labels, plates
from test_scientific_modules import make

MM = 25.4 / 72


@pytest.fixture(scope="module")
def worker():
    with Renderer() as renderer:
        yield renderer


def bars(root, values=(4, 9, 22, 40), size="90x55", **extra):
    src = root / "table.csv"
    src.write_text(
        "Sample,Value\n" + "".join(f"{s},{v}\n" for s, v in zip("ABCD", values, strict=True))
    )
    return figure.build(
        dict(
            name="Bars",
            rule_id="tensile_strength",
            x=0,
            y=1,
            source=str(src),
            panel_size=size,
            **extra,
        ),
        project.new(),
        {},
    )


def paint(worker, folder, fig):
    folder.mkdir()
    report = publication.render(fig, folder, False, worker, svg=True)
    assert report["publication_qa"] == report["scientific_audit"] == "passed"
    return (folder / "figure.pdf").read_bytes(), (folder / "figure.svg").read_bytes()


def test_canvas_rules():
    contract = writer_binding()
    assert candidate_widths(contract, 61) == [90, 120, 150, 180]
    assert candidate_widths(contract, 121) == [150, 180]
    assert canvas_dimensions("89.375×54.75", contract) == (89.375, 54.75)
    for bad in (None, True, "0x55", "-4x8", "inf x 2", dict(width_mm=1, height_mm=float("nan"))):
        with pytest.raises(ValueError):
            canvas_dimensions(bad, contract)


@pytest.mark.parametrize(
    "w,h,col,span,tracks",
    [
        (90, 55, 3, 3, {}),
        (150, 55, 1, 5, {}),
        (89.375, 54.75, 1, 1, dict(columns_mm=[33.125, 89.375, 48.75], rows_mm=[54.75])),
    ],
)
def test_plate_native_size(tmp_path, worker, w, h, col, span, tracks):
    fig = bars(tmp_path, size={"width_mm": w, "height_mm": h})
    doc = project.new()
    doc["figures"].append(fig)
    file = tmp_path / "Paper.sciplot"
    generation = project.save(file, doc)
    doc, check = project.read(file)
    assert generation == check
    assert figure.compile_plot(fig) == figure.compile_plot(doc["figures"][0])
    grid = [dict(id="Fig1", panels=["Bars"], title="Plate")]
    cells = [dict(kind="panel", panel="Bars", row=0, col=col)]
    if tracks:
        with pytest.raises(ValueError, match="exact slot"):
            composer.compose(grid, "Fig1", cells, doc)
    composer.compose(grid, "Fig1", cells, doc, tracks=tracks)
    expected_tracks = tracks or dict(columns_mm=[30] * 6, rows_mm=[55] * 3, auto_rows=True)
    assert grid[0]["tracks"] == expected_tracks
    composer.validate(grid, doc)
    items = plates.planned(grid)["1"]
    cell = next(c for _, c in items if c["kind"] == "panel")
    assert cell["col_span"] == span
    slot = [n * MM for n in plates.rectangle(cell)]
    x = 33.125 if tracks else col * 30
    assert slot == pytest.approx([x, 0, w, h])
    pdf, svg = paint(worker, tmp_path / "native", fig)
    label = plate_labels.style(doc)
    output = plates.pdf(items, {"Bars": pdf}, label)
    xml = ET.fromstring(plates.svg(items, {"Bars": svg}, label))
    expected = 171.25 if tracks else 180
    assert float(xml.get("width").removesuffix("mm")) == expected
    assert not xml.findall(".//{*}svg")
    art = xml.find("./{*}g[@data-panel='Bars']")
    assert art.get("transform") == f"translate({x / MM:.6f},0.000000)"
    paper = art.find(".//{*}g[@data-target='panel']/{*}rect")
    assert [float(paper.get(k)) * MM for k in ("width", "height")] == pytest.approx(
        [w, h], abs=1e-5
    )
    with (
        pymupdf.open(stream=output, filetype="pdf") as sheet,
        pymupdf.open(stream=pdf, filetype="pdf") as panel,
    ):

        def readout(page):
            edges = [s for s in page.get_drawings() if s["type"] == "s" and len(s["items"]) == 13]
            assert len(edges) == 4
            assert all(d["width"] == pytest.approx(0.75, abs=0.001) for d in edges)
            assert all(
                (d["rect"].width + d["width"]) * MM
                == pytest.approx(min((w - 18.5) / 10, 8.5), abs=0.001)
                for d in edges
            )
            fonts = {
                round(s["size"], 2)
                for block in page.get_text("dict")["blocks"]
                for line in block.get("lines", [])
                for s in line["spans"]
            }
            assert 7 in fonts
            return min(s["rect"].x0 for s in edges) * MM

        assert readout(sheet[0]) - readout(panel[0]) == pytest.approx(x, abs=0.001)
        for page, width in ((panel[0], w), (sheet[0], expected)):
            assert [page.rect.width * MM, page.rect.height * MM] == pytest.approx(
                [width, h], abs=0.0001
            )
        print("plate", w, h, "mm", slot, "page", sheet[0].rect.width * MM, "mm", "0.75pt 7pt")


def test_open_bar_and_shortest(tmp_path, worker):
    fig = bars(tmp_path, (0.1, 3, 22, 100))
    ir = figure.compile_plot(fig)
    _, y, _, h = ir["layout"]["panels"][0]["plot_mm"]
    base = y + h
    pdf, svg = paint(worker, tmp_path / "tiny", fig)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        paths = doc[0].get_drawings()
        edges = [p for p in paths if p["type"] == "s" and len(p["items"]) == 13]
        assert len(edges) == 3
        for edge in edges:
            assert not edge["closePath"]
            assert edge["rect"].y1 * MM == pytest.approx(base, abs=0.001)
            assert all(
                not (abs(a.y * MM - base) < 0.001 and abs(b.y * MM - base) < 0.001)
                for _, a, b in edge["items"]
            )
        (tiny,) = [
            p
            for p in paths
            if p["type"] == "f"
            and 0 < p["rect"].height * MM < 0.1
            and p["rect"].width * MM == pytest.approx(7.15, abs=0.001)
        ]
        height = tiny["rect"].height * MM
        assert height == pytest.approx(0.1 * h / ir["scales"][1]["domain"][1], abs=0.0001)
        print("shortest", height, "mm, baseline", base, "mm, PDF open", len(edges))
    xml = ET.fromstring(svg)
    contours = xml.findall(".//{*}polyline[@stroke='#696969']")
    assert len(contours) == 3
    for line in contours:
        pts = [tuple(map(float, s.split(","))) for s in line.get("points").split()]
        assert len(pts) == 14 and pts[0][0] != pts[-1][0]
        assert [p[1] * MM for p in (pts[0], pts[-1])] == pytest.approx([base, base], abs=0.005)
        assert all(p[1] * MM < base - 0.01 for p in pts[1:-1])
    assert len(xml.findall(".//{*}path[@fill='#696969'][@stroke='none']")) == 1


@pytest.mark.parametrize("kind", ["negative", "hidden", "floating", "no_frame"])
def test_free_baseline(tmp_path, worker, kind):
    options = {
        "hidden": dict(axis_layout={"x": dict(visible=False)}),
        "no_frame": dict(container=dict(frame_sides={"bottom": False})),
    }.get(kind, {})
    fig = bars(tmp_path, (-23, 7, 22, 32) if kind == "negative" else (4, 9, 22, 40), **options)
    if kind == "floating":
        fig["spec"]["views"][0]["layers"][0]["marks"][0]["baseline"] = 2
        figure.fit(fig)
    ir = figure.compile_plot(fig)
    assert ir["views"][0]["layers"][0]["marks"][0]["style"]["baseline_border_visible"]
    pdf, svg = paint(worker, tmp_path / kind, fig)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        bodies = [p for p in doc[0].get_drawings() if p["type"] == "fs" and len(p["items"]) == 14]
        assert len(bodies) == 4
        if kind == "negative":
            low = min(bodies, key=lambda p: p["rect"].x0)
            assert low["rect"].y0 > max(p["rect"].y1 for p in bodies if p is not low)
        print(kind, len(bodies), "closed PDF contours")
    assert len(ET.fromstring(svg).findall(".//{*}path[@fill='#b7b7b7'][@stroke='#696969']")) == 4


def test_stack_seam(tmp_path, worker):
    rows = "Sample,Component,Crystal mass fraction (%)\nA,U,20\nA,V,30\nB,U,20\nB,V,25\n"
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="Stack",
                rule_id="crystal_mass_fraction",
                table="p",
                components=["V", "U"],
                panel_size="90x55",
            )
        ],
    )
    pdf, svg = paint(worker, tmp_path / "stack", fig)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        paths = doc[0].get_drawings()
        tops = [s for s in paths if s["type"] == "fs" and len(s["items"]) == 14]
        sides = [
            s
            for s in paths
            if s["type"] == "s"
            and s["color"] in {t["color"] for t in tops}
            and abs(s["width"] - 0.75) < 0.001
            and not s["rect"].width
            and s["rect"].height > 10
        ]
        assert len(tops) == 2 and len(sides) == 4
        assert all(
            sum(
                abs(side["rect"].y0 - top["rect"].y1) < 0.001
                and top["rect"].x0 - 0.01 <= side["rect"].x0 <= top["rect"].x1 + 0.01
                for side in sides
            )
            == 2
            for top in tops
        )
        assert not any(
            s["type"] == "s"
            and s["color"] in {t["color"] for t in tops}
            and abs(s["width"] - 0.75) < 0.001
            and s["rect"].height == 0
            and 5 < s["rect"].width < 10
            for s in paths
        )
        print("stack", len(tops), "seams", len(sides), "sides")
    assert len(ET.fromstring(svg).findall(".//{*}polyline[@stroke-width='0.75']")) == 4


def test_multiline_and_independent_visibility(tmp_path, worker):
    fig = bars(
        tmp_path,
        axis_layout={
            "y": {"label_lines": ["Tensile strength", "(MPa)"]},
            "x": dict(ticks_visible=False, tick_labels_visible=False, label_visible=False),
        },
        container={"background": "transparent", "frame_sides": {"right": True}},
    )
    ir = figure.compile_plot(fig)
    nodes = drawing_plan(ir)
    (graph,) = [n for n in nodes if n["type"] == "graph"]
    assert graph["settings"]["Background/hide"] and graph["settings"]["Border/hide"]
    pdf, svg = paint(worker, tmp_path / "multi", fig)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        text = doc[0].get_text().splitlines()
        assert "Tensile strength" in text and "(MPa)" in text
        assert not set(text) & set("ABCD") and "Sample" not in text
    assert "Sample" not in svg.decode()
    with pytest.raises(ValueError, match="reconstruct"):
        bars(tmp_path, axis_layout={"y": {"label_lines": ["Tensile strength", "(GPa)"]}})


def test_contrast_sources_and_explicit_ink(tmp_path):
    from test_ink_geometry import bars as grouped

    file, fig, _, _ = grouped(tmp_path, dark=True)
    doc, _ = project.read(file)
    report = linked.preflight(doc)["color_review"][fig["name"]]
    assert {"low_errorbar_contrast", "local_errorbar_reversal"} <= {
        w["code"] for w in report["warnings"]
    }
    sources = {v["source"] for c in report["colors"] for v in c["channels"].values()}
    assert {"paper.samples.appearance.bar_fill", "paper.samples.conditions"} <= sources
    target = figure.summary(fig)["series"][1]["target_id"]
    service.edit_target(
        doc["figures"][0], dict(target_id=target, property="style.errorbar.color", value="#202020")
    )
    after = linked.preflight(doc)["color_review"][fig["name"]]
    assert any(w["code"] == "low_errorbar_contrast" for w in after["warnings"])
    overridden = next(
        c["mark_id"]
        for c in after["colors"]
        if c["channels"].get("line_color", {}).get("color") == "#202020"
    )
    assert not any(
        w["mark_id"] == overridden and w["code"] == "local_errorbar_reversal"
        for w in after["warnings"]
    )
    assert any(
        w["mark_id"] == overridden and w["code"] == "low_errorbar_contrast"
        for w in after["warnings"]
    )
    assert any(
        ch["source"] == "mark override" and ch["color"] == "#202020"
        for c in after["colors"]
        for ch in c["channels"].values()
    )


def test_measured_regions_keep_overlapping_view_names_distinct():
    from sciplot_core.plot_layout.publication import text_bounds_mm

    items = [
        dict(view_id=vid, semantic_id="axis:main:x", bounds_mm=box)
        for vid, box in (("main", [3, 2, 1, 1]), ("child", [90, 0, 2, 2]), ("main", [1, 0, 2, 1]))
    ]
    assert text_bounds_mm(items) == {
        "main": {"axis:main:x": [1, 0, 3, 3]},
        "child": {"axis:main:x": [90, 0, 2, 2]},
    }
