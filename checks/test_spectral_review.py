"""Study-level spectral defaults, physical clearance and non-destructive thermal hints."""

import math

import pymupdf
import pytest

from benchmarks.sciplot_bench.vector_ink import bounds, geometry
from sciplot_core.current import figure, publication, themes
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.rendering_contract.registry import contract_binding
from sciplot_core.study import handle, Study
from test_adjust_ast import request, accept, adjust
from test_paper_ink import build

pytestmark = pytest.mark.usefixtures("study_home")


def curves(root, rule, peak=50, names=("A1", "B2", "C3")):
    ir = rule == "ftir_spectrum"
    t = root / "scan.csv"
    t.write_text(
        ("Wavenumber (cm⁻¹),Transmittance (%)" if ir else "Temperature (°C),Heat flow (W/g)")
        + "\n"
        + "".join(
            f"{4000 - i * 30 if ir else i},{(80 if ir else 0) - 2 * math.exp(-(((i - peak) / 5) ** 2))}\n"
            for i in range(101)
        )
    )
    return dict(
        name="Stack",
        rule_id=rule,
        series=[dict(source=str(t), x=0, y=1, sample_id=n, label=n) for n in names],
        **({} if ir else dict(waterfall={})),
    )


@pytest.mark.parametrize(
    "rule,peak,right",
    [("dsc_curve", 50, True), ("dsc_curve", 90, False), ("ftir_spectrum", 12, True)],
)
def test_baseline_geometry(tmp_path, rule, peak, right):
    fig = build(curves(tmp_path, rule, peak))
    ir = figure.compile_plot(fig)
    assert [ir["layout"][k + "_mm"] for k in ("width", "height")] == [60, 55]
    x, y, w, h = ir["layout"]["panels"][0]["plot_mm"]
    assert [w, h] == [41.5, 38.5]
    if rule == "dsc_curve":
        assert ir["views"][0]["waterfall"]["labels"] == "inside_baseline"
        assert ir["scales"][0]["domain"] == [0, 100]
    assert not any(g["visible"] for g in ir["guides"])
    assert len(ir["annotations"]) == 3
    assert len(ir["display_curves"]) == 3
    for a in ir["annotations"]:
        xp, yp = a["position_mm"]
        assert a["style"]["font_size_pt"] == 6
        assert (0.78 <= (xp - x) / w <= 0.95) if right else (0.05 <= (xp - x) / w <= 0.22)
        assert y + 1 < yp < y + h
        mark_id = next(
            layer["marks"][0]["id"]
            for layer in ir["views"][0]["layers"]
            if layer["label"] == a["text"]
        )
        baseline = max(ir["display_curves"][mark_id]["curve"]["y"])
        lo, hi = ir["scales"][1]["domain"]
        assert y + h * (hi - baseline) / (hi - lo) - yp - 0.5 * 25.4 / 72 == pytest.approx(
            1.1, abs=0.04
        )
    with Renderer() as worker:
        publication.render(fig, tmp_path, False, worker, svg=True)
    for ext in ("svg", "pdf"):
        with pymupdf.open(tmp_path / f"figure.{ext}") as doc:
            box = bounds(geometry(doc[0]))
            assert [box.width * 25.4 / 72, box.height * 25.4 / 72] == pytest.approx(
                [41.5, 38.5], abs=0.01
            )
    with pymupdf.open(tmp_path / "figure.pdf") as doc:
        assert doc[0].rect.width * 25.4 / 72 == pytest.approx(60, abs=0.02)
        for name in ("A1", "B2", "C3"):
            found = doc[0].search_for(name)
            assert (
                len(found) == 1 and found[0].x0 * 25.4 / 72 > x and found[0].x1 * 25.4 / 72 < x + w
            )


def test_fallback_and_explicit_right(tmp_path, monkeypatch):
    req = curves(tmp_path, "dsc_curve")
    fixed = build(dict(req, limits={"y": [-2.05, 3.41]}))
    ir = figure.compile_plot(fixed)
    assert not ir["annotations"] and len([g for g in ir["guides"] if g["visible"]]) == 1
    assert next(g for g in ir["guides"] if g["visible"])["native_layout"] == "compact"
    assert ir["layout"]["panels"][0]["plot_mm"][2] == 41.5
    with Renderer() as worker:
        worker.paint(ir, tmp_path, False)
    for size, width in [("60x55", 25.5), ("90x55", 55.5)]:
        ir = figure.compile_plot(build(dict(req, panel_size=size, waterfall=dict(labels="right"))))
        assert ir["layout"]["panels"][0]["plot_mm"][2] == width
    monkeypatch.setattr(
        themes, "active", lambda doc, cache: contract_binding("sciplot-house-style-v4")
    )
    fig = build(req)
    assert fig["spec"]["views"][0]["waterfall"] == {}
    assert not figure.compile_plot(fig)["annotations"]


@pytest.mark.parametrize(
    "opening",
    [
        {"view:main.legend": True},
        {"guide:legend.visible": True},
        {"guide:legend.location": "inside-top-right"},
    ],
)
def test_add_legend_and_hide(tmp_path, opening):
    handle(tmp_path, dict(op="init"))
    graph, _, _ = request(tmp_path)
    graph.pop("shared_legend")
    graph["views"][0]["legend"] = False
    first = accept(tmp_path, handle(tmp_path, dict(op="propose", kind="create", figures=[graph])))
    assert not first["declaration"]["guide_order"]
    prop = adjust(tmp_path, patch=opening)
    assert prop["layout_ok"] and not prop["invariance_report"]["Fig1a"]["unexpected_drift"]
    active = accept(tmp_path, prop)
    assert active["declaration"]["guide_order"] == ["legend"]
    (g,) = figure.compile_plot(active)["guides"]
    assert g["visible"] and len(g["entries"]) == 2
    if "guide:legend.location" in opening:
        assert g["location"] == "top-right"
    moved = accept(tmp_path, adjust(tmp_path, patch={"guide:legend.location": "bottom-left"}))
    assert moved["declaration"]["guides"]["legend"]["location"] == "bottom-left"
    hidden = accept(tmp_path, adjust(tmp_path, patch={"view:main.legend": False}))
    assert not figure.compile_plot(hidden)["guides"][0]["visible"]
    assert first["plot_id"] == hidden["plot_id"] and first["datasets"] == hidden["datasets"]
    assert len(Study(tmp_path).document()[0]["figures"]) == 1


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "rule,heading", [("dsc_curve", "Heat flow (W/g)"), ("tga_curve", "Mass (%)")]
)
def test_scan_window(tmp_path, reverse, rule, heading):
    handle(tmp_path, dict(op="init"))
    pairs = [
        (x, 80 - 5 * math.exp(-(((x - 55) / 7) ** 2)))
        for x in (21, 20, 20, *range(20, 101, 5), 100, 99, 99)
    ]
    if reverse:
        pairs.reverse()
    text = "Temperature (°C)," + heading + "\n" + "".join(f"{x},{y}\n" for x, y in pairs)
    path = tmp_path / "prepared/scan.csv"
    path.write_text(text)
    result = handle(tmp_path, dict(op="table_inspect", source="prepared/scan.csv", rule_id=rule))
    assert result["mapping"] == dict(x=0, y=1)
    hint = result["domain_window_hint"]
    assert hint["direction"] == ("cooling" if reverse else "heating")
    assert hint["scan_range"] == [20, 100]
    assert hint["start_rows"] == 3 and hint["end_rows"] == 3
    a, b = hint["active_range"]
    assert 20 < a < 55 < b < 100
    assert any(r["code"] == "dsc_exotherm_unspecified" for r in result["advice"]) == (
        rule == "dsc_curve"
    )
    assert path.read_text() == text and not Study(tmp_path).file.exists()


@pytest.mark.parametrize(
    "heading,extra,warn",
    [
        ("Heat flow (W/g)", {}, True),
        ("Heat flow (W/g, Exo down)", {}, False),
        ("Heat flow (W/g)", dict(exotherm="up"), False),
        ("Heat flow (W/g)", dict(y_label="Heat flow (W/g) Exo up"), False),
        ("Heat flow (W/g)", dict(endotherm="down"), False),
    ],
)
def test_dsc_direction(tmp_path, heading, extra, warn):
    handle(tmp_path, dict(op="init"))
    t = tmp_path / "prepared/scan.csv"
    t.write_text('Temperature (°C),"' + heading + '"\n10,2\n20,4\n30,2\n')
    req = dict(rule_id="dsc_curve", source="prepared/scan.csv")
    result = handle(tmp_path, dict(op="table_inspect", **req, **extra))
    assert not result["diagnostics"]
    assert any(r["code"] == "dsc_exotherm_unspecified" for r in result.get("advice", [])) == warn
    for op in ("preflight", "propose"):
        result = handle(
            tmp_path, dict(op=op, kind="create", figures=[dict(req, name="DSC", x=0, y=1, **extra)])
        )
        assert (
            any(
                r["code"] == "dsc_exotherm_unspecified"
                for r in result.get("soft_warnings", {}).get("DSC", [])
            )
            == warn
        )
    fig = accept(tmp_path, result)
    assert fig["datasets"]["source:0"]["columns"]["y"]["values"] == [2, 4, 2]
    label = fig["spec"]["views"][0]["axes"][1]["label"]
    assert warn or "Exo" in label or "Endo" in label


def test_grouped_cycle_and_time_scan(tmp_path):
    handle(tmp_path, dict(op="init"))
    path = tmp_path / "prepared/scans.csv"
    path.write_text(
        "Sample,Temperature (°C),Heat flow (W/g) Exo up\n"
        + "".join(
            f"{name},{t},{4 if t == 30 else 1}\n"
            for name, temps in {
                "North": [20, 30, 40, 50, 40, 30, 20],
                "South": [52, 50, 40, 30, 20, 20],
            }.items()
            for t in temps
        )
    )
    req = dict(op="table_inspect", source="prepared/scans.csv", rule_id="dsc_curve")
    info = handle(tmp_path, req)
    groups = info["domain_window_hint"]["groups"]
    assert groups["North"]["multiple_segments"] and "scan_range" not in groups["North"]
    assert groups["South"]["direction"] == "cooling" and groups["South"]["end_rows"] == 1
    assert info["exotherm"] == "up"
    path.write_text("Time (s),Heat flow (W/g)\n0,20\n1,25\n2,30\n")
    assert "domain_window_hint" not in handle(tmp_path, req)


def test_explicit_spectral_legend_and_no_duplicate_label(tmp_path):
    req = curves(tmp_path, "ftir_spectrum")
    req.update(waterfall={}, legend=True)
    ir = figure.compile_plot(build(req))
    assert sum(g["visible"] for g in ir["guides"]) == 1 and not ir["annotations"]
    assert "display_stack" not in ir["views"][0]


def test_measured_preflight_reports_same_window_clipping_as_proposal(tmp_path):
    handle(tmp_path, dict(op="init"))
    graph = curves(tmp_path / "prepared", "dsc_curve")
    for s in graph["series"]:
        s["source"] = "prepared/scan.csv"
    graph.pop("waterfall")
    graph.update(marks="point_line", limits={"x": [30, 75]})
    request = dict(kind="create", figures=[graph])
    preflight = handle(tmp_path, dict(op="preflight", measure=True, **request))
    from sciplot_core.plot_backends.managed import NativeLayoutConflict
    from test_proposal_preview import snapshot

    before = snapshot(tmp_path)
    with pytest.raises(NativeLayoutConflict) as failed:
        handle(tmp_path, dict(op="propose", **request))
    assert failed.value.issues == preflight["issues"] and snapshot(tmp_path) == before
    assert preflight["status"] == "blocked"
    assert any(i["code"] == "geometry_outside_current_domain" for i in preflight["issues"])


def test_thermal_stack_window_follows_measured_ramp_and_respects_padding(tmp_path):
    req = curves(tmp_path, "dsc_curve")
    src = next(tmp_path.glob("*.csv"))
    rows = src.read_text().splitlines()
    src.write_text("\n".join([rows[0], *reversed(rows[6:-3])]) + "\n")
    ir = figure.compile_plot(build(req))
    assert ir["scales"][0]["domain"] == [5, 97]
    req.update(x_padding=[0.1, 0.2])
    ir = figure.compile_plot(build(req))
    assert ir["scales"][0]["domain"] == pytest.approx([-4.2, 115.4])
