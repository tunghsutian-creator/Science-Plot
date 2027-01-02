"""End-to-end 3.4.1 contract checks using independent native plots."""

from copy import deepcopy
from math import sin, pi, dist

import pymupdf
import pytest

from sciplot_core.current import project, service, figure
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_grammar.domain_values import numeric_axis
from sciplot_core.policy.visual_identity import FIELD_PALETTES
from test_scientific_modules import make, STYLES, series_styles
from test_style_unification import paint, MM
from test_visual_fixes import stats


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as worker:
        yield worker


def bars(root, *, dark=False, **opts):
    styles = series_styles()
    styles["A"]["conditions"]["wet"] = "#222222"
    if dark:
        styles["A"]["appearance"] = dict(bar_fill="#222222")
    panel = dict(
        name="Groups",
        rule_id="impact_metric",
        table="p",
        conditions=["dry", "wet"],
        marks="bar",
        **opts,
    )
    file, (fig,) = make(root, {"p": stats()}, [panel], styles)
    return file, fig, styles, panel


@pytest.mark.parametrize("kind", ["group", "single", "stack"])
def test_bar_width_survives_repeated_replay(tmp_path, renderer, kind):
    if kind in {"single", "stack"}:
        panel = dict(
            name="Bars",
            rule_id="crystal_mass_fraction",
            table="p",
            bar_panel_fraction=0.055,
        )
        rows = "Sample,Crystal mass fraction (%)\nA,24\nB,36\n"
        if kind == "stack":
            rows = "Sample,Component,Crystal mass fraction (%)\nA,U,20\nA,V,30\nB,U,20\nB,V,25\n"
            panel.update(components=["V", "U"])
        styles = STYLES
        file, (fig,) = make(tmp_path, {"p": rows}, [panel], styles)
    else:
        file, fig, styles, panel = bars(tmp_path, bar_panel_fraction=0.055)
    del panel["bar_panel_fraction"]
    for i in range(3):
        run = tmp_path / str(i)
        run.mkdir()
        drawings = paint(renderer, run, fig).get_drawings()
        widths = [
            (d["rect"].width + d["width"]) * MM
            for d in drawings
            if d["type"] == ("fs" if kind == "stack" else "s")
            and len(d["items"]) >= 12
            and d["rect"].height > 15
        ]
        assert widths == pytest.approx([0.055 * 41.5] * (4 if kind == "group" else 2), abs=0.0001)
        fig = project.unpack(project.pack(project.read(file)[0])[0])[0]["figures"][0]


def test_dark_cap_native_geometry_and_user_override(tmp_path, renderer):
    file, fig, _, _ = bars(tmp_path, dark=True)
    series = figure.summary(fig)["series"][1]
    page = paint(renderer, tmp_path, fig)
    drawings = page.get_drawings()
    dark = (34 / 255,) * 3
    fills = [
        d["rect"]
        for d in drawings
        if d["type"] == "f"
        and d["fill"] == pytest.approx(dark, abs=0.001)
        and d["rect"].height > 15
    ]
    assert len(fills) == 2
    bar = max(fills, key=lambda rect: rect.x0)
    cx = (bar.x0 + bar.x1) / 2
    caps = [
        d["rect"].y0
        for d in drawings
        if d["type"] == "s"
        and abs(d["width"] - 0.75) < 0.001
        and abs(d["rect"].width - 4) < 0.001
        and abs(d["rect"].x0 + 2 - cx) < 0.01
    ]
    assert len(caps) == 2 and sum(caps) / 2 == pytest.approx(bar.y0 - 0.375, abs=0.001)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(16, 16))

    def pixel(dx, y):
        return pix.pixel(round(16 * (cx + dx)), round(16 * y))

    assert pixel(1, max(caps)) == (255, 255, 255)
    assert pixel(2.5, max(caps)) == pixel(1, min(caps)) == (34, 34, 34)
    plan = service.intent(
        file,
        dict(
            mode="plan",
            plot_id=fig["plot_id"],
            target_id=series["target_id"],
            property="style.errorbar.color",
            value="#202020",
        ),
    )
    service.intent(file, plan["apply_request"])
    new = project.read(file)[0]["figures"][0]
    mark = figure.summary(new)["series"][1]["marks"][1]
    assert "auto_contrast" not in mark and mark["style"]["line_color"] == "#202020"
    out = tmp_path / "explicit"
    out.mkdir()
    qa = renderer.paint(figure.compile_plot(new), out, False)["publication_qa"]
    assert any(item["code"] == "low_errorbar_contrast" for item in qa["soft"])


@pytest.mark.parametrize("v", [-0.1, 0.1, 0])
def test_bar_ink_below_pen_width(tmp_path, renderer, v):
    src = tmp_path / "test.csv"
    src.write_text(f"Sample,Strength\nA,{v}\nB,100\n")
    file = tmp_path / "bars.sciplot"
    rec = service.create(
        dict(
            source=str(src),
            x=0,
            y=1,
            rule_id="flexural_strength",
            project_file=file,
            min_width_mm=120,
            bar_panel_fraction=0.08,
        )
    )
    mark = rec["series"][0]["marks"][0]
    assert mark["rendered_width_mm"] == pytest.approx(2.7)
    assert mark["width_limit"] == "bar.max_width_mm" and mark["width_data"] == 0.16
    fig = project.read(file)[0]["figures"][0]
    lo, hi = fig["spec"]["scales"][1]["domain"]
    rec = renderer.paint(figure.compile_plot(fig), tmp_path, False)
    page = pymupdf.open(rec["pdf"])[0]
    assert any(w["code"] == "sub_stroke_bar" for w in rec["publication_qa"]["soft"]) == bool(v)
    small = [
        d["rect"].height * MM
        for d in page.get_drawings()
        if d["type"] == "f" and d["rect"].width * MM == pytest.approx(2.7, abs=0.001)
    ]
    assert small == pytest.approx([abs(v) * 38.5 / (hi - lo)] if v else [], abs=0.0001)


def test_borderless_and_empty_stack_keep_free_end(tmp_path, renderer):
    rows = "Sample,Component,Crystal mass fraction (%)\nA,U,0\nA,V,30\nB,U,20\nB,V,25\n"
    _, (stack,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="Stack",
                rule_id="crystal_mass_fraction",
                table="p",
                components=["V", "U"],
            )
        ],
    )
    page = paint(renderer, tmp_path, stack)
    assert sum(d["type"] in ("fs", "f") and len(d["items"]) == 14 for d in page.get_drawings()) == 2
    (tmp_path / "borderless").mkdir()
    file, fig, _, _ = bars(tmp_path / "borderless")
    plan = service.intent(
        file,
        dict(
            mode="plan",
            plot_id=fig["plot_id"],
            target_id=figure.summary(fig)["series"][0]["target_id"],
            property="style.bar.border_width_pt",
            value=0,
        ),
    )
    service.intent(file, plan["apply_request"])
    page = paint(renderer, tmp_path, project.read(file)[0]["figures"][0])
    assert any(d["type"] == "f" and len(d["items"]) == 14 for d in page.get_drawings())


@pytest.mark.parametrize("origin", [1e10, 1e12, 1e13])
def test_large_origin_preserves_physical_insets(origin):
    (lo, hi), _ = numeric_axis(
        [origin, origin + 1],
        dimension="y",
        transform="linear",
        physical=(38.5, 3.5, 3.5),
    )
    assert min(origin - lo, hi - origin - 1) * 38.5 / (hi - lo) >= 3.49


def test_local_phase_and_invalid_ticks(tmp_path):
    heights = []
    for shift in (0, 1, 50):
        rows = "Sample,Modulus (Pa),Phase angle (°)\n" + "".join(
            f"{s},{x},{v + shift}\n"
            for s in STYLES
            for x, v in zip([1, 2, 5, 10], [29.5, 29.4, 29.28, 29], strict=True)
        )
        (tmp_path / str(shift)).mkdir()
        file, (fig,) = make(
            tmp_path / str(shift),
            {"p": rows},
            [dict(name="Sweep", rule_id="van_gurp_palmen", table="p")],
        )
        ir = figure.compile_plot(fig)
        lo, hi = ir["scales"][1]["domain"]
        heights.append(0.5 * 38.5 / (hi - lo))
        assert ir["views"][0]["axes"][0]["ticks"] == [1, 2, 5, 10]
    assert min(heights) > 30 and max(heights) - min(heights) < 0.01
    before = file.read_bytes()
    with pytest.raises(ValueError, match="nonempty"):
        service.intent(
            file,
            dict(
                mode="plan",
                plot_id=fig["plot_id"],
                target_id="axis:main:x",
                property="ticks",
                value=[],
            ),
        )
    assert file.read_bytes() == before


@pytest.mark.parametrize("cycles", [0, 3, 7, 14])
def test_visible_rule_and_bounded_key_retry(tmp_path, renderer, cycles):
    data = (
        [[(x, 10 * sin(x / 200 * pi * cycles + j * pi / 2)) for x in range(201)] for j in range(2)]
        if cycles
        else [[(0, 0), (5, 10), (10, 8)], [(0, 0), (5, 7), (10, 7)]]
    )
    rows = "Sample,Strain (%),Flexural stress (MPa)\n" + "".join(
        f"{s},{x},{y}\n" for s, vals in zip(STYLES, data, strict=True) for x, y in vals
    )
    panel = dict(name="Curve", rule_id="flexural_curve", table="p", panel_size="60x55")
    if not cycles:
        panel.update(reference_lines=[dict(axis="y", value=0.75, line_style="solid")])
    _, (fig,) = make(tmp_path, {"p": rows}, [panel])
    ir = figure.compile_plot(fig)
    qa = renderer.paint(ir, tmp_path, False)["publication_qa"]
    assert not qa["hard"] and not qa["soft"]
    gap = qa["legend_clearance"]["view:main"]
    assert gap["data_mm"] >= 1.5 and gap["axis_mm"] >= 1.8
    if cycles == 3:
        assert ir["scales"][1]["domain"] == [-12.5, 12.5]
    if cycles >= 7:
        assert 12.5 < ir["scales"][1]["domain"][1] < 20
        panel.update(y_limits=[-12.5, 12.5])
        (tmp_path / "fixed").mkdir()
        _, (fixed,) = make(tmp_path / "fixed", {"p": rows}, [panel])
        assert figure.compile_plot(fixed)["scales"][1]["domain"] == [-12.5, 12.5]


def test_default_palette_replays_without_live_catalog(tmp_path, monkeypatch):
    rows = "Sample,Thickness position (mm),S (decades/mm)\n" + "".join(
        f"{s},{x},{x + 2}\n" for s in STYLES for x in [-2, -0.3, 0]
    )
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="Grid",
                rule_id="slope_map",
                table="p",
                facet="horizontal",
                panel_size="180x55",
            )
        ],
    )
    mark = fig["spec"]["views"][0]["layers"][0]["marks"][0]
    assert mark["field_palette"]["colors"][0] == "#440154"
    expected = figure.compile_plot(fig)["scalar_grids"]
    monkeypatch.setitem(FIELD_PALETTES, "viridis", tuple(reversed(FIELD_PALETTES["viridis"])))
    assert figure.compile_plot(fig)["scalar_grids"] == expected


@pytest.mark.parametrize("count", range(3, 9))
@pytest.mark.parametrize("size", ["60x55", "120x55"])
@pytest.mark.parametrize("key", [True, False])
def test_radar_fixed_frames(tmp_path, renderer, count, size, key):
    labels = ["Density", "Force", "Mass", "Depth", "Gauge", "Proof", "Weight", "Yield"][:count]
    units = ["g cm⁻³", "N", "g", "mm", "mm", "N", "g", "%"][:count]
    axes = [
        dict(name=k, unit=u, direction="higher_is_better", scale_min=0, scale_max=10)
        for k, u in zip(labels, units, strict=True)
    ]
    rows = (
        "Sample,"
        + ",".join(f"{k} ({u})" for k, u in zip(labels, units, strict=True))
        + "\n"
        + "".join(
            s + "," + ",".join(str((i + j) % 10) for i in range(count)) + "\n"
            for j, s in enumerate(STYLES, 1)
        )
    )
    styles = deepcopy(STYLES)
    styles["B"].update(role="reference", group="Literature", material="Ref")
    panel = dict(
        name="Radar",
        rule_id="performance_radar",
        table="p",
        panel_size=size,
        axes=axes,
        legend=key,
    )
    _, (fig,) = make(tmp_path, {"p": rows}, [panel], styles)
    page = paint(renderer, tmp_path, fig)
    assert all(page.rect.contains(block[:4]) for block in page.get_text("blocks"))
    radius = 14 if size == "60x55" else 17.25
    paths = page.get_drawings()
    rings = [
        d
        for d in paths
        if d["type"] == "s" and tuple(round(v * 255) for v in d["color"]) == (177, 182, 190)
    ]
    assert len(rings) == 4
    for j, ring in enumerate(sorted(rings, key=lambda d: d["rect"].width), 1):
        edge = 2 * radius * j / 4 * sin(pi / count)
        if ring["items"][0][0] == "qu":
            quad = ring["items"][0][1]
            vertices = [quad.ul, quad.ur, quad.lr, quad.ll]
        else:
            vertices = [item[1] for item in ring["items"]]
        assert len(vertices) == count
        for a, b in zip(vertices, vertices[1:] + vertices[:1], strict=True):
            assert dist(a, b) * MM == pytest.approx(edge, abs=0.01)


def test_space_separated_labels_do_not_expand_a_clear_frame(tmp_path):
    from sciplot_core.plot_grammar.current_view import resolve_current_view

    rows = "Sample,Strain (%),Flexural stress (MPa)\n" + "".join(
        f"{s},{x},{y}\n"
        for s in STYLES
        for x, y in ((0, 0), (1.15, 0), (1.25, 24), (1.38, 0), (1.50, 24), (2, 0))
    )
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [dict(name="Sweep", rule_id="flexural_curve", table="p", panel_size="60x55")],
    )
    spec = fig["spec"]
    for layer, label in zip(
        spec["views"][0]["layers"], ("120 °C / 20 s", "135 °C / 35 s"), strict=True
    ):
        layer["legend"]["label"] = label
    resolved = resolve_current_view(spec, fig["datasets"])
    assert resolved["scales"][1]["domain"] == spec["scales"][1]["domain"]


def test_profile_map_binds_sample_rows_position_and_color_units(tmp_path):
    rows = "Distance from mold wall (mm),Sample,S (decades/mm)\n" + "".join(
        f"{x},{s},{x + j}\n" for j, s in enumerate(STYLES) for x in [0, 0.25, 2]
    )
    panel = dict(
        name="Grid",
        rule_id="slope_map",
        table="p",
        x=0,
        y=1,
        z=2,
        x_label="Distance from mold wall (mm)",
        z_label="S (decades mm⁻¹)",
        panel_size="120x55",
    )
    _, (fig,) = make(tmp_path, {"p": rows}, [panel])
    (grid,) = figure.compile_plot(fig)["scalar_grids"].values()
    assert grid["z_label"] == "S (decades mm⁻¹)"
    for i, invalid in enumerate(["S (mm)", "Mass (decades mm⁻¹)"]):
        dest = tmp_path / str(i)
        dest.mkdir()
        with pytest.raises(ValueError, match="axis:z"):
            make(dest, {"p": rows}, [dict(panel, z_label=invalid)])


def sparse_radar(root, size):
    axes = [
        dict(
            name=name,
            unit=unit,
            scale_min=0,
            scale_max=100,
            direction="higher_is_better" if j else "lower_is_better",
        )
        for j, (name, unit) in enumerate(
            [("Mass", "g"), ("Depth", "mm"), ("Force", "N"), ("Stress", "MPa"), ("Work", "J")]
        )
    ]
    names = [f"{a['name']} ({a['unit']})" for a in axes]
    samples, rows, expected = {}, ["Sample," + ",".join(names)], {}
    for i, n in enumerate([5, 5, 3, 2, 2, 2, 2, 2, 3, 3, 2, 2]):
        sid = f"S{i}"
        samples[sid] = dict(color=f"#{0x103060 + i * 0x100703:06x}", marker="circle")
        if i >= 2:
            samples[sid].update(role="reference", group="Prior work")
        values = [""] * 5
        for k in range(n):
            j = (i + 2 * k) % 5
            values[j] = str(20 + i * 4 + j * 6)
            expected[sid, names[j]] = int(values[j])
        rows.append(",".join([sid, *values]))
    path = root / "axes.csv"
    path.write_text("\n".join(rows) + "\n")
    file = root / "radar.sciplot"
    service.create(
        dict(
            project_file=file,
            paper=dict(
                samples=samples,
                tables=dict(r=dict(source=str(path), layout="records", samples=list(samples))),
            ),
            figures=[
                dict(
                    name="Radar", table="r", rule_id="performance_radar", axes=axes, panel_size=size
                )
            ],
        )
    )
    return project.read(file)[0]["figures"][0], expected, names


@pytest.mark.parametrize(
    "size,cx,cy,radius", [("120x55", 28.8, 26.3, 17.25), ("180x170", 58.8, 83.8, 37.95)]
)
def test_sparse_radial_exports(tmp_path, renderer, size, cx, cy, radius):
    from math import cos, tau
    from xml.etree import ElementTree as ET
    from openpyxl import load_workbook
    from sciplot_core.current import public_data, workbook
    from sciplot_core.study.panel_points import snapshot

    fig, expected, names = sparse_radar(tmp_path, size)
    result = renderer.paint(figure.compile_plot(fig), tmp_path, False, svg={})
    page = pymupdf.open(result["pdf"])[0]
    svg = ET.parse(tmp_path / "figure.svg")
    assert not page.get_images() and not svg.findall(".//{*}image")
    assert svg.find(".//{*}g[@data-view-type='radar']").get("data-x-domain") is None
    assert (page.rect.width * MM, page.rect.height * MM) == pytest.approx(
        tuple(map(float, size.split("x"))), abs=0.01
    )
    # Physical predictions use the requested page and source values only.
    centers = {}
    for (sid, title), value in expected.items():
        j = names.index(title)
        theta = tau * j / 5
        length = radius * (value if j else 100 - value) / 100
        centers[sid, title] = ((cx - length * sin(theta)) / MM, (cy - length * cos(theta)) / MM)

    def consume(measured, wanted):
        points = list(wanted)
        for p in measured:
            q = min(points, key=lambda pos: dist(p, pos))
            assert dist(p, q) < 0.05
            points.remove(q)
        assert not points

    for layer in snapshot(fig)["layers"]:
        sid = layer["sample"]
        points = layer["points"]
        wanted = [pos for (s, _), pos in centers.items() if s == sid]
        assert all(
            p["row"] == int(sid[1:]) + 1
            and expected[sid, f"{p['axis']} ({p['unit']})"] == p["value"]
            for p in points
        )
        consume([(p["x_mm"] / MM, p["y_mm"] / MM) for p in points], wanted)
        group = svg.find(f".//{{*}}g[@data-target='layer:main:{sid}']")
        consume([tuple(map(float, p.attrib["transform"][10:-1].split(","))) for p in group], wanted)
    paths = page.get_drawings()
    contours = [d for d in paths if d["type"] == "fs" and len(d["items"]) == 5]
    assert len(contours) == 2
    for i in range(2):
        color = fig["sample_contract"][f"S{i}"]["color"]
        (path,) = [
            d
            for d in contours
            if "#" + "".join(f"{round(c * 255):02x}" for c in d["color"]) == color.lower()
        ]
        consume([item[1] for item in path["items"]], [centers[f"S{i}", name] for name in names])
    book = tmp_path / "observations.xlsx"
    workbook.write(book, dict(Radar=public_data.sheet(fig)))
    with book.open("rb") as f:
        rows = list(load_workbook(f).active.values)
    from sciplot_core.current.observations import trace_graph_rows
    from sciplot_core.study.statistical_report import audit_panel

    header, *trace = list(trace_graph_rows(fig))
    assert (
        header[-5:] == names
        and len(trace) == 12
        and all(r[7] is None and r[9] is None for r in trace)
    )
    assert {
        (row[1], name): v
        for row in trace
        for name, v in zip(names, row[-5:], strict=True)
        if v is not None
    } == expected
    report = audit_panel(fig, "Fig 1a", [])
    assert "23 literature points excluded from n" in report.notes
    assert not report.sizes and all("n =" not in s for s in report.counts)
    groups, headings, values = rows
    actual = {}
    for group, key, value in zip(groups, headings, values, strict=True):
        if group:
            sid = group
        assert (sid, key) not in actual
        actual[sid, key] = value
    assert (
        actual == expected
        and len(actual) == 33
        and len(names) * len(fig["sources"]) - len(actual) == 27
    )
