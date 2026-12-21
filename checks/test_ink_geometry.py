"""End-to-end 3.4.1 contract checks using independent native plots."""

from copy import deepcopy
from math import sin, pi

import pymupdf
import pytest

from sciplot_core.current import project, service, preferences, figure
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_grammar.domain_values import numeric_axis
from sciplot_core.policy.visual_identity import FIELD_PALETTES
from sciplot_core.rendering_contract import registry
from test_scientific_modules import make, STYLES, series_styles
from test_style_unification import paint, MM
from test_visual_fixes import stats


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as worker:
        yield worker


def bars(root, **opts):
    styles = series_styles()
    styles["A"]["conditions"]["wet"] = "#222222"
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


@pytest.mark.parametrize("kind", ["group", "single", "stack", "legacy"])
def test_repeated_bar_preference(tmp_path, renderer, kind, monkeypatch):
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
        with monkeypatch.context() as patch:
            if kind == "legacy":
                patch.setitem(registry._WRITERS, registry.HOUSE_ID, registry._V340)
            file, fig, styles, panel = bars(tmp_path, bar_panel_fraction=0.055)
    del panel["bar_panel_fraction"]
    for i in range(3):
        drawings = paint(renderer, tmp_path, fig).get_drawings()
        widths = [
            (d["rect"].width + d["width"]) * MM
            for d in drawings
            if d["type"] == "fs" and d["rect"].height > 15
        ]
        assert widths == pytest.approx(
            [0.055 * 41.5] * (4 if kind in {"group", "legacy"} else 2), abs=0.0001
        )
        plan = preferences.remember(
            file,
            dict(
                mode="plan",
                fields=["bar_panel_fraction"],
                plot_id=fig["plot_id"],
                expected_generation=project.read(file)[1],
            ),
        )
        assert plan["saved"][0]["value"] == 0.055
        if i < 2:
            preferences.remember(file, plan["apply_request"])
            out = tmp_path / f"next{i}.sciplot"
            table = dict(
                source=str(tmp_path / "p.csv"), layout="records", samples=list(styles)
            )
            service.create(
                dict(
                    style_from=file,
                    project_file=out,
                    paper=dict(samples=styles, tables={"p": table}),
                    figures=[dict(panel, name=f"Next{i}")],
                )
            )
            file = out
            fig = project.read(file)[0]["figures"][-1]


def test_dark_cap_native_geometry_and_user_override(tmp_path, renderer):
    file, fig, _, _ = bars(tmp_path)
    series = figure.summary(fig)["series"][1]
    page = paint(renderer, tmp_path, fig)
    drawings = page.get_drawings()
    dark = (34 / 255,) * 3
    (bar,) = [
        d["rect"]
        for d in drawings
        if d["type"] == "fs"
        and d["fill"] == pytest.approx(dark, abs=0.001)
        and d["rect"].height > 15
    ]
    cx = (bar.x0 + bar.x1) / 2
    caps = [
        d["rect"].y0
        for d in drawings
        if d["type"] == "s"
        and abs(d["width"] - 1) < 0.001
        and abs(d["rect"].width - 4) < 0.001
        and abs(d["rect"].x0 + 2 - cx) < 0.01
    ]
    assert len(caps) == 2 and sum(caps) / 2 == pytest.approx(bar.y0 - 0.35, abs=0.001)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(16, 16))

    def pixel(dx, y):
        return pix.pixel(round(16 * (cx + dx)), round(16 * y))

    assert pixel(1, max(caps)) == (255, 255, 255)
    assert pixel(3, max(caps)) == pixel(1, min(caps)) == (34, 34, 34)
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
    assert any(
        w["code"] == "sub_stroke_bar" for w in rec["publication_qa"]["soft"]
    ) == bool(v)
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
    assert (
        sum(d["type"] == "fs" and len(d["items"]) == 14 for d in page.get_drawings())
        == 2
    )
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
                target_id="axis:x",
                property="ticks",
                value=[],
            ),
        )
    assert file.read_bytes() == before


@pytest.mark.parametrize("cycles", [0, 3, 7, 14])
def test_visible_rule_and_bounded_key_retry(tmp_path, renderer, cycles):
    data = (
        [
            [(x, 10 * sin(x / 200 * pi * cycles + j * pi / 2)) for x in range(201)]
            for j in range(2)
        ]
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


@pytest.mark.parametrize("binding", [registry._V331, registry._V340, registry._V341])
def test_default_palette_replays_without_live_catalog(tmp_path, monkeypatch, binding):
    rows = "Sample,Thickness position (mm),S (decades/mm)\n" + "".join(
        f"{s},{x},{x + 2}\n" for s in STYLES for x in [-2, -0.3, 0]
    )
    monkeypatch.setitem(registry._WRITERS, registry.HOUSE_ID, binding)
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
    if binding == registry._V341:
        assert mark["field_palette"]["colors"][0] == "#440154"
    expected = figure.compile_plot(fig)["scalar_grids"]
    monkeypatch.setitem(
        FIELD_PALETTES, "viridis", tuple(reversed(FIELD_PALETTES["viridis"]))
    )
    assert figure.compile_plot(fig)["scalar_grids"] == expected


@pytest.mark.parametrize("count", range(3, 9))
@pytest.mark.parametrize("size", ["60x55", "120x55"])
@pytest.mark.parametrize("key", [True, False])
def test_radar_fixed_frames(tmp_path, renderer, count, size, key):
    labels = ["Density", "Force", "Mass", "Depth", "Gauge", "Proof", "Weight", "Yield"][
        :count
    ]
    axes = [
        dict(name=k, unit="g", direction="higher_is_better", scale_min=0, scale_max=10)
        for k in labels
    ]
    rows = (
        "Sample,"
        + ",".join(f"{k} (g)" for k in labels)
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
