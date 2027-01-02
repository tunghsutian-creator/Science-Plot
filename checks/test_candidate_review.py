"""Unaccepted drawings have their own verified geometry, annotation queue and review ID."""

import json

import pytest

from sciplot_core.current import project
from sciplot_core.study import Study, proposals
from test_entrypoint_parity import stdio, study
from test_workbench_3_0 import ADJUST, op, seed
from test_workbench_daemon import create

pytestmark = pytest.mark.usefixtures("study_home")


def pin(root, key, name="Fig1b", text="widen", **args):
    op(
        root,
        "context",
        proposal_id=key,
        selected_panel=name,
        add_pin=dict(text=text, x=0.5, y=0.3, target="axis:main:y"),
        **args,
    )


def queue(root):
    return op(root, "brief", scope="revision_queue")["revision_queue"]


def test_direct_revision_uses_focus_and_exact_pending_identity_without_pins(tmp_path):
    from sciplot_core.study import mcp

    def call(tool, **args):
        reply = mcp.call(tmp_path, None, dict(name="sciplot_" + tool, arguments=args))
        assert not reply["isError"], reply["structuredContent"]
        return reply["structuredContent"]

    # Simulate an author selecting an accepted panel, without any annotation.
    initial = seed(tmp_path)
    op(tmp_path, "accept", proposal_id=initial["proposal_id"])
    op(tmp_path, "context", selected_panel="Fig1b")
    accepted = Study(tmp_path).file.read_bytes()
    brief = call("study_brief")
    panel = brief["context"]["selected_panel"]
    assert panel == "Fig1b" and not brief["pending_proposals"]
    assert not brief["context"]["panel_pins"]
    request = dict(kind="adjust", panel=panel, patch={"panel.size": "90x55"})
    first = call("study_propose", **request)

    def candidates():
        brief = call("study_brief")
        ids = {p["proposal_id"] for p in brief["pending_proposals"] if panel in p["panels"]}
        return ids, brief["context"]["selected_proposal"]

    ids, focus = candidates()
    assert ids == {first["proposal_id"]} and focus is None
    [unique] = ids
    request.update(proposal_id=unique, patch={"panel.size": "120x55"})
    assert call("study_preflight", **request, measure=True)["status"] == "ready"
    updated = call("study_propose", **request)
    assert updated["supersedes"] == unique and updated["status"] == "pending"

    # Two drafts of the same panel have no implicit winner. Use the author's choice.
    other = call(
        "study_propose",
        kind="adjust",
        panel=panel,
        patch={"panel.size": "90x55"},
        base_generation=brief["generation"],
    )
    assert candidates() == ({updated["proposal_id"], other["proposal_id"]}, None)
    op(tmp_path, "context", selected_proposal=updated["proposal_id"])
    ids, focus = candidates()
    assert focus in ids and focus == updated["proposal_id"]
    assert call("panel_inspect", panel=panel, proposal_id=focus)["size_mm"] == [120, 55]
    final = call(
        "study_propose",
        kind="adjust",
        panel=panel,
        proposal_id=focus,
        patch={"panel.size": "150x55"},
    )
    assert final["status"] == "pending" and final["supersedes"] == focus
    assert candidates() == ({final["proposal_id"], other["proposal_id"]}, final["proposal_id"])
    assert call("panel_inspect", panel=panel, proposal_id=other["proposal_id"])["size_mm"] == [
        90,
        55,
    ]
    assert Study(tmp_path).file.read_bytes() == accepted and queue(tmp_path) == []


def test_unaccepted_roundtrip(tmp_path):
    root = tmp_path
    q = seed(root)
    key = q["proposal_id"]
    pin(root, key)
    pin(root, key, text="retain")
    pin(root, key, "Fig1c", text="other panel")
    before = queue(root)
    assert [row["panel"] for row in before] == ["Fig1b", "Fig1c"]
    a, b = before[0]["pins"]
    assert before[0]["proposal_id"] == key and a["at_mm"] == [30, 16.5]
    assert a["resolved_target"]["config"]
    request = dict(**ADJUST, proposal_id=key, resolve_pins=[a["id"]])
    prior = Study(root)
    files = {p: p.read_bytes() for p in prior.meta.rglob("*") if p.is_file()}
    details, brief, check = stdio(
        root,
        [
            ("panel_inspect", dict(panel="Fig1b", proposal_id=key, detail="full")),
            ("study_brief", dict(scope="revision_queue")),
            ("study_preflight", dict(**request, measure=True)),
        ],
    )
    assert details["structuredContent"]["size_mm"] == [60, 55]
    assert json.loads(brief["content"][0]["text"])["revision_queue"][0]["proposal_id"] == key
    assert brief["structuredContent"]["revision_queue"] == before
    assert check["structuredContent"]["status"] == "ready"
    assert {p: p.read_bytes() for p in prior.meta.rglob("*") if p.is_file()} == files
    result = stdio(root, [("study_propose", request)])[0]["structuredContent"]
    new = result["proposal_id"]
    assert new != key and result["supersedes"] == key and result["status"] == "pending"
    assert result["resolved_annotations"] == 1
    archive = prior.meta / "history/resolved-candidates.json"
    saved = json.loads(archive.read_bytes())[0]
    assert saved["proposal_id"] == key and saved["successor"] == new
    assert [p["id"] for p in saved["panel_pins"]["Fig1b"]] == [a["id"]]
    assert not prior.file.exists() and not list((root / "figures").iterdir())
    assert [p["proposal_id"] for p in op(root, "brief")["pending_proposals"]] == [new]
    latest = proposals.load(prior, new)
    assert latest["panels"]["Fig1b"]["after_size"] == "120x55"
    assert all("plate" not in g for g in latest["grid"])
    for name in ("Fig1a", "Fig1c"):
        assert latest["panels"][name]["receipt"] == q["panels"][name]["receipt"]
    left = queue(root)
    assert all(row["proposal_id"] == new for row in left)
    assert [p["id"] for p in left[0]["pins"]] == [b["id"]]
    assert left[0]["pins"][0]["at_mm"] == [60, 16.5]
    with pytest.raises(ValueError):
        op(root, "accept", proposal_id=key)
    third = study(
        root,
        op="propose",
        kind="adjust",
        panel="Fig1b",
        patch={"panel.size": "90x55"},
        proposal_id=new,
    )
    assert not prior.file.exists() and [r["panel"] for r in queue(root)] == ["Fig1c"]
    study(root, op="accept", proposal_id=third["proposal_id"])
    assert study(root, op="inspect", panel="Fig1b")["size_mm"] == [90, 55]
    assert len(queue(root)) == 1 and "proposal_id" not in queue(root)[0]
    assert [item["proposal_id"] for item in json.loads(archive.read_bytes())] == [new, key]


def test_same_name_isolation_and_rejection(tmp_path):
    root = tmp_path
    first = seed(root)
    op(root, "accept", proposal_id=first["proposal_id"])
    op(
        root,
        "context",
        selected_panel="Fig1b",
        note="published",
        add_pin=dict(x=0.1, y=0.2, text="original"),
    )
    initial = queue(root)
    key = op(root, "propose", **ADJUST)["proposal_id"]
    check = op(root, "preflight", **ADJUST)
    assert check["status"] == "blocked"
    [issue] = check["issues"]
    assert issue["code"] == "ambiguous_review"
    options = {c.get("proposal_id"): c for c in issue["choices"]}
    assert options[key]["repair"] == dict(proposal_id=key)
    assert options[None]["repair"] == dict(base_generation=first["generation"])
    other = op(root, "propose", **ADJUST, **options[None]["repair"])["proposal_id"]
    pin(root, key, note="candidate")
    pin(root, other, text="separate")
    rows = queue(root)
    assert rows[0] == initial[0] and len(rows) == 3
    by_id = {row["proposal_id"]: row for row in rows[1:]}
    assert by_id[key]["panel_notes"] == "candidate"
    assert by_id[key]["pins"][0]["at_mm"] == [60, 16.5]
    assert op(root, "brief", scope="focus")["revision_queue_summary"]["pin_count"] == 3
    op(root, "context", selected_proposal=key, selected_panel="Fig1b")
    [reply] = stdio(root, [("study_brief", {})])
    for data in reply["structuredContent"], json.loads(reply["content"][0]["text"]):
        chosen = next(row for row in data["pending_proposals"] if row["proposal_id"] == key)
        assert chosen["panel_pins"]["Fig1b"][0]["resolved_target"]["config"]
        assert chosen["panel_notes"] == {"Fig1b": "candidate"}
        assert all(
            secret not in json.dumps(data) for secret in ("published", "original", "separate")
        )
    with pytest.raises(ValueError, match="Choose one version"):
        op(root, "propose", **ADJUST)
    with pytest.raises(ValueError, match="resolve_pins"):
        op(
            root,
            "propose",
            kind="adjust",
            panel="Fig1b",
            patch={"panel.size": "90x55"},
            proposal_id=key,
            resolve_pins=[initial[0]["pins"][0]["id"]],
        )
    assert queue(root) == rows
    op(root, "reject", proposal_id=other)
    assert len(queue(root)) == 2
    updated = op(
        root,
        "propose",
        kind="adjust",
        panel="Fig1b",
        patch={"panel.size": "90x55"},
        proposal_id=key,
    )
    assert queue(root) == initial
    assert op(root, "inspect", panel="Fig1b")["size_mm"] == [60, 55]
    assert updated["panels"]["Fig1b"]["before_size"] == "60x55"
    op(root, "accept", proposal_id=updated["proposal_id"])
    assert op(root, "inspect", panel="Fig1b")["size_mm"] == [90, 55]
    assert not queue(root)


def test_candidate_identity_and_integrity(tmp_path, monkeypatch):
    from sciplot_core.study.panel_points import panel_points
    from sciplot_core.study.server import Sidebar

    root = tmp_path
    draft = op(root, "propose", **create(root))
    key = draft["proposal_id"]
    folder = Study(root).proposals / key
    with pytest.raises(project.Conflict):
        pin(root, key, "Fig1a", base_generation="stale")
    with pytest.raises(ValueError, match="target"):
        op(
            root,
            "context",
            proposal_id=key,
            selected_panel="Fig1a",
            add_pin=dict(x=0.1, y=0.2, target="bad", text="x"),
        )
    assert not queue(root)
    request = dict(
        paper=str(root), proposal_id=key, panel="Fig1a", base_generation=draft["generation"]
    )
    vector = op(root, "app", action="vector", **request)
    assert "data-view-id" in vector["svg"]
    assert op(root, "app", action="panel_points", **request)["layers"]
    session = Study(root, view=Sidebar())
    decode = proposals.candidate_document
    calls = []

    def count_reads(*args):
        calls.append(key)
        return decode(*args)

    monkeypatch.setattr(proposals, "candidate_document", count_reads)
    for offset in (0, 1):
        page = panel_points(session, "Fig1a", draft["generation"], offset, key)
        assert page["layers"]
    assert calls == [key]
    svg = next((folder / "figures").glob("*.svg"))
    svg.write_bytes(svg.read_bytes() + b" ")
    with pytest.raises((ValueError, project.Conflict)):
        op(root, "app", action="vector", **request)
    (folder / "candidate.sciplot").write_bytes(b"corrupt")
    with pytest.raises((ValueError, project.Conflict)):
        panel_points(session, "Fig1a", draft["generation"], 0, key)
    with pytest.raises((ValueError, project.Conflict)):
        pin(root, key, "Fig1a")
    assert not Study(root).file.exists()


def test_candidate_interrupted_and_concurrent(tmp_path, monkeypatch):
    root = tmp_path
    q = seed(root)
    key = q["proposal_id"]
    pin(root, key)
    before = queue(root)
    with pytest.raises(ValueError):
        op(root, "propose", **dict(ADJUST, edits={"Fig1b": {"bad.target": 42}}), proposal_id=key)
    assert queue(root) == before
    real = proposals.previews.render

    def edit(*args, **kwargs):
        if not getattr(edit, "done", False):
            edit.done = True
            op(
                root,
                "context",
                proposal_id=key,
                selected_panel="Fig1b",
                update_pin=dict(id=before[0]["pins"][0]["id"], text="newer"),
            )
        return real(*args, **kwargs)

    monkeypatch.setattr(proposals.previews, "render", edit)
    updated = op(root, "propose", **ADJUST, proposal_id=key)
    assert queue(root)[0]["pins"][0]["text"] == "newer"
    assert queue(root)[0]["proposal_id"] == updated["proposal_id"]
    assert not (Study(root).meta / "history/resolved-candidates.json").exists()


def test_implicit_target_rechecked_on_publication(tmp_path, monkeypatch):
    request = create(tmp_path)
    draft = op(tmp_path, "propose", **request)
    study = Study(tmp_path)
    key = draft["proposal_id"]
    pin(tmp_path, key, "Fig1a")
    original = queue(tmp_path)
    from sciplot_core.study import review_edit

    publish = review_edit.replace

    def competing(*args):
        op(tmp_path, "propose", **request)
        return publish(*args)

    monkeypatch.setattr(review_edit, "replace", competing)
    with pytest.raises(ValueError, match="Choose one version"):
        op(tmp_path, "propose", kind="adjust", panel="Fig1a", patch={"panel.size": "90x55"})
    assert queue(tmp_path) == original and len(proposals.listing(study, pending=True)) == 2
    assert (
        proposals.pending(study, key)["generation"] == draft["generation"]
        and not study.file.exists()
    )


def test_candidate_rollback_after_swap(tmp_path, monkeypatch):
    root = tmp_path
    draft = op(root, "propose", **create(root))
    key = draft["proposal_id"]
    pin(root, key, "Fig1a")
    study = Study(root)
    before = {p: p.read_bytes() for p in study.meta.rglob("*") if p.is_file()}
    swap = proposals.os.replace

    def interrupt(source, target):
        if source == study.proposals / key:
            raise OSError("interrupted")
        return swap(source, target)

    monkeypatch.setattr(proposals.os, "replace", interrupt)
    req = dict(kind="adjust", proposal_id=key, panel="Fig1a", patch={"panel.size": "90x55"})
    with pytest.raises(OSError, match="interrupted"):
        op(root, "propose", **req)
    assert before == {p: p.read_bytes() for p in study.meta.rglob("*") if p.is_file()}
    assert not study.file.exists() and queue(root)[0]["proposal_id"] == key
    (root / "prepared/example.csv").write_text("X,Y\n1,5\n2,6\n3,9\n")
    with pytest.raises(project.Conflict, match="changed"):
        op(root, "propose", **req)
    assert queue(root)[0]["proposal_id"] == key


def test_candidate_box_and_projection_after_resize(tmp_path):
    root = tmp_path
    draft = op(root, "propose", **create(root))
    key = draft["proposal_id"]
    box = dict(
        kind="box",
        text="zoom",
        x=0.5,
        y=0.5,
        box=[0.25, 0.25, 0.75, 0.75],
        box_mm=[15, 13.75, 30, 27.5],
        targets_in_box=["axis:main:y"],
        target="view:main",
        data_box=dict(view_id="main", x=[1, 2], y=[2, 3]),
        view_relative_box=dict(view_id="main", box=[0.2, 0.2, 0.3, 0.3]),
    )
    op(root, "context", proposal_id=key, selected_panel="Fig1a", add_pin=box)
    focus, detail = stdio(
        root, [("study_brief", {}), ("panel_inspect", dict(panel="Fig1a", detail="full"))]
    )
    for data in focus["structuredContent"], json.loads(focus["content"][0]["text"]):
        [candidate] = data["pending_proposals"]
        [review] = candidate["panel_pins"]["Fig1a"]
        assert review["box_mm"] == box["box_mm"] and review["resolved_target"]["config"]
        assert "axis:main:y" in candidate["edit_targets"]["Fig1a"]["limits"]
    assert detail["structuredContent"]["proposal_id"] == key
    result = op(
        root,
        "propose",
        kind="adjust",
        panel="Fig1a",
        patch={"panel.size": "90x55"},
        resolve_pins=[],
    )
    new = result["proposal_id"]
    ctx = op(root, "brief")["context"]
    pin = ctx["proposal_annotations"][new]["panel_pins"]["Fig1a"][0]
    assert pin["box_mm"] == [22.5, 13.75, 45, 27.5]
    assert (
        pin["data_box"] == box["data_box"] and pin["view_relative_box"] == box["view_relative_box"]
    )
    assert queue(root)[0]["pins"][0]["box_mm"] == pin["box_mm"]
    assert not (Study(root).meta / "history/resolved-candidates.json").exists()


def test_large_receipt_still_identifies_successor(monkeypatch, tmp_path):
    from sciplot_core.study import mcp_results

    monkeypatch.setattr(mcp_results, "BUDGET", 4096)
    keys = dict(
        proposal_id="b" * 32,
        supersedes="a" * 32,
        revised_panels=["Fig1b"],
        status="pending",
        resolved_annotations=3,
        focus_panel="Fig1b",
    )
    receipt = mcp_results.answer(dict(**keys, panels={"Fig1a": "list" * 2000}))
    result = mcp_results.bounded(receipt, "propose", None, paper=str(tmp_path))
    assert all(result["structuredContent"][k] == v for k, v in keys.items())


def test_lightbox_selection_survives_a_separate_brief_and_never_uses_the_title(tmp_path):
    from urllib.error import HTTPError
    from test_study_workbench import running, request
    from test_preferences_recipes import new_project, plot, run, call

    new_project(tmp_path)
    req = dict(kind="create", figures=[plot()], title="Same")
    a, b = (run(tmp_path, "propose", **req) for _ in range(2))
    with running(tmp_path) as server:

        def select(**fields):
            return json.load(request(server, "context", dict(base_generation=None, **fields)))

        def focus():
            ctx = call(tmp_path, "study_brief")["context"]
            return ctx["selected_proposal"], ctx["selected_panel"]

        key = a["proposal_id"]
        select(selected_proposal=key)
        assert focus() == (key, None)
        select(selected_proposal=key, selected_panel="Fig1a")
        assert focus() == (key, "Fig1a")
        with pytest.raises(HTTPError):
            select(selected_proposal=b["proposal_id"], selected_panel="Fig1b")
        assert focus() == (key, "Fig1a")
        select(selected_proposal=b["proposal_id"])
        assert focus() == (b["proposal_id"], None)
        select(selected_proposal=key, selected_panel="Fig1a")
        run(tmp_path, "reject", proposal_id=key)
        assert focus() == (None, None)


def test_inherited_note_recheck_only_when_data_or_scales_change(tmp_path):
    req = create(tmp_path)
    original = op(tmp_path, "propose", **req, note="Full range shown.")
    wider = op(
        tmp_path,
        "propose",
        kind="adjust",
        panel="Fig1a",
        patch={"panel.size": "75x55"},
        proposal_id=original["proposal_id"],
    )
    assert "check_inherited_note" not in wider
    panel = dict(req["figures"][0], limits={"x": [0, 5]})
    revised = op(
        tmp_path, "propose", kind="replace", figures=[panel], proposal_id=wider["proposal_id"]
    )
    assert revised["check_inherited_note"] == ["Fig1a"]
    assert revised["note"] == original["note"]
    assert revised["proposal_id"] == op(tmp_path, "brief")["pending_proposals"][0]["proposal_id"]
