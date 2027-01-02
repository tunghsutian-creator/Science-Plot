"""Both review surfaces must switch frozen inks without resampling observations."""

import json
from urllib.error import HTTPError

import pytest

from sciplot_core.current import figure, linked
from sciplot_core.rendering_contract import contract_value, palettes
from sciplot_core.study import Study, mcp
from test_preferences_recipes import accept, run
from test_study_integrity import INITIAL, panel
from test_study_workbench import request, running
from test_view_graph import synthetic

pytestmark = pytest.mark.usefixtures("study_home")


def app(root, action, **data):
    result = mcp.call(
        root, None, dict(name="sciplot_app", arguments=dict(action=action, paper=str(root), **data))
    )
    assert not result["isError"], result
    return result["structuredContent"]


def files(root):
    return {p.name: p.read_bytes() for p in (root / "figures").iterdir() if p.is_file()}


def line_colors(fig):
    return [
        m["style"]["line_color"].upper()
        for layer in figure.compile_plot(fig)["views"][0]["layers"]
        for m in layer["marks"]
        if m["type"] == "line"
    ]


def initial(root):
    run(root, "init")
    (root / "prepared/in.csv").write_text(INITIAL)
    graph = synthetic(root / "prepared")["column"]
    for entry in graph["bindings"].values():
        entry["source"] = "prepared/curve.csv"
    graph["samples"]["A"].pop("color")
    graph["samples"]["B"]["color"] = "#BA1358"
    return accept(
        root,
        run(
            root,
            "propose",
            kind="create",
            paper_config=dict(palette=["#112233", "#554433"]),
            figures=[graph, panel("Fig1b"), panel("Fig1c", "Z")],
        ),
    )


def test_web_palette_review_locks_rejection_rollback_and_append(tmp_path):
    original = initial(tmp_path)
    run(tmp_path, "context", lock="Fig1a")
    prior = files(tmp_path)
    with running(tmp_path) as server:

        def web(route, **data):
            with request(server, route, data if data else None) as response:
                return json.load(response)

        state = web("state")
        assert (
            state["palette"] == ["#112233", "#554433"] and state["palettes"] == palettes.catalog()
        )
        args = dict(palette="control_plus_cobalt", base_generation=state["generation"])
        for bad in (
            dict(args, palette="bad"),
            dict(args, base_generation="0" * 64),
            dict(palette=args["palette"]),
        ):
            with pytest.raises(HTTPError):
                web("palette", **bad)
        assert not web("state")["reviews"]
        draft = web("palette", **args)
        assert sorted(draft["panels"]) == ["Fig1b", "Fig1c"]
        assert files(tmp_path) == prior and Study(tmp_path).document()[0] == original
        web("proposal/" + draft["proposal_id"] + "/reject", reason="test")
        assert files(tmp_path) == prior
        draft = web("palette", **args)
        web("proposal/" + draft["proposal_id"] + "/accept", restore_missing=False)
        updated = Study(tmp_path).document()[0]
        assert updated["figures"][0] == original["figures"][0]
        assert updated["paper"]["palette"] == args["palette"]
        for old, new in zip(original["figures"], updated["figures"], strict=True):
            assert figure.token(old)["scientific_hash"] == figure.token(new)["scientific_hash"]
        assert line_colors(updated["figures"][1]) == ["#1E2229"]
        assert all((prior[k] == v) == k.startswith("Fig1a") for k, v in files(tmp_path).items())
        with pytest.raises(HTTPError):
            web("palette", **args)
        state = web("state")
        undo = web(
            "history/" + state["history"][0]["id"] + "/rollback",
            base_generation=state["generation"],
        )
        web("proposal/" + undo["proposal_id"] + "/accept", restore_missing=False)
        assert Study(tmp_path).document()[0] == original and files(tmp_path) == prior
        web("proposal/" + web("palette", **args)["proposal_id"] + "/accept", restore_missing=False)
    more = accept(tmp_path, run(tmp_path, "propose", kind="create", figures=[panel("Fig1d")]))
    assert line_colors(more["figures"][-1]) == ["#1E2229"]


def test_app_switch_preserves_explicit_color_and_can_undo(tmp_path):
    original = initial(tmp_path)
    state = app(tmp_path, "view")
    assert (
        state["palettes"] == palettes.catalog() and state["palette"] == original["paper"]["palette"]
    )
    draft = app(
        tmp_path, "palette", base_generation=state["generation"], palette="refined_bright_8"
    )
    assert len(draft["panels"]) == 3 and Study(tmp_path).document()[0] == original
    app(tmp_path, "accept", proposal_id=draft["proposal_id"])
    updated = Study(tmp_path).document()[0]
    assert line_colors(updated["figures"][0]) == ["#1F242B", "#BA1358"]
    for old, new in zip(original["figures"], updated["figures"], strict=True):
        assert figure.token(old)["scientific_hash"] == figure.token(new)["scientific_hash"]
        assert contract_value("palette.id", new["spec"]["rendering_contract"]) == "refined_bright_8"
    state = app(tmp_path, "view")
    undo = app(
        tmp_path, "rollback", history_id=state["palette_undo"], base_generation=state["generation"]
    )
    app(tmp_path, "accept", proposal_id=undo["proposal_id"])
    assert Study(tmp_path).document()[0] == original


def test_locked_linked_profile_and_shared_sample_order(tmp_path):
    run(tmp_path, "init")
    (tmp_path / "prepared/trace.csv").write_text(
        "Sample,Strain (%),Tensile stress (MPa)\nZ,1,2\nZ,2,3\nA,1,5\nA,2,7\n"
    )
    paper = dict(
        tables=dict(t=dict(source="prepared/trace.csv", layout="records", samples=["Z", "A"]))
    )
    figures = [
        dict(name=n, rule_id="tensile_curve", table="t", panel_size="90x55", legend=False)
        for n in ("Fig1a", "Fig1b")
    ]
    original = accept(
        tmp_path, run(tmp_path, "propose", kind="create", figures=figures, paper_config=paper)
    )
    run(tmp_path, "context", lock="Fig1a")
    for name in ("control_plus_crimson", "refined_bright_8"):
        draft = app(
            tmp_path, "palette", base_generation=Study(tmp_path).document()[1], palette=name
        )
        updated = accept(tmp_path, draft)
        assert updated["figures"][0] == original["figures"][0]
        assert line_colors(updated["figures"][1]) == palettes.swatches(name)[:2]
        linked.preflight(updated)
        assert [
            updated["paper"]["samples"][s]["color"].upper() for s in ["Z", "A"]
        ] == palettes.swatches(name)[:2]


def test_layer_override_and_lock_after_preview(tmp_path):
    from sciplot_core.current import project

    run(tmp_path, "init")
    (tmp_path / "prepared/t.csv").write_text("Time (s),Signal (V),Other (V)\n0,1,2\n1,2,3\n2,3,4\n")
    spec = dict(
        name="Fig1a",
        rule_id="ordinary_xy",
        panel_size="90x55",
        marks="line",
        legend=False,
        series=[
            dict(source="prepared/t.csv", x=0, y=i, y_quantity="Signal", label=str(i))
            for i in (1, 2)
        ],
    )
    doc = accept(tmp_path, run(tmp_path, "propose", kind="create", figures=[spec]))
    layer = doc["figures"][0]["spec"]["views"][0]["layers"][1]
    doc = accept(
        tmp_path,
        run(
            tmp_path,
            "propose",
            kind="adjust",
            panel="Fig1a",
            patch={layer["id"] + ".line_color": "#952273"},
        ),
    )
    generation = project.generation(doc)
    draft = app(tmp_path, "palette", base_generation=generation, palette="nature_npg")
    run(tmp_path, "context", lock="Fig1a")
    with pytest.raises(ValueError, match="Locked"):
        accept(tmp_path, draft)
    assert Study(tmp_path).document()[0] == doc
    run(tmp_path, "context", unlock="Fig1a")
    changed = accept(tmp_path, draft)
    assert line_colors(changed["figures"][0]) == ["#E64B35", "#952273"]
    assert changed["figures"][0]["datasets"] == doc["figures"][0]["datasets"]


def test_mcp_brief_omits_drawer_defaults_only_in_focus_text(tmp_path):
    from sciplot_core.study import mcp_results

    run(tmp_path, "init")
    for args in ({}, {"scope": "full"}):
        reply = mcp.call(tmp_path, None, dict(name="sciplot_study_brief", arguments=args))
        data = reply["structuredContent"]
        text = json.loads(reply["content"][0]["text"])
        assert data["journal"] == "house" and text["figure_count"] == 0
        if args:
            assert data["palettes"] == palettes.catalog()
            assert text == data
        else:
            assert not {"palettes", "journal", "panels"} & text.keys()
        changed = mcp_results.review_answer(dict(data, journal="nature", palette="nature_npg"))
        text = json.loads(changed["content"][0]["text"])
        assert text["journal"] == "nature" and text["palette"] == "nature_npg"


def test_web_approved_personal_palette(tmp_path):
    from sciplot_core.study import preferences

    original = initial(tmp_path)
    with running(tmp_path) as server:
        args = dict(
            level="personal",
            action="set",
            palette="control_plus_crimson",
            base_generation=Study(tmp_path).document()[1],
        )
        with request(server, "preferences", args) as response:
            draft = json.load(response)
        assert "palette" not in preferences.personal()["defaults"]
        with request(
            server, "proposal/" + draft["proposal_id"] + "/accept", dict(restore_missing=False)
        ):
            pass
        assert preferences.personal()["defaults"] == dict(palette=args["palette"])
        assert Study(tmp_path).document()[0] == original
