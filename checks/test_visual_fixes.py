"""Physical publication regressions against native, final PDF paths."""

from copy import deepcopy
import pytest

from sciplot_core.current.figure import compile_plot
from sciplot_core.plot_backends.managed import Renderer
from test_scientific_modules import make, series_styles, STYLES
from test_style_unification import MM, paint


@pytest.fixture(scope="module")
def worker():
    with Renderer() as r:
        yield r


def rgb(c):
    return bytes(round(v * 255) for v in c).hex() if c else ""


def axis(page):
    return next(
        d["rect"]
        for d in page.get_drawings()
        if d["type"] == "s" and d["rect"].width > 85 and not d["rect"].height
    )


def test_stack_outline_is_inside(worker, tmp_path):
    rows = "Sample,Component,Crystal mass fraction (%)\nA,U,4\nA,V,3\nB,U,5\nB,V,3\n"
    _, (fig,) = make(
        tmp_path,
        {"x": rows},
        [
            dict(
                name="Stack",
                table="x",
                rule_id="crystal_mass_fraction",
                components=["V", "U"],
            )
        ],
    )
    paths = paint(worker, tmp_path, fig).get_drawings()
    for color in ("113355", "773311"):
        (body,) = [d["rect"] for d in paths if rgb(d["fill"]) == color and d["rect"].height > 8]
        sides = sorted(
            (d for d in paths if rgb(d["color"]) == color and not d["rect"].width),
            key=lambda d: d["rect"].x0,
        )
        a, b = sides
        (top,) = [d for d in paths if rgb(d["color"]) == color and d["type"] == "fs"]
        assert a["width"] == top["width"] == pytest.approx(0.75)
        assert len(top["items"]) >= 12
        assert (top["rect"].x0, top["rect"].x1) == pytest.approx((body.x0, body.x1), abs=0.01)
        assert (
            a["rect"].x0 - a["width"] / 2,
            b["rect"].x1 + b["width"] / 2,
        ) == pytest.approx((body.x0 - 0.375, body.x1 + 0.375), abs=0.01)
        assert a["rect"].y0 == pytest.approx(top["rect"].y1, abs=0.01)


def test_dark_platform_and_centered_key(worker, tmp_path):
    rows = "Sample,Thickness position (mm),Storage modulus (Pa)\n" + "".join(
        f"{s},{i},{100000 if abs(i) > 5 else 100}\n" for s in STYLES for i in range(-10, 11)
    )
    styles = deepcopy(STYLES)
    styles["B"]["color"] = "#40C3A8"
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="Profile",
                table="p",
                rule_id="modulus_profile",
                panel_size="120x55",
                marks="line",
                y_limits=[1, 200000],
                x_padding=[0.02, 0.02],
            )
        ],
        styles,
    )
    ir = compile_plot(fig)
    assert [layer["z_order"] for layer in ir["views"][0]["layers"]] == [1, 0]
    assert ir["guides"][0]["location"] == "top-center"
    page = paint(worker, tmp_path, fig)
    lines = [
        rgb(d["fill"] or d["color"])
        for d in page.get_drawings()
        if d["rect"].width > 120
        and d["rect"].height > 30
        and rgb(d["fill"] or d["color"]) in ("113355", "40c3a8")
    ]
    assert lines == ["40c3a8", "113355"]
    a, b = sorted((w for w in page.get_text("words") if w[4] in STYLES), key=lambda w: w[1])
    assert (a[4], b[4]) == ("A", "B") and b[3] * MM < 20
    assert abs(a[0] - (axis(page).x0 + axis(page).x1) / 2) * MM < 5


def test_nonuniform_profile_runs(worker, tmp_path):
    xs = [-2, -1.98, -1.95, -1.9, -1.8, -1.2, -0.9, -0.85, -0.6, -0.2, 0]
    rows = "Sample,Thickness position (mm),S (decades/mm)\n" + "".join(
        f"{s},{x},{50 if x == -0.85 else -1}\n" for s in STYLES for x in xs
    )
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="Map",
                rule_id="slope_map",
                table="p",
                facet="horizontal",
                panel_size="180x55",
            )
        ],
    )
    ir = compile_plot(fig)
    (grid,) = ir["scalar_grids"].values()
    assert grid["x_values"] == xs and grid["colormap_name"] == "viridis"
    page = paint(worker, tmp_path, fig)
    labels = [w[4] for w in page.get_text("words") if 44 < w[1] * MM < 50]
    assert labels == ["−2", "−1", "0"] * 2
    paths = [
        d
        for d in page.get_drawings()
        if d["rect"].height > 95 and rgb(d["fill"]) in ("440154", "fde725")
    ]
    assert 6 <= len(paths) <= 8
    peaks = [d["rect"] for d in paths if rgb(d["fill"]) == "fde725"]
    assert len(peaks) == 2
    for peak in peaks:
        assert peak.width * MM == pytest.approx(79.1 * 0.15 / 2.11, abs=0.01)
    for dpi in (300, 600):
        pix = page.get_pixmap(dpi=dpi)
        (solid,) = {
            pix.pixel(x, round(25 * dpi / 25.4))
            for x in range(round(18 * dpi / 25.4), round(44 * dpi / 25.4))
        }
        # PDF rasterizers round sRGB fractions differently by up to 1 level.
        assert solid == pytest.approx((68, 1, 84), abs=1)


def test_three_row_legend(worker, tmp_path):
    rows = "Sample,Condition,Strain (%),Tensile stress (MPa)\n" + "".join(
        f"{s},{c},0,0\n{s},{c},.2,8\n{s},{c},2,9\n" for s in STYLES for c in ("dry", "wet")
    )
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="Layered",
                table="p",
                rule_id="tensile_curve",
                conditions=["dry", "wet"],
                legend_mode="layered",
                condition_title="Treatment",
            )
        ],
        series_styles(),
    )
    page = paint(worker, tmp_path, fig)
    swatches = [d["rect"] for d in page.get_drawings() if abs(d["rect"].height * MM - 1.35) < 0.005]
    assert len(swatches) == 4 and all(abs(r.width * MM - 2.5) < 0.005 for r in swatches)
    spans = {
        s["text"]: s
        for b in page.get_text("dict")["blocks"]
        for line in b.get("lines", [])
        for s in line["spans"]
    }
    rows = [spans[k] for k in ("Treatment", "dry", "A")]
    assert all(abs(s["size"] - 6) < 0.01 for s in rows)
    assert all(
        (b["origin"][1] - a["origin"][1]) * MM > 3.4
        for a, b in zip(rows[:2], rows[1:], strict=True)
    )


def stats():
    return "Sample,Condition,Statistic,Impact strength (kJ/m2)\n" + "".join(
        f"{s},{c},{k},{v if k == 'sd' else v + i * 2 + j}\n"
        for i, s in enumerate(STYLES)
        for j, c in enumerate(("dry", "wet"))
        for k, v in [("value", 5), ("value", 6), ("value", 7), ("mean", 6), ("sd", 1)]
    )


def test_compact_means_and_replicates(worker, tmp_path):
    _, (fig,) = make(
        tmp_path,
        {"p": stats()},
        [
            dict(
                name="Means",
                rule_id="impact_metric",
                table="p",
                conditions=["dry", "wet"],
                connect=True,
                show_values=True,
                marks="point",
            )
        ],
        series_styles(),
    )
    page = paint(worker, tmp_path, fig)
    ds = page.get_drawings()
    for color, tint in (("222222", "bababa"), ("3167bf", "bfd0eb")):
        means = sorted(
            [
                d
                for d in ds
                if rgb(d["color"]) == color
                and d["width"] == pytest.approx(0.75)
                and 2.8 < d["rect"].width < 3.3
                and d["rect"].height > 2.8
            ],
            key=lambda d: d["rect"].x0,
        )
        assert len(means) == 2 and means[0]["rect"].width + means[0]["width"] == pytest.approx(
            3.8, abs=0.01
        )
        assert means[0]["items"][0][0] != means[1]["items"][0][0]
        dots = [d for d in ds if rgb(d["fill"]) == tint and len(d["items"]) <= 4]
        assert len(dots) == 6
        for mean in means:

            def centre(d):
                return (d["rect"].x0 + d["rect"].x1) / 2

            samples = [d for d in dots if abs(centre(d) - centre(mean)) < axis(page).width / 4]
            assert len(samples) == 3
            assert max(d["seqno"] for d in samples) < mean["seqno"]
            offsets = sorted((centre(d) - centre(mean)) * 2 / axis(page).width for d in samples)
            assert offsets == pytest.approx([-0.14, 0, 0.14], abs=0.001)


def test_comparison_column_matches_standard_frame(worker, tmp_path):
    styles = series_styles()
    styles["B"].update(role="reference", group="Published")
    rows = "Sample,Condition,Mass (g),Force (N)\nA,dry,1,2\nA,wet,2,4\nB,dry,1,6\nB,wet,3,1\n"
    base = dict(
        rule_id="performance_comparison",
        table="p",
        x="Mass",
        y="Force",
        conditions=["dry", "wet"],
    )
    _, figs = make(
        tmp_path,
        {"p": rows},
        [
            dict(base, name="Single", legend_mode="overview", panel_size="60x55"),
            dict(base, name="Wide", legend_mode="detail", panel_size="120x55"),
        ],
        styles,
    )
    small, wide = [paint(worker, tmp_path, f) for f in figs]
    assert tuple(axis(small)) == pytest.approx(tuple(axis(wide)), abs=0.01)
    assert axis(wide).width * MM == pytest.approx(41.5, abs=0.01)
    assert next(w for w in wide.get_text("words") if w[4] == "Published")[0] * MM >= 60


def test_right_key_clearance(worker, tmp_path):
    data = "Sample,Strain (%),Flexural stress (MPa)\nA,0,0\nA,1,6\nA,2,4\nB,0,0\nB,2,2\nB,8,2\n"
    _, (fig,) = make(
        tmp_path,
        {"p": data},
        [dict(name="Bend", table="p", rule_id="flexural_curve", panel_size="60x55")],
    )
    page = paint(worker, tmp_path, fig)
    labels = [w for w in page.get_text("words") if w[4] in STYLES]
    assert len(labels) == 2 and max(w[3] for w in labels) * MM < 17
    assert 1.8 <= (axis(page).x1 - max(w[2] for w in labels) - 0.4) * MM < 3.5
    # The only long curve to the right of the key's left edge is the low plateau.
    assert (
        min(
            d["rect"].y0
            for d in page.get_drawings()
            if d["rect"].width > 75 and rgb(d["fill"] or d["color"]) == "773311"
        )
        - max(w[3] for w in labels)
        > 1.5 / MM
    )


@pytest.mark.parametrize("legacy", [True, False])
def test_boxes_keep_points_and_median_on_top(worker, tmp_path, monkeypatch, legacy):
    if legacy:
        from sciplot_core.current import themes
        from sciplot_core.rendering_contract.registry import contract_binding

        monkeypatch.setattr(
            themes, "active", lambda doc, cache: contract_binding("sciplot-house-style-v4")
        )
    border, dot, median = (0.7, 4, 1) if legacy else (0.75, 2.4, 0.75)
    keys = ["value"] * 5 + ["mean", "whisker_low", "q1", "median", "q3", "whisker_high"]
    rows = "Sample,Statistic,Impact strength (kJ/m2)\n" + "".join(
        f"{s},{k},{v}\n"
        for s in STYLES
        for k, v in zip(keys, [4, 6, 8, 10, 12, 8, 4, 6, 8, 10, 12], strict=True)
    )
    _, (fig,) = make(
        tmp_path, {"p": rows}, [dict(name="Boxes", table="p", rule_id="impact_metric")]
    )
    ds = paint(worker, tmp_path, fig).get_drawings()
    boxes = [
        d
        for d in ds
        if d["width"] == pytest.approx(border) and d["rect"].height > 3 and d["rect"].width > 3
    ]
    assert len(boxes) == 2
    for b in boxes:
        r = b["rect"]
        assert (r.width + b["width"]) * MM <= 6.501 and rgb(b["color"]) != "111111"
        dots = [
            d
            for d in ds
            if d["type"] == "fs"
            and abs(d["rect"].width + d["width"] - dot) < 0.01
            and abs(d["rect"].x0 + d["rect"].x1 - r.x0 - r.x1) < 2 * r.width
        ]
        assert len(dots) == 5
        assert all(d["seqno"] > b["seqno"] for d in dots)
        dx = [(d["rect"].x0 + d["rect"].x1 - r.x0 - r.x1) / r.width for d in dots]
        if legacy:
            assert all(r.x0 <= d["rect"].x0 - 0.125 < d["rect"].x1 + 0.125 <= r.x1 for d in dots)
            assert max(map(abs, dx)) <= 0.721 and sum(dx) == pytest.approx(0, abs=0.001)
        else:
            # All five observations land on a box stroke. Keep the measured heights,
            # just outside the two caps, two quartiles and median respectively.
            dots.sort(key=lambda d: d["rect"].y0)
            for i, d in enumerate(dots):
                x = (d["rect"].x0 + d["rect"].x1) / 2
                y = (d["rect"].y0 + d["rect"].y1) / 2
                assert y == pytest.approx(r.y0 + (i - 1) * r.height / 2, abs=0.01)
                half = r.width / (6 if i in (0, 4) else 2)
                gap = abs(x - (r.x0 + r.x1) / 2) - half - (dot + border) / 2
                assert gap * MM == pytest.approx(0.1, abs=0.005)
        assert any(
            d["width"] == pytest.approx(median)
            and d["rect"].width == pytest.approx(r.width, abs=0.01)
            and d["seqno"] > b["seqno"]
            for d in ds
        )


def test_paper_appearance_roles(worker, tmp_path):
    styles = deepcopy(STYLES)
    styles["A"]["appearance"] = dict(
        bar_fill="#8899AB", radar_color="#c24753", radar_marker="square"
    )
    axes = [
        dict(name=k, unit=u, scale_min=0, scale_max=10, direction="higher_is_better")
        for k, u in zip(["Mass", "Force", "Depth"], ["g", "N", "mm"], strict=True)
    ]
    _, (bar, radar) = make(
        tmp_path,
        {
            "x": "Sample,Mass (g),Force (N),Depth (mm)\nA,5,3,8\nB,1,2,3\n",
            "p": "Sample,Crystal mass fraction (%)\nA,4\nB,8\n",
        },
        [
            dict(name="Bars", table="p", rule_id="crystal_mass_fraction"),
            dict(
                name="Radar",
                table="x",
                rule_id="performance_radar",
                axes=axes,
                panel_size="120x55",
            ),
        ],
        styles,
    )
    assert any(
        rgb(d["fill"]) == "8899ab" and d["rect"].height > 10
        for d in paint(worker, tmp_path, bar).get_drawings()
    )
    paths = paint(worker, tmp_path, radar).get_drawings()
    assert (
        sum(
            rgb(d["color"]) == "c24753" and abs(d["rect"].width + d["width"] - 3.8) < 0.02
            for d in paths
        )
        == 4
    )
    assert any(rgb(d["color"]) == "c24753" and d["rect"].width > 10 for d in paths)


def test_facet_tick_budget_keeps_physical_bounds_and_editable_axes(worker, tmp_path):
    import pymupdf
    from xml.etree import ElementTree as ET

    from sciplot_core.current import publication
    from sciplot_core.plot_backends.figure_plan import drawing_plan

    lo, hi = -0.326847238, 36.51895263
    rows = "Sample,Thickness position (mm),S (decades/mm)\n" + "".join(
        f"{s},{x},{z}\n" for s in STYLES for x, z in [(-1.6, lo), (-0.7, hi), (0, 0)]
    )
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="Map",
                rule_id="slope_map",
                table="p",
                facet="horizontal",
                panel_size="180x55",
                limits=dict(x=[-2, 0]),
                ticks=dict(x=[-2, -1, 0]),
                color_range=[lo, hi],
            )
        ],
    )
    ir = compile_plot(fig)
    (grid,) = ir["scalar_grids"].values()
    assert grid["color_range"] == [lo, hi]
    assert grid["x_values"] == [-1.6, -0.7, 0]
    assert ir["views"][0]["axes"][0]["ticks"] == [-2, -1, 0]
    (bar,) = [node["settings"] for node in drawing_plan(ir) if node["type"] == "colorbar"]
    assert (bar["min"], bar["max"]) == (lo, hi)
    ticks = bar["MajorTicks/manualTicks"]
    assert len(ticks) >= 2 and ticks == sorted(set(ticks)) and lo < ticks[0] < ticks[-1] < hi
    out = tmp_path / "export"
    out.mkdir()
    result = publication.render(fig, out, False, worker, svg=True)
    assert result["publication_qa"] == "passed"
    svg = ET.parse(out / "figure.svg")
    axes = svg.findall(".//{*}g[@data-target='axis:main:x']")
    assert len(axes) == 2 and all(g.get("data-title-count") == "1" for g in axes)
    with pymupdf.open(out / "figure.pdf") as doc:
        names = [word for word in doc[0].get_text("words") if word[4] in STYLES]
        assert len(names) == 2 and all(
            w[3] * MM < ir["layout"]["panels"][0]["plot_mm"][1] for w in names
        )
