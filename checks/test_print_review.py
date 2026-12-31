"""Print advice is visible at both entry points and never changes the approval rules."""

from pathlib import Path

import pytest

from sciplot_core.current import color_review, figure, project, publication, service
from sciplot_core.current.planning import prepare as handle
from sciplot_core.study import Study, app_resource, brief, handle as study
from test_view_graph import make


def example(root):
    source = root / "area.csv"
    source.write_text("X,Y\n0,0\n2,0\n1,1\n")
    return dict(
        name="Fig1a",
        panel_size="195x145",
        bindings={"area": dict(source=str(source), sample_id="S")},
        samples={"S": dict(color="#316992")},
        views=[
            dict(
                id="panel",
                limits=dict(x=[-0.5, 2.5], y=[-0.3, 1.3]),
                layers=[
                    dict(
                        binding_id="area",
                        mappings=dict(x=0, y=1),
                        marks=[dict(type="polygon", style=dict(fill_opacity=0.4))],
                    )
                ],
            )
        ],
    )


def check_advice(items):
    assert len(items) == 4
    by_code = {item["code"]: item for item in items}
    canvas = by_code["nonstandard_canvas"]
    assert [canvas["width_mm"], canvas["height_mm"]] == [195, 145]
    assert canvas["suggested_sizes_mm"] == [[60, 55], [90, 55], [120, 55], [120, 112.5], [120, 110]]
    ratio = by_code["small_type_ratio"]
    assert ratio["type_height_ratio"] == pytest.approx(7 * 25.4 / 72 / 145)
    assert ratio["reference_ratio"] == 0.02
    sample = by_code["off_palette_color"]
    assert sample["palette_id"] == "refined_bright_8"
    assert sample["color"] == "#316992"
    assert set(sample["channels"]) == {"fill_color", "border_color"}
    assert sample["source"] == "figure.samples"
    assert sample["sample_id"] == "S" and sample["view_id"] == "view:panel"
    opacity = by_code["polygon_fill_opacity"]
    assert opacity["default_opacity"] == 0.34
    assert opacity["fill_opacity"] == 0.4 and opacity["maximum_opacity"] == 0.45
    assert opacity["mark_id"] == sample["mark_id"]


def test_plan_and_export_keep_custom_style(tmp_path):
    req = example(tmp_path)
    out = tmp_path / "out"
    with publication.worker() as worker:
        planned = handle("-", dict(op="plan", figures=[req]), renderer=worker)
        assert planned["ready"], planned
        [panel] = planned["figures"]
        check_advice(panel["soft_warnings"])
        drawn = handle(
            "-", dict(op="draw", plan=planned["plan"], figures=[req], out=str(out)), renderer=worker
        )
    [row] = drawn["figures"]
    assert row["soft_warnings"] == panel["soft_warnings"]
    assert [row["width_mm"], row["height_mm"]] == [195, 145]
    doc, _ = project.read(out / "Paper.sciplot")
    [fig] = doc["figures"]
    assert figure.compile_plot(fig)["ir_hash"] == panel["measurement"]["ir_hash"]
    assert color_review.review(fig, doc)["soft_warnings"] == row["soft_warnings"]
    [view] = req["views"]
    [layer] = view["layers"]
    [mark] = layer["marks"]
    mark["style"]["fill_opacity"] = 0.4501
    invalid = handle("-", dict(op="plan", figures=[req]))
    assert not invalid["ready"] and "opacity" in str(invalid["issues"])


@pytest.mark.parametrize(
    "size",
    [
        "60x55",
        "90x55",
        "89.375x55",
        "120x110",
        "180x110",
        "180.01x110",
        "120x110.01",
        "120x112.5",
        "120x112.51",
    ],
)
def test_paper_range_and_explicit_paint(tmp_path, size):
    req = example(tmp_path)
    req["panel_size"] = size
    req.pop("samples")
    req["bindings"]["area"].pop("sample_id")
    [view] = req["views"]
    [layer] = view["layers"]
    [mark] = layer["marks"]
    mark["style"] = dict(fill_color="#C11FCC")
    doc, fig = make(req)
    rows = color_review.review(fig, doc)["soft_warnings"]
    ink = rows.pop()
    assert ink["code"] == "off_palette_color" and ink["source"] == "mark override"
    assert ink["channels"] == ["fill_color"] and ink["color"] == "#c11fcc"
    expected = ["nonstandard_canvas"] if size in {"180.01x110", "120x112.51"} else []
    assert [r["code"] for r in rows] == expected


def test_review_uses_frozen_palette(tmp_path, study_home):
    profile = Path.home() / ".sciplot/styles/Journal.json"
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text('{"extends":"default","palette.colors":["#316992"]}')
    req = example(tmp_path)
    req["panel_size"] = "90x55"
    [view] = req["views"]
    [layer] = view["layers"]
    layer["marks"] = ["polygon"]
    doc = project.new()
    [fig], _, _ = service.assemble(doc, dict(paper=dict(theme="Journal")), [req])
    req["samples"]["S"]["color"] = "#222222"
    [other], _, _ = service.assemble(project.new(), dict(paper=dict(theme="Journal")), [req])
    profile.unlink()
    assert not color_review.review(fig, doc)["soft_warnings"]
    [warning] = color_review.review(other, doc)["soft_warnings"]
    assert warning["palette_id"] == "Journal" and warning["color"] == "#222222"


def test_review_accept_and_deliver(tmp_path, study_home):
    study(tmp_path, dict(op="init"))
    req = example(tmp_path / "prepared")
    req["bindings"]["area"]["source"] = "prepared/area.csv"
    proposal = study(tmp_path, dict(op="propose", kind="create", figures=[req]))
    assert proposal["layout_ok"] and not proposal.get("layout_issues")
    advice = proposal["soft_warnings"]
    check_advice(advice["Fig1a"])
    paper = Study(tmp_path)
    [review] = app_resource.view(paper)["reviews"]
    assert review["panels"]["Fig1a"]["soft_warnings"] == advice["Fig1a"]
    study(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    assert (
        brief(paper, focus=True)["soft_warnings"]
        == app_resource.view(paper)["soft_warnings"]
        == advice
    )
    assert study(tmp_path, dict(op="deliver"))["verified"] == 1


def test_default_proposal_and_focus_keep_palette_facts_and_optional_advice(tmp_path, study_home):
    from test_entrypoint_parity import stdio
    from test_mcp_results import parsed

    paper = Study(tmp_path)
    paper.init("Palette")
    req = example(tmp_path / "prepared")
    req["bindings"]["area"]["source"] = "prepared/area.csv"
    plain = dict(req, name="Fig1b", bindings={"area": dict(source="prepared/area.csv")})
    plain.pop("samples")
    [reply] = stdio(tmp_path, [("study_propose", dict(kind="create", figures=[req, plain]))])
    key = reply["structuredContent"]["proposal_id"]
    study(tmp_path, dict(op="accept", proposal_id=key))
    focus, full = stdio(tmp_path, [("study_brief", {}), ("study_brief", dict(scope="full"))])
    all_notes = full["structuredContent"]["soft_warnings"]
    assert all_notes == app_resource.view(paper)["soft_warnings"]
    assert {w["code"] for w in all_notes["Fig1b"]} == {
        "small_type_ratio",
        "nonstandard_canvas",
        "polygon_fill_opacity",
    }
    original = all_notes["Fig1a"]
    check_advice(original)
    [ink] = [w for w in original if w["code"] == "off_palette_color"]
    for result in (reply, focus):
        assert parsed(result)["soft_warnings"] == {"Fig1a": ["Palette advisory"]}
        [fact] = result["structuredContent"]["soft_warnings"]["Fig1a"]
        assert fact["code"] == ink["code"] and fact["palette_id"] == ink["palette_id"]
        assert fact["layers"] == [ink["layer_id"]]
        assert fact["marks"] == {ink["mark_id"]: dict.fromkeys(ink["channels"], ink["color"])}
        assert "paper_config.palette" in fact["message"] and "Review only" in fact["message"]
        assert "resubmit a pending proposal" in fact["message"]


def test_native_preflight_and_submission_keep_science_journal_and_dpi(tmp_path, study_home):
    from PIL import Image
    from test_entrypoint_parity import stdio
    from test_perceptual_review import curve
    from test_proposal_preflight import image_panel

    paper = Study(tmp_path)
    paper.init("Print")
    folder = tmp_path / "prepared"
    trace = curve(folder, [1, 2] * 5 + [3] * 20 + [97])
    trace["bindings"]["trace"]["source"] = "prepared/signal.csv"
    Image.new("RGB", (120, 100), "green").save(folder / "img.png")
    req = dict(
        kind="create",
        paper_config=dict(journal="nature"),
        figures=[trace, image_panel("Image", "img.png")],
    )
    pre, submit = stdio(
        tmp_path, [("study_preflight", dict(req, measure=True)), ("study_propose", req)]
    )
    [review] = app_resource.view(paper)["reviews"]
    rows = {name: p["soft_warnings"] for name, p in review["panels"].items()}
    assert {w["code"] for w in rows["Trace"]} == {
        "clamped_constant_tail",
        "compressed_dynamic_range",
        "journal_canvas",
    }
    assert {w["code"] for w in rows["Image"]} == {"journal_canvas", "low_print_dpi"}
    assert pre["structuredContent"]["status"] == "ready"
    assert pre["structuredContent"].get("soft_warnings") == rows
    assert submit["structuredContent"]["soft_warnings"] == rows
