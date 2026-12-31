"""Visible encodings and the perceptual math behind the Study preflight."""

from copy import deepcopy

import pytest

from sciplot_core.current import color_review
from sciplot_core.study import handle
from test_view_graph import make, synthetic


@pytest.mark.parametrize(
    "a,b,expected",
    [
        ((50, 2.6772, -79.7751), (50, 0, -82.7485), 2.0425),
        ((50, 0, 0), (50, -1, 2), 2.3669),
        ((50, 2.49, -0.001), (50, -2.49, 0.0009), 7.1792),
        ((50, 2.49, -0.001), (50, -2.49, 0.0011), 7.2195),
        ((50, 2.5, 0), (73, 25, -18), 27.1492),
    ],
)
def test_sharma_wu_dalal_reference_pairs(a, b, expected):
    from sciplot_core.current.accessibility_review import delta_e00

    assert delta_e00(a, b) == pytest.approx(expected, abs=5e-5)
    assert delta_e00(b, a) == pytest.approx(expected, abs=5e-5)
    assert delta_e00(a, a) == 0


def pair(root, a="#ff0000", b="#00a000"):
    req = synthetic(root)["column"]
    req["samples"]["A"]["color"] = a
    req["samples"]["B"]["color"] = b
    return req


def collisions(doc, fig, *, code="cvd_indistinguishable_series"):
    original = deepcopy(fig)
    rows = color_review.review(fig, doc)["soft_warnings"]
    assert fig == original
    return [row for row in rows if row["code"] == code]


@pytest.mark.parametrize(
    "a,b,mode",
    [
        ("#ff0000", "#00a000", "deuteranopia"),
        ("#ff0000", "#006f00", "protanopia"),
        ("#00ff00", "#00f09a", "tritanopia"),
        ("#ff0000", "#0080ff", "grayscale"),
    ],
)
def test_distinct_modes_and_safe_black_white(tmp_path, a, b, mode):
    doc, fig = make(pair(tmp_path, a, b))
    color = collisions(doc, fig)
    gray = collisions(doc, fig, code="grayscale_indistinguishable_series")
    if mode == "grayscale":
        assert not color
        [warning] = gray
    else:
        [warning] = color
        assert mode in warning["vision_modes"] and "grayscale" not in warning["vision_modes"]
        assert warning["min_delta_e00"] < 9.5
    assert "preserve" in warning["suggestion"].lower() and "line styles" in warning["suggestion"]
    assert warning["view_id"] == "view:main"
    assert warning["layers"] == ["layer:main:a", "layer:main:b"]
    assert bool(gray) is (mode != "protanopia")
    if gray:
        [hint] = gray
        assert hint["vision_modes"] == ["grayscale"] and hint["delta_l_star"] < 10
        assert hint["layers"] == warning["layers"]
    safe = make(pair(tmp_path, "#000000", "#ffffff"))
    assert not collisions(*safe) and not collisions(
        *safe, code="grayscale_indistinguishable_series"
    )


@pytest.mark.parametrize("encoding", ["line", "point", "mixed", "fit", "band", "hidden", "guide"])
def test_only_real_redundant_encoding_exempts_a_pair(tmp_path, encoding):
    req = pair(tmp_path, "#ee0000", "#ee0000")
    req.pop("shared_legend")
    doc, fig = make(req)
    [view] = fig["spec"]["views"]
    left, right = view["layers"]
    [same] = collisions(doc, fig)
    assert same["vision_modes"] == ["deuteranopia", "protanopia", "tritanopia"]
    if encoding == "line":
        left["marks"][0]["style"]["line_style"] = "dash"
        right["marks"][0]["style"]["line_style"] = "dashed"
        assert collisions(doc, fig)
        right["marks"][0]["style"]["line_style"] = "solid"
    elif encoding in ("point", "mixed"):
        for layer in view["layers"]:
            if encoding == "point":
                layer["marks"].clear()
            layer["marks"].append(
                dict(
                    type="point",
                    id=layer["id"] + ":p",
                    style=dict(marker="circle", marker_color="#ff0000"),
                )
            )
        assert collisions(doc, fig)
        right["marks"][-1]["style"]["marker"] = "square"
    elif encoding in ("fit", "band"):
        fig["sources"][1]["series_role"] = encoding
        assert collisions(doc, fig)
        fig["sources"][1]["sample_id"] = right["sample_id"] = "A"
    elif encoding == "hidden":
        right["visible"] = False
    else:
        right["role"] = "guide"
    assert not collisions(doc, fig)


def test_direct_labels_and_category_positions(tmp_path):
    req = pair(tmp_path)
    req.pop("shared_legend")
    view = req["views"][0]
    view.pop("ticks")
    view.pop("limits")
    view["waterfall"] = {}
    assert not collisions(*make(req))
    doc, fig = make(synthetic(tmp_path)["hidden"])
    bar = fig["spec"]["views"][1]
    for layer in bar["layers"]:
        if layer["visible"]:
            layer["marks"][0]["style"]["fill_color"] = "#33aa33"
    assert any(w["view_id"] == "view:bar" for w in collisions(doc, fig))
    bar["axes"][0]["tick_labels_visible"] = True
    assert not any(w["view_id"] == "view:bar" for w in collisions(doc, fig))


def test_transparent_polygon_uses_visible_edge(tmp_path):
    doc, fig = make(pair(tmp_path, "#000000", "#ffffff"))
    for layer in fig["spec"]["views"][0]["layers"]:
        [mark] = layer["marks"]
        mark.update(
            type="polygon",
            style=dict(
                fill_color=mark["style"]["line_color"], fill_opacity=0, border_color="#123456"
            ),
        )
    assert collisions(doc, fig)
    mark["style"]["border_width_pt"] = 0
    assert not collisions(doc, fig)


def test_study_advisory_does_not_block_proposal(tmp_path, study_home):
    handle(tmp_path, dict(op="init"))
    req = pair(tmp_path / "prepared")
    for binding in req["bindings"].values():
        binding["source"] = "prepared/curve.csv"
    for op in ["preflight", "propose"]:
        result = handle(tmp_path, dict(op=op, kind="create", figures=[req]))
        if op == "preflight":
            assert result["status"] == "ready"
        else:
            assert result["layout_ok"]
        hints = result["soft_warnings"]["Fig1a"]
        assert any("deuteranopia" in w.get("vision_modes", []) for w in hints)
        assert any(w["code"] == "grayscale_indistinguishable_series" for w in hints)


def test_default_mcp_keeps_color_evidence_and_one_pending_solid_pair(tmp_path, study_home):
    from sciplot_core.current import figure
    from sciplot_core.study import Study, app_resource
    from test_entrypoint_parity import stdio

    paper = Study(tmp_path)
    paper.init("Contrast")
    panel = pair(tmp_path / "prepared")
    for binding in panel["bindings"].values():
        binding["source"] = "prepared/curve.csv"
    req = dict(kind="create", figures=[panel])
    check, submit = stdio(
        tmp_path, [("study_preflight", dict(req, measure=True)), ("study_propose", req)]
    )
    assert check["structuredContent"]["measured"] == ["Fig1a"]
    assert check["structuredContent"]["status"] == "ready"
    draft = submit["structuredContent"]
    [review] = app_resource.view(paper)["reviews"]
    assert draft["status"] == "pending" and draft["proposal_id"] == review["proposal_id"]
    assert not paper.file.exists()
    doc, record = paper.review_document(draft["proposal_id"], "Fig1a")
    layers = figure.compile_plot(doc["figures"][0])["views"][0]["layers"]
    styles = [layer["marks"][0]["style"] for layer in layers]
    assert [(s["line_style"], s["line_color"]) for s in styles] == [
        ("solid", "#ff0000"),
        ("solid", "#00a000"),
    ]
    full = record["panels"]["Fig1a"]["receipt"]["soft_warnings"]
    assert review["panels"]["Fig1a"]["soft_warnings"] == full
    colors = [row for row in full if "vision_modes" in row]
    assert [r["vision_modes"] for r in colors] == [["deuteranopia"], ["grayscale"]]
    assert "CVD-safe palette" in colors[0]["suggestion"]
    assert "lightness contrast in grayscale" in colors[1]["suggestion"]
    for reply in (check, submit):
        rows = reply["structuredContent"]["soft_warnings"]["Fig1a"]
        facts = [r for r in rows if "vision_modes" in r]
        assert [{k: v for k, v in r.items() if k != "message"} for r in facts] == colors
        [note] = [r["message"] for r in facts if "message" in r]
        assert "Review only" in note and "resubmit a pending proposal" in note
    assert check["content"][0]["text"].count(note) == 1
    text = submit["content"][0]["text"]
    assert "CVD advisory" in text and "Gray advisory" in text


def test_repeated_color_advice_preserves_pairs_and_full_receipts(tmp_path):
    from sciplot_core.study.mcp_results import warning_summary

    doc, fig = make(pair(tmp_path))
    rows = color_review.review(fig, doc)["soft_warnings"]
    full = {"Left": rows, "Right": list(reversed(rows))}
    before = deepcopy(full)
    summary = warning_summary(full)
    assert full == before
    for name, warnings in full.items():
        expected = [w for w in warnings if "vision_modes" in w]
        actual = [w for w in summary[name] if "vision_modes" in w]
        assert [w["layers"] for w in actual] == [w["layers"] for w in expected]
        assert [w["vision_modes"] for w in actual] == [w["vision_modes"] for w in expected]
    suggestions = [
        w["suggestion"] for group in summary.values() for w in group if "suggestion" in w
    ]
    assert suggestions == [w["suggestion"] for w in rows if "vision_modes" in w]
