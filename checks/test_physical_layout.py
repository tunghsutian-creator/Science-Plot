"""Print-scale checks on independent data. No production paper is needed."""

from copy import deepcopy
from math import log10
import pytest

from sciplot_core.current.figure import compile_plot
from sciplot_core.current.radar import project
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_backends.key_layout import Ink
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_grammar.domain_values import numeric_axis
from sciplot_core.plot_layout.physical import template
from sciplot_core.policy.visual_identity import field_palette
from sciplot_core.rendering_contract import registry
from test_scientific_modules import STYLES, make
from test_style_unification import paint, MM, phase


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as worker:
        yield worker


def test_freeze_prior_print_geometry(monkeypatch, tmp_path, renderer):
    binding = registry.writer_binding()
    monkeypatch.setitem(registry._WRITERS, registry.HOUSE_ID, registry._V331)
    _, (fig,) = make(
        tmp_path,
        {"a": phase()},
        [dict(name="Old", rule_id="van_gurp_palmen", table="a")],
    )
    monkeypatch.setitem(registry._WRITERS, registry.HOUSE_ID, binding["content_hash"])
    assert template(fig["spec"]["rendering_contract"]) is None
    old = paint(renderer, tmp_path, fig)
    assert sum(abs(d["rect"].width - 4.8) < 0.01 for d in old.get_drawings()) >= 5
    assert template(binding)["radar_mm"] == [28.8, 26.3, 17.25]


def test_physical_axis_mapping():
    def axis(data, **kw):
        return numeric_axis(
            data, dimension="y", transform="linear", physical=(38.5, 0, 6.5), **kw
        )

    bounds, ticks = axis([0, 32.8662], minimum=0)
    assert bounds == [0, 40] and ticks == [0, 10, 20, 30, 40]
    assert axis([32.8662, 0], minimum=0) == (bounds, ticks)
    assert axis([2, 10], minimum=1, maximum=10)[0] == [1, 10]
    assert axis([2, 10], padding=[0.1, 0.2])[0] == pytest.approx([1.2, 11.6])
    assert axis([3], maximum=8)[0][1] == 8
    with pytest.raises(ValueError, match="Insufficient"):
        numeric_axis([2, 3], dimension="x", transform="linear", physical=(6, 3, 3))
    with pytest.raises(ValueError, match="positive"):
        numeric_axis([-1, 2], dimension="x", transform="log", physical=(41.5, 3, 3))
    domain, _ = numeric_axis(
        [1e-8, 1e5], dimension="x", transform="log", physical=(41.5, 3.5, 3.5)
    )
    assert (log10(domain[1]) - 5) * 41.5 / (
        log10(domain[1]) - log10(domain[0])
    ) == pytest.approx(3.5)


def test_frame_and_minor_ticks(renderer, tmp_path):
    _, (fig,) = make(
        tmp_path,
        {"t": phase()},
        [dict(name="Sweep", rule_id="van_gurp_palmen", table="t")],
    )
    ir = compile_plot(fig)
    view = ir["views"][0]
    x, y = view["axes"]
    assert len(x["ticks"]) >= 4 and 90 in y["ticks"]
    assert [v for v in x["minor_ticks"] if 1 < v < 10] == [2, 4, 6, 8]
    assert y["minor_ticks"] == [
        (u + v) / 2 for u, v in zip(y["ticks"], y["ticks"][1:], strict=False)
    ]
    page = paint(renderer, tmp_path, fig)
    lines = [d["rect"] for d in page.get_drawings() if d["type"] == "s"]
    vertical = next(r for r in lines if r.height > 100 and r.width == 0)
    horizontal = next(r for r in lines if r.width > 100 and r.height == 0)
    assert [
        v * MM for v in (vertical.x0, vertical.y0, horizontal.width, vertical.height)
    ] == pytest.approx([14, 5.5, 41.5, 38.5], abs=0.015)


@pytest.mark.parametrize("reverse", [False, True])
def test_opposite_diagonals_use_real_ink(tmp_path, reverse):
    rows = "Sample,Strain (%),Flexural stress (MPa)\n" + "".join(
        f"{s},{x},{(1 - x if reverse else x) * 20}\n" for s in STYLES for x in [0, 1]
    )
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [dict(name="Bend", rule_id="flexural_curve", table="p", panel_size="60x55")],
    )
    ir = compile_plot(fig)
    ink = Ink(ir, ir["views"][0], ir["layout"]["panels"][0]["plot_mm"])
    assert ink.gaps([32, 23, 5, 4])[1] < 0
    r = ink.place(10, 5, "top-right")
    assert (r[0] > 35) == reverse and min(ink.gaps(r)) >= 1.5
    assert ink.place(10, 5, "top-right") == r


def test_declarative_palette(tmp_path):
    rows = "Sample,Thickness position (mm),S (decades/mm)\n" + "".join(
        f"{s},{x},{x + 2}\n" for s in STYLES for x in [-2, -0.3, 0]
    )
    custom = dict(
        id="laboratory", colors=["#001122", "#99AABB", "#CCFFFF"], reverse=True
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
                field_palette=custom,
            )
        ],
    )
    ir = compile_plot(fig)
    assert ir["layout"]["panels"][0]["plot_mm"] == pytest.approx(
        [13, 9.6, 162.52, 34.4]
    )
    (grid,) = ir["scalar_grids"].values()
    assert grid["colormap_colors"] == list(reversed(custom["colors"]))
    assert grid["x_values"] == [-2, -0.3, 0]
    with pytest.raises(ValueError):
        field_palette(dict(custom, id="viridis"))
    assert field_palette("viridis")["colors"][0].lower() == "#440154"
    mark = fig["spec"]["views"][0]["layers"][0]["marks"][0]
    mark["field_palette"]["colors"][0] = "#000000"
    with pytest.raises(ValueError, match="palette"):
        compile_plot(fig)


def test_fixed_radar_and_roles(tmp_path, renderer):
    labels = ["Density", "Force", "Mass", "Depth", "Gauge"]
    units = ["g cm⁻³", "N", "g", "mm", "mm"]
    axes = [
        dict(name=k, unit=u, direction="higher_is_better", scale_min=0, scale_max=10)
        for k, u in zip(labels, units, strict=True)
    ]
    rows = (
        "Sample,"
        + ",".join(f"{a['name']} ({a['unit']})" for a in axes)
        + "\nA,10,,4,5,6\nB,2,8,5,7,9\n"
    )
    styles = deepcopy(STYLES)
    styles["A"]["radar"] = dict(allow_missing=True, connect=False)
    styles["B"].update(role="reference", group="Literature")
    _, (fig,) = make(
        tmp_path,
        {"p": rows},
        [
            dict(
                name="Radar",
                rule_id="performance_radar",
                table="p",
                panel_size="120x55",
                axes=axes,
            )
        ],
        styles,
    )
    ir = compile_plot(fig)
    a, b = ir["views"][0]["layers"]
    assert not a["closed"] and not b["closed"]
    assert b["marks"][0]["style"]["marker_fill_color"] == "#ffffff"
    assert len(ir["datasets"][a["dataset_id"]]["columns"]["x"]["values"]) == 4
    with pytest.raises(ValueError, match="closed"):
        project(
            axes, [1, None, 1, 1, 1], "sample", dict(allow_missing=True, connect=True)
        )
    page = paint(renderer, tmp_path, fig)
    spans = [
        s
        for block in page.get_text("dict", flags=0)["blocks"]
        for line in block["lines"]
        for s in line["spans"]
    ]
    assert all(
        "bold" not in s["font"].lower() and abs(s["size"] - 6) < 0.05 for s in spans
    )
    title = next(s for s in spans if s["text"] == "This work")
    assert [x * MM for x in title["origin"]] == pytest.approx([64.5, 7.4], abs=0.1)
    body = max(
        (d["rect"] for d in page.get_drawings() if d["type"] == "s"),
        key=lambda r: r.width,
    )
    assert body.width * MM == pytest.approx(32.81, abs=0.1)
    assert (body.x0 + body.x1) * MM / 2 == pytest.approx(28.8, abs=0.05)
    b["sample_key"] = "A long name which will not fit the legend column"
    with pytest.raises(ValueError, match="fixed column"):
        drawing_plan(ir)


def test_one_decade_anchor_with_nonround_endpoints():
    _, ticks = numeric_axis(
        [2478805.833, 62000000.04],
        dimension="y",
        transform="log",
        physical=(38.5, 3.5, 3.5),
    )
    assert 1e7 in ticks and len(ticks) >= 4
    assert all(float(f"{tick:.2g}") == tick for tick in ticks)
