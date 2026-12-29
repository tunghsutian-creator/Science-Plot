"""Read the final stroke of each measured sample, including the second formulation."""

from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

import pymupdf
import pytest

from benchmarks.sciplot_bench import raw_checks
from benchmarks.sciplot_bench.vector_ink import check_continuous_pdf, check_solid_svg, rgb
from sciplot_core.current import figure, project, service, themes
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
