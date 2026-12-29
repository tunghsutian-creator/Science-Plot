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
