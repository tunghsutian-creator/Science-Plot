"""Audit the actual print and the outer diameter contract, independently of style names."""

import json
from pathlib import Path
from xml.etree import ElementTree

import pymupdf
import pytest

from benchmarks.sciplot_bench.vector_ink import close, dots, geometry, outer
from sciplot_core.current import figure, project, publication, service, themes
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.rendering_contract import registry
from sciplot_core.study import handle
from test_category_comparisons import request
from test_distribution_display import distribution
from test_paper_ink import build, line
from test_pathway import pathway
from test_rose import rose
from test_scientific_modules import make
from test_spatial_surfaces import response
from test_adjust_ast import accept

EXPECTED = {
    **dict.fromkeys(
        [
            "axis.line_width_pt",
            "axis.major_tick_width_pt",
            "axis.minor_tick_width_pt",
            "bar.border_width_pt",
            "bar.stack_outline_pt",
            "box.border_width_pt",
            "box.median_width_pt",
            "errorbar.line_width_pt",
            "marker.line_width_pt",
        ],
        0.75,
    ),
    **dict.fromkeys(
        [
            "guide.line_width_pt",
            "radar.grid_width_pt",
            "surface.mesh_width_pt",
            "specimen.stroke_pt",
        ],
        0.5,
    ),
    "line.width_pt": 1.0,
    "marker.diameter_pt": 3.8,
    "specimen.diameter_pt": 2.4,
}
FROZEN = {
    "house-style": "6d59a852c71b57cdefc9d9938fb84c9f778e64bec62d9444a54b672e7f99c3c3",
    "composition": "18cf161528a488716436a34fb49cec62527937c398583f4f0b77a60bba12cabe",
    "enclosed": "dfffca5a24d848b0ecbcbabc8b546d158289b2d00dc70d4a7d41b41228f032a9",
    "minimal": "cd67c643e4b505f8ddb0f3e8b31b77e136483e7a1b7f5550ed4f433309a98f97",
}


@pytest.mark.parametrize("kind", FROZEN)
def test_immutable_snapshots(kind):
    new = themes.binding("default" if kind == "house-style" else kind)
    old = registry.contract_binding(f"sciplot-{kind}-v4")
    assert old["content_hash"] == FROZEN[kind]
    assert new["contract_id"] == f"sciplot-{kind}-v5"
    values = registry.require_binding(new)
    assert values["schema_version"] == 4
    assert {k: values["properties"][k] for k in EXPECTED} == EXPECTED
    assert themes.label(new) == themes.label(old)


def test_old_paper_does_not_change_style_on_append(tmp_path, monkeypatch):
    v4 = registry.contract_binding("sciplot-house-style-v4")
    doc = project.new()
    with monkeypatch.context() as mp:
        mp.setattr(themes, "active", lambda doc, cache: v4)
        service.assemble(doc, {}, [line(tmp_path)])
    before = project.generation(doc)
    doc, gen = project.unpack(project.pack(doc)[0])
    assert gen == before
    service.assemble(doc, {}, [dict(line(tmp_path), name="Second")])
    assert [f["spec"]["rendering_contract"] for f in doc["figures"]] == [v4, v4]
    assert registry.writer_binding()["contract_id"].endswith("-v5")


@pytest.mark.parametrize("key", ["mesh_width_pt", "border_width_pt"])
def test_create_rejects_unavailable_strokes(tmp_path, key):
    with pytest.raises(ValueError, match=key):
        build(dict(line(tmp_path), marks="point_line", **{key: 1.2}))


@pytest.mark.parametrize(
    "key", ["marker_diameter_pt", "line_width_pt", "marker_size_pt", "marker_line_width_pt"]
)
def test_create_measurable_strokes(tmp_path, key):
    base = dict(line(tmp_path), marks="point_line")
    original = build(base)
    styled = build(dict(base, **{key: 1.2}))
    assert figure.token(original)["scientific_hash"] == figure.token(styled)["scientific_hash"]
    curve, point = figure.compile_plot(styled)["views"][0]["layers"][0]["marks"]
    values = point["style"]
    if key == "marker_diameter_pt":
        assert 2 * values["marker_size_pt"] + values["marker_line_width_pt"] == pytest.approx(1.2)
    else:
        assert (values if key.startswith("marker_") else curve["style"])[key] == pytest.approx(1.2)
    for invalid in (False, float("nan"), float("inf")):
        with pytest.raises(ValueError, match=key):
            build(dict(base, **{key: invalid}))


def test_nested_create_and_adjust(tmp_path, study_home):
    from test_view_graph import synthetic

    req = synthetic(tmp_path)["double"]
    req["views"][0]["line_width_pt"] = 2
    result = build(req)
    main, other, *_ = result["spec"]["views"]
    assert [layer["marks"][0]["style"]["line_width_pt"] for layer in main["layers"]] == [2, 2]
    assert "line_width_pt" not in other["layers"][0]["marks"][0]["style"]
    handle(tmp_path, dict(op="init"))
    p = dict(line(tmp_path / "prepared"), source="prepared/steps.csv", marks="point_line")
    fig = accept(tmp_path, handle(tmp_path, dict(op="propose", kind="create", figures=[p])))
    edit = dict(
        op="propose",
        kind="adjust",
        panel=fig["name"],
        patch={"layer:main:*.marker_diameter_pt": 5.2},
    )
    changed = accept(tmp_path, handle(tmp_path, edit))
    style = figure.compile_plot(changed)["views"][0]["layers"][0]["marks"][1]["style"]
    assert 2 * style["marker_size_pt"] + style["marker_line_width_pt"] == pytest.approx(5.2)
    assert figure.token(changed)["scientific_hash"] == figure.token(fig)["scientific_hash"]
    with pytest.raises(ValueError, match="diameter"):
        handle(tmp_path, dict(edit, patch={"layer:main:*.marker_diameter_pt": 0.2}))


def standard(root, kind):
    if kind == "path":
        return build(pathway(root))
    if kind == "rose":
        return build(rose(root))
    if kind == "surface":
        return build(response(root))
    if kind == "paired":
        return build(
            request(
                root, "Sample,Before (V),After (V)\nA,4,2\nB,3,5\n", marks="dumbbell", low=1, high=2
            )
        )
    if kind in ("box", "cloud"):
        return build(distribution(root, density=kind == "cloud"))
    if kind == "radar":
        axes = [
            dict(name=k, unit=u, scale_min=0, scale_max=10, direction="higher_is_better")
            for k, u in zip(("Mass", "Force", "Depth"), ("g", "N", "mm"), strict=True)
        ]
        panel = dict(
            name="Fig1a", table="p", rule_id="performance_radar", axes=axes, panel_size="120x55"
        )
        return make(
            root, {"p": "Sample,Mass (g),Force (N),Depth (mm)\nA,6,3,8\nB,2,4,7\n"}, [panel]
        )[1][0]
    rule, rows = {
        "bar": ("crystal_mass_fraction", "Sample,Crystal mass fraction (%)\nA,12\nB,30\n"),
        "tensile": ("tensile_curve", "Strain (%),Stress (MPa)\n0,0\n1,8\n2,11\n3,4\n"),
        "sweep": (
            "dma_temperature_sweep",
            "Temperature (°C),Storage modulus (MPa)\n20,1010\n50,700\n75,220\n90,80\n",
        ),
    }[kind]
    p = root / "example.csv"
    p.write_text(rows)
    return build(
        dict(
            rule_id=rule,
            source=str(p),
            x=0,
            y=1,
            **(dict(reference_lines=[dict(axis="y", value=6)]) if kind == "tensile" else {}),
        )
    )


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as worker:
        yield worker


@pytest.mark.parametrize(
    "kind",
    ["tensile", "sweep", "bar", "box", "path", "paired", "radar", "rose", "cloud", "surface"],
)
def test_vector_ink(tmp_path, kind, renderer):
    fig = standard(tmp_path, kind)
    ir = figure.compile_plot(fig)
    publication.render(fig, tmp_path, False, renderer, svg=True)
    svg = ElementTree.parse(tmp_path / "figure.svg")
    widths = {
        round(float(node.get("stroke-width")), 4)
        for node in svg.iter()
        if node.get("stroke-width")
        and node.get("stroke") != "none"
        and float(node.get("stroke-width")) > 0
    }
    pen = set()
    for ext in ("svg", "pdf"):
        with pymupdf.open(tmp_path / f"figure.{ext}") as doc:
            pen.update(round(d["width"], 4) for d in geometry(doc[0]) if d["color"])
    assert widths and pen
    assert {v for v in widths | pen if min(abs(v - w) for w in (0.5, 0.75, 1)) > 0.02} == set(), (
        widths,
        pen,
    )
    for layer in ir["views"][0]["layers"]:
        for mark in layer["marks"]:
            style = mark["style"]
            if mark["type"] == "point":
                assert 2 * style["marker_size_pt"] + style["marker_line_width_pt"] == pytest.approx(
                    2.4 if kind in ("cloud", "box") else 3.8, abs=0.02
                )


def test_native_marker_spans(tmp_path, renderer):
    from sciplot_core.plot_grammar.styles import POINT_MARKERS

    for marker in POINT_MARKERS:
        fig = build(dict(line(tmp_path), marks="point"))
        point = fig["spec"]["views"][0]["layers"][0]["marks"][0]
        point["style"].update(marker=marker, marker_color="#B52461")
        out = tmp_path / marker
        out.mkdir()
        publication.render(fig, out, False, renderer, svg=True)
        for ext in ("svg", "pdf"):
            with pymupdf.open(out / f"figure.{ext}") as doc:
                glyphs = [
                    d
                    for d in geometry(doc[0])
                    if d["color"] == pytest.approx((181 / 255, 36 / 255, 97 / 255))
                ]
            assert len(glyphs) == 3, marker
            assert [outer(g) for g in glyphs] == pytest.approx([3.8] * 3, abs=0.02), marker


def test_specimen_outer_diameter_uses_its_own_pen(tmp_path):
    from sciplot_core.study.preferences import style

    fig = standard(tmp_path, "box")
    view = fig["spec"]["views"][0]
    assert style(view, fig, "marker_diameter_pt", 3.2)
    marks = [m for layer in view["layers"] for m in layer["marks"] if m["type"] == "point"]
    assert marks
    for m in marks:
        assert m["style"]["marker_line_width_pt"] == 0.5
        assert m["style"]["marker_size_pt"] == pytest.approx(1.35)


DATA = Path(__file__).resolve().parent / "data"
RELEASE = json.loads((DATA / "cases.json").read_bytes())


@pytest.mark.parametrize("case", RELEASE, ids=lambda c: c["id"])
def test_all_rule_exports(tmp_path, renderer, case):
    """Inspect both native page streams after transforms, including marker outlines."""
    request = dict(case["figure"], name="Plot")
    config = {}
    if "paper" in request:
        from copy import deepcopy

        config["paper"] = deepcopy(request.pop("paper"))
        for table in config["paper"]["tables"].values():
            table["source"] = str(DATA / "prepared" / table["source"])
    else:
        request["source"] = str(DATA / "prepared" / request["source"])
    doc = project.new()
    service.assemble(doc, config, [request])
    (panel,) = doc["figures"]
    publication.render(panel, tmp_path, False, renderer, svg=True)
    counts = {}
    for ext in ("pdf", "svg"):
        with pymupdf.open(tmp_path / f"figure.{ext}") as export:
            paths = geometry(export[0])
            markers = [outer(m) for m in dots(paths)]
            assert all(close(d, 3.8) or close(d, 2.4) for d in markers), (ext, markers)
            if "point" in case["marks"]:
                assert markers, ext
            elif case["marks"] == ["line"]:
                assert not markers, (ext, markers)
            counts[ext] = len(markers)
    assert counts["pdf"] == counts["svg"]


def test_legacy_writer_requires_a_frozen_theme(tmp_path, renderer, monkeypatch):
    req = dict(line(tmp_path), marks="line")
    with pytest.raises(ValueError, match="archived v4"):
        publication.render(build(req), tmp_path, False, renderer, svg=True, archive_svg_format="2")
    v4 = registry.contract_binding("sciplot-house-style-v4")
    monkeypatch.setattr(themes, "active", lambda doc, cache: v4)
    panel = build(req)
    for version in ("2", None):
        out = tmp_path / str(version)
        out.mkdir()
        publication.render(panel, out, False, renderer, svg=True, archive_svg_format=version)
        root = ElementTree.parse(out / "figure.svg").getroot()
        assert root.get("data-sciplot-svg") == (version or "5")
        assert any("textLength" in n.attrib for n in root.iter()) == bool(version)
    assert (tmp_path / "2/figure.pdf").read_bytes() == (tmp_path / "None/figure.pdf").read_bytes()
