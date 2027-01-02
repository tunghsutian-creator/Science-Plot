"""Read the final stroke of each measured sample, including the second formulation."""

from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

import pymupdf
import pytest

from benchmarks.sciplot_bench import raw_checks
from benchmarks.sciplot_bench.vector_ink import check_continuous_pdf, check_solid_svg, rgb
from sciplot_core.current import figure, project, service, themes
from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.rendering_contract import palettes
from sciplot_core.study import Study, previews, proposals
from test_study_consistency import crossing
from test_workbench_3_0 import op

pytestmark = pytest.mark.usefixtures("study_home")


def drawings(root, count=8):
    requests = []
    for rule in ("tensile_curve", "dsc_curve", "rheology_stress_relaxation"):
        temp = root / "prepared" / rule
        temp.mkdir()
        req = crossing(temp, rule, count, n=55)
        req["name"] = rule
        for row in req["series"]:
            row["source"] = str(Path(row["source"]).relative_to(root))
        if rule == "dsc_curve":
            req["endotherm"] = "up"
        requests.append(req)
    return requests


def traces(f):
    return [
        m["style"]
        for layer in figure.compile_plot(f)["views"][0]["layers"]
        for m in layer["marks"]
        if m["type"] == "line"
    ]


def measured(paths, palette):
    return [p for p in paths if p["rect"].width > 45 and rgb(p["color"] or p["fill"]) in palette]


@pytest.mark.parametrize("palette", [row["id"] for row in palettes.catalog()])
def test_measured_lines_are_solid_in_both_vectors(tmp_path, palette):
    store = Study(tmp_path)
    store.init()
    draft = op(
        tmp_path, "propose", kind="create", paper=dict(palette=palette), figures=drawings(tmp_path)
    )
    doc, _ = proposals.candidate_document(store, draft)
    assert len(doc["figures"]) == 3
    for f in doc["figures"]:
        styles = traces(f)
        assert len(styles) == 8 and all(s["line_style"] == "solid" for s in styles)
        inks = {s["line_color"].lower() for s in styles}
        assert inks == {c.lower() for c in palettes.swatches(palette)[:8]}
        for ext in ("pdf", "svg"):
            raw = (
                proposals.artifact(store, draft, f["name"], "figures")
                if ext == "pdf"
                else proposals.candidate_svg(store, draft, f["name"])
            )
            with pymupdf.open(stream=raw, filetype=ext) as vector:
                paths = measured(vector[0].get_drawings(), inks)
                assert len(paths) == len(styles)
                assert {rgb(p["color"] or p["fill"]) for p in paths} == inks
                if ext == "svg":
                    check_solid_svg(ET.fromstring(raw), inks)
                else:
                    for path in paths:
                        check_continuous_pdf(path)
                assert all(p["dashes"] in (None, "", "[] 0") for p in paths), (
                    palette,
                    f["name"],
                    ext,
                )
    assert not store.file.exists()


def test_authored_dash_survives_palette_switch_and_reopen(tmp_path):
    study = Study(tmp_path)
    study.init()
    req = drawings(tmp_path, 3)[0]
    p = op(
        tmp_path, "propose", kind="create", paper=dict(palette="control_plus_cobalt"), figures=[req]
    )
    doc, _ = proposals.candidate_document(study, p)
    f = doc["figures"][0]
    layer = f["declaration"]["views"][0]["layers"][1]["id"]
    q = op(
        tmp_path,
        "propose",
        proposal_id=p["proposal_id"],
        kind="adjust",
        panel=f["name"],
        patch={f"{layer}.line_style": "dashed"},
    )
    doc, _ = proposals.candidate_document(study, q)
    ink = traces(f)[1]["line_color"].lower()
    with pytest.raises(AssertionError, match="Dashed measurement"):
        check_solid_svg(ET.fromstring(proposals.candidate_svg(study, q, f["name"])), {ink})
    pdf = proposals.artifact(study, q, f["name"], "figures")
    with pymupdf.open(stream=pdf, filetype="pdf") as vector:
        [path] = measured(vector[0].get_drawings(), {ink})
        with pytest.raises(AssertionError, match="measurement"):
            check_continuous_pdf(path)
    for entry in palettes.catalog():
        themes.switch_palette(doc, entry["id"], [])
        replay, _ = project.unpack(project.pack(doc)[0])
        fig = replay["figures"][0]
        assert [s["line_style"] for s in traces(fig)] == ["solid", "dashed", "solid"]
        assert f["datasets"] == fig["datasets"]


def test_roles_and_benchmark_rejection(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text("Strain (%),Tensile stress (MPa),Fit,Base\n0,0,1,0\n1,4,5,1\n2,7,8,1\n")
    req = dict(
        name="Control",
        rule_id="tensile_curve",
        source=str(source),
        x=0,
        series=[
            dict(y=1, label="M"),
            dict(y=2, label="M (fit)", series_role="fit"),
            dict(y=3, label="Base", series_role="baseline"),
        ],
    )
    doc = project.new()
    [fig], _, _ = service.assemble(doc, dict(paper=dict(palette="control_plus_cobalt")), [req])
    assert [s["line_style"] for s in traces(fig)] == ["solid", "dashed", "dotted"]
    # Without a matching measurement, never guess between the fit and baseline.
    ambiguous = dict(req, series=req["series"][1:], line_width_pt=1.4)
    with pytest.raises(DocumentError, match="Multiple roles") as error:
        service.assemble(project.new(), {}, [ambiguous])
    [issue] = error.value.issues
    assert issue["field"] == "line_width_pt"
    assert set(issue["expected"]) == {"fit", "baseline"}
    assert all(len(ids) == 1 for ids in issue["expected"].values())
    current = project.new()
    [fig], _, _ = service.assemble(
        current, dict(paper=dict(palette="nature_npg")), [crossing(tmp_path, "tensile_curve", 3)]
    )
    ir = figure.compile_plot(fig)
    colors = {
        s["sample_id"]: m["line_color"].lower()
        for s, m in zip(fig["sources"], traces(fig), strict=True)
    }
    raw_checks.layers(fig, ir, colors)
    bad = deepcopy(ir)
    bad["views"][0]["layers"][1]["marks"][0]["style"]["line_style"] = "dashed"
    with pytest.raises(AssertionError, match="line_style"):
        raw_checks.layers(fig, bad, colors)


def test_legacy_ink_is_replayed_but_not_copied_to_new_panels(tmp_path):
    from sciplot_core.rendering_contract.profiles import freeze_properties
    from sciplot_core.rendering_contract.registry import require_binding

    doc = project.new()
    req = crossing(tmp_path, "tensile_curve", 3)
    [fig], _, _ = service.assemble(doc, dict(paper=dict(palette="control_plus_cobalt")), [req])
    spec = fig["spec"]
    spec["rendering_contract"] = freeze_properties(
        require_binding(spec["rendering_contract"]),
        "control_plus_cobalt",
        {"line.style_sequence": ["solid", "dashed", "solid"]},
    )
    original = deepcopy(fig)
    assert traces(fig)[1]["line_style"] == "dashed"
    [new], _, _ = service.assemble(doc, {}, [dict(req, name="New")])
    assert fig == original and traces(fig)[1]["line_style"] == "dashed"
    assert all(s["line_style"] == "solid" for s in traces(new))
    themes.switch_palette(doc, "refined_bright_8", [])
    for panel in previews.panels(doc).values():
        assert all(s["line_style"] == "solid" for s in traces(panel))


def test_new_study_uses_distinct_hues_without_changing_measured_strokes(tmp_path):
    study = Study(tmp_path)
    study.init()
    req = drawings(tmp_path, 4)[0]
    draft = op(tmp_path, "propose", kind="create", figures=[req])
    doc, _ = proposals.candidate_document(study, draft)
    assert doc["paper"]["palette"] == "refined_bright_8"
    styles = traces(doc["figures"][0])
    assert [s["line_color"].upper() for s in styles] == palettes.swatches("refined_bright_8")[:4]
    assert {s["line_style"] for s in styles} == {"solid"}


def test_series_strokes_reach_legend_vectors_and_replay(tmp_path):
    study = Study(tmp_path)
    study.init()
    req = drawings(tmp_path, 4)[0]
    req["legend"] = True
    for row, pattern in zip(req["series"], ["solid", "dashed", "dotted", "dashdot"], strict=True):
        row["linestyle" if pattern == "dashed" else "line_style"] = pattern
    draft = op(tmp_path, "propose", kind="create", figures=[req])
    doc, _ = proposals.candidate_document(study, draft)
    [fig] = doc["figures"]
    expected = ["solid", "dashed", "dotted", "dash-dot"]
    assert [s["line_style"] for s in traces(fig)] == expected
    svg = ET.fromstring(proposals.candidate_svg(study, draft, fig["name"]))
    dashes = []
    for style in traces(fig):
        ink = style["line_color"].lower()
        paths = [p for p in svg.iter() if p.get("stroke", "").lower() == ink]
        assert len(paths) >= 2
        patterns = {p.get("stroke-dasharray") for p in paths}
        assert len(patterns) == 1
        dashes.append(patterns.pop())
    assert dashes[0] is None and len(set(dashes)) == 4
    themes.switch_palette(doc, "nature_npg", [])
    replay, _ = project.unpack(project.pack(doc)[0])
    assert [s["line_style"] for s in traces(replay["figures"][0])] == expected


@pytest.mark.parametrize(
    "options", [dict(line_style="hidden"), dict(line_style="solid", linestyle="dotted")]
)
def test_invalid_or_duplicate_series_stroke(tmp_path, options):
    req = crossing(tmp_path, "tensile_curve", 2)
    req["series"][0].update(options)
    with pytest.raises(ValueError, match="line_style"):
        service.assemble(project.new(), {}, [req])


def test_named_binding_stroke_is_presentation_only(tmp_path):
    source = tmp_path / "record.csv"
    source.write_text("Strain (%),Tensile stress (MPa)\n0,0\n1,4\n2,6\n")
    binding = dict(source=str(source), x=0, y=1, sample_id="A", series_role="fit")
    req = dict(
        name="Fit",
        bindings={"trace": binding},
        views=[dict(id="main", rule_id="tensile_curve", bindings=["trace"])],
    )
    [before], _, _ = service.assemble(project.new(), {}, [req])
    binding["line_style"] = "solid"
    [after], _, _ = service.assemble(project.new(), {}, [req])
    assert traces(before)[0]["line_style"] == "dashed"
    assert traces(after)[0]["line_style"] == "solid"
    assert figure.token(before)["scientific_hash"] == figure.token(after)["scientific_hash"]


def test_linked_stroke_and_frozen_palette_on_append(tmp_path, monkeypatch):
    source = tmp_path / "curves.csv"
    source.write_text("Sample,Strain (%),Tensile stress (MPa)\nA,0,1\nA,1,2\nB,0,4\nB,1,2\n")
    palette = "control_plus_cobalt"
    paper = dict(palette=palette, tables=dict(t=dict(source=str(source), layout="records")))
    req = dict(
        name="FromTable",
        rule_id="tensile_curve",
        groups=[
            dict(table="t", samples=["A"]),
            dict(table="t", samples=["B"], linestyle="dashdot"),
        ],
    )
    doc = project.new()
    with monkeypatch.context() as m:
        m.setitem(palettes.SWATCHES, palette, "#1E2229 #12355B #1F5AA6 #2682B4")
        service.assemble(doc, dict(paper=paper), [req])
    old, _ = project.unpack(project.pack(doc)[0])
    assert [s["line_style"] for s in traces(old["figures"][0])] == ["solid", "dash-dot"]
    req = crossing(tmp_path, "tensile_curve", 1)
    service.assemble(old, dict(paper=dict(samples=dict(M0={}))), [req])
    assert old["paper"]["samples"]["M0"]["color"] == "#1F5AA6"
    themes.switch_palette(old, "refined_bright_8", [])
    assert [s["line_color"] for s in traces(old["figures"][0])] == ["#1f242b", "#2b5c8f"]


@pytest.mark.parametrize("named", [False, True])
def test_broad_pen_scopes_to_measurements_and_keeps_local_fit_override(tmp_path, named):
    path = tmp_path / "curves.csv"
    path.write_text("Strain (%),Tensile stress (MPa),Fit,Base\n0,0,1,0\n1,4,5,1\n2,7,8,1\n")
    series = [
        dict(y=1, label="M"),
        dict(y=2, label="F", series_role="fit"),
        dict(y=3, label="B", series_role="baseline"),
    ]
    if named:
        bindings = {s["label"]: dict(s, source=str(path), x=0) for s in series}
        layers = [dict(binding_id=k, marks="line") for k in bindings]
        view = dict(id="main", rule_id="tensile_curve", layers=layers)
        req = dict(name="Mixed", bindings=bindings, views=[view])
        scope = view
    else:
        req = dict(name="Mixed", source=str(path), x=0, rule_id="tensile_curve", series=series)
        scope = req

    def draw():
        [fig], _, _ = service.assemble(project.new(), {}, [req])
        return fig

    original = draw()
    scope["line_width_pt"] = 1.7
    adjusted = draw()
    assert traces(adjusted)[0]["line_width_pt"] == 1.7
    assert traces(adjusted)[1:] == traces(original)[1:]
    if named:
        layers[1]["marks"] = [dict(type="line", style=dict(line_width_pt=1.3))]
    else:
        series[1]["line_width_pt"] = 1.3
    local = draw()
    assert traces(local)[1]["line_width_pt"] == 1.3
    assert traces(local)[1]["line_style"] == "dashed"
    assert traces(local)[2] == traces(original)[2]
    assert figure.token(original)["scientific_hash"] == figure.token(local)["scientific_hash"]
    assert original["datasets"] == local["datasets"]
