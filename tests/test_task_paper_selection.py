"""One explicit group selection freezes existing paper version guards locally."""

from pathlib import Path
import json
from types import SimpleNamespace

import pytest

from sciplot_core import task_storage
from sciplot_core import task_paper_selection as selection, task_papers as paper
from sciplot_core.cli.parsers import build_parser
from sciplot_core.cli.task_paper import dispatch_paper
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_group_storage import save_group
from sciplot_core.task_paper_contract import normalize_paper_request, paper_stem


_REGISTERED_VERSION = {"document_sha256": "a" * 64, "spec_sha256": "b" * 64}


@pytest.fixture
def group(tmp_path, monkeypatch):
    root = tmp_path / "group"
    root.mkdir()
    sources, children = [], {}
    for name in ("A", "B"):
        task_dir = root / "tasks" / name
        source = tmp_path / (name + ".csv")
        source.write_text("x,y\n1,2\n")
        sources.append({"id": name, "label": {"A": "回收组 / E/0", "B": "回收组 / E_0"}[name], "request": {"version": 1, "action": "create", "source": str(source)}})
        children[str(task_dir)] = {"status": "complete", "project": str(tmp_path / ("project-" + name))}
    state = {"kind": "sciplot_task_group", "version": 1, "group_dir": str(root),
             "request": {"version": 1, "title": "Current ordered group", "items": sources},
             "items": [{"id": item["id"], "label": item["label"], "status": "complete", "finished": True,
                        "steps": [{"task_dir": str(root / "tasks" / item["id"])}]} for item in sources]}
    save_group(root, state)
    monkeypatch.setattr(selection, "step_state", lambda step: children[step["task_dir"]])
    monkeypatch.setattr(selection, "observe_legacy_project", lambda _: SimpleNamespace(
        figures=[{"figure_id": "primary", "status": "ready", **_REGISTERED_VERSION}], require_current=lambda: None))
    saved = []
    monkeypatch.setattr(selection, "start_paper", lambda request, **options: saved.append((request, options)) or {"status": "complete"})
    monkeypatch.setattr(selection, "inspect_paper", lambda _: {"status": "complete", "ready_to_use": True})
    return root, state, children, saved


def test_default_order_and_explicit_item_order_capture_versions_once(group, tmp_path):
    root, _, _, saved = group
    assert selection.start_group_paper(root, out=tmp_path / "out", paper_dir=tmp_path / "paper")["status"] == "complete"
    assert [Path(item["project"]).name for item in saved[0][0]["items"]] == ["project-A", "project-B"]
    assert all(item["expected_version"] == _REGISTERED_VERSION for item in saved[0][0]["items"])
    assert [item["label"] for item in saved[0][0]["items"]] == ["回收组 / E/0", "回收组 / E_0"]
    selection.start_group_paper(root, out=tmp_path / "out2", paper_dir=tmp_path / "paper2", item_ids=["B", "A"])
    assert [Path(item["project"]).name for item in saved[-1][0]["items"]] == ["project-B", "project-A"]
    assert [item["label"] for item in saved[-1][0]["items"]] == ["回收组 / E_0", "回收组 / E/0"]
    items = normalize_paper_request(saved[-1][0], current_group=True)["items"]
    assert [item["group_item_id"] for item in items] == ["B", "A"]
    stems = [paper_stem(i, item) for i, item in enumerate(items, 1)]
    assert [stem.split("_")[0] for stem in stems] == ["001", "002"]
    assert all(stem.isascii() and all(ch.isalnum() or ch == "_" for ch in stem) for stem in stems)
    assert paper_stem(1, items[0]) == paper_stem(1, {**items[0], "label": "不同标题"})
    assert paper_stem(1, items[0]) != paper_stem(1, items[1])
    # Group capture seals full versions before writing the paper checkpoint.
    checkpoint = tmp_path / "paper-frozen"
    checkpoint.mkdir()
    for item in items:
        item["expected_version"].update(request_sha256="c" * 64, source_sha256="d" * 64)
    task_storage.save_paper_checkpoint(checkpoint, {"kind": "sciplot_task_paper", "version": 1,
                            "paper_dir": str(checkpoint), "request": {**saved[-1][0], "items": items},
                            "items": [{"stem": stem} for stem in stems]})
    assert task_storage.load_paper_checkpoint(checkpoint)["request"]["items"] == items
    with pytest.raises(TaskControlError, match="distinct existing group item IDs"):
        selection.start_group_paper(root, out=tmp_path / "out3", paper_dir=tmp_path / "paper3", item_ids=[])
    assert len(saved) == 2


@pytest.mark.parametrize("change", ["not_finished", "pending_child", "duplicate", "unknown"])
def test_incomplete_or_ambiguous_selection_never_reaches_paper(group, tmp_path, change):
    root, state, children, saved = group
    ids = None
    if change == "not_finished":
        state["items"][0]["finished"] = False
        save_group(root, state)
    elif change == "pending_child":
        children[next(iter(children))]["status"] = "needs_review"
    else:
        ids = ["A", "A"] if change == "duplicate" else ["missing"]
    with pytest.raises(TaskControlError):
        selection.start_group_paper(root, out=tmp_path / "out", paper_dir=tmp_path / "paper", item_ids=ids)
    assert not saved


def test_existing_checkpoint_reads_frozen_selection_without_group_recapture(group, tmp_path, monkeypatch):
    root, _, _, saved = group
    paper = tmp_path / "paper"
    paper.mkdir()
    out = tmp_path / "out"
    origin = {"kind": "current_group_selection", "group": str(root), "item_ids": None, "title": None, "out": str(out)}
    monkeypatch.setattr(selection, "load_paper_checkpoint", lambda _: {"selection_origin": {"request": origin}})
    monkeypatch.setattr(selection, "_inspect", lambda *_: {"status": "blocked", "recorded_status": "complete"})
    monkeypatch.setattr(selection, "load_group", lambda *_: pytest.fail("Retry must not recapture changed group"))
    assert selection.start_group_paper(root, out=out, paper_dir=paper)["recorded_status"] == "complete"
    assert not saved
    with pytest.raises(TaskControlError):
        selection.start_group_paper(root, out=out, paper_dir=paper, item_ids=["B"])


def test_shared_public_cli_routes_group_and_rejects_mixed_request_options(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(selection, "start_group_paper", lambda group, **kw: calls.append((group, kw)) or {"status": "complete"})
    args = build_parser().parse_args(["task", "paper", "start", "--group", str(tmp_path / "group"), "--out", str(tmp_path / "out"),
                                     "--paper-dir", str(tmp_path / "paper"), "--item-id", "B", "--item-id", "A", "--json"])
    assert dispatch_paper(args) == 0
    assert calls[0][1]["item_ids"] == ["B", "A"]
    assert json.loads(capsys.readouterr().out)["status"] == "complete"
    request = tmp_path / "request.json"
    request.write_text("{}")
    args = build_parser().parse_args(["task", "paper", "start", "--request", str(request), "--out", str(tmp_path / "out"), "--paper-dir", str(tmp_path / "paper")])
    with pytest.raises(ValueError, match="closed wire"):
        dispatch_paper(args)


def test_group_read_is_stable_and_creates_no_original_metadata(group, tmp_path):
    root, _, _, _ = group
    before = {str(path): path.read_bytes() for path in root.rglob('*') if path.is_file()}
    selection.start_group_paper(root, out=tmp_path / 'out', paper_dir=tmp_path / 'paper')
    assert before == {str(path): path.read_bytes() for path in root.rglob('*') if path.is_file()}
    assert not (root.parent / '.sciplot_session_locks').exists()


def test_group_change_during_capture_blocks_before_start(group, tmp_path, monkeypatch):
    root, _, _, saved = group
    monkeypatch.setattr(selection, "start_paper", paper.start_paper)
    monkeypatch.setattr(paper, "_validate_locations", lambda *_: None)
    monkeypatch.setattr(paper, "capture_publication", lambda *_: pytest.fail("A changed group cannot capture publication"))

    checkpoint, out = tmp_path / "paper", tmp_path / "out"
    for key in _REGISTERED_VERSION:
        monkeypatch.setattr(paper, "capture_selection", lambda project, figure_id, key=key: {
            "project": str(project), "figure_id": figure_id, "version": {**_REGISTERED_VERSION, key: "c" * 64},
        })
        with pytest.raises(TaskControlError) as changed:
            selection.start_group_paper(root, out=out, paper_dir=checkpoint)
        assert changed.value.reason_code == "paper_selection_changed"
        assert not checkpoint.exists() and not out.exists()

    def concurrent_change(project, figure_id):
        value = json.loads((root / "group.json").read_text())
        value["request"]["title"] = "concurrent external revision"
        (root / "group.json").write_text(json.dumps(value))
        return {"project": str(project), "figure_id": figure_id}

    monkeypatch.setattr(paper, "capture_selection", concurrent_change)
    with pytest.raises(ValueError, match="paper current group selection changed"):
        selection.start_group_paper(root, out=out, paper_dir=checkpoint)
    assert not saved and not checkpoint.exists() and not out.exists()


def test_only_multi_figure_projects_add_titles_or_necessary_stable_identity(group, tmp_path, monkeypatch):
    root, _, _, saved = group
    figures = [{"figure_id": "internal-A", "title": "实测曲线", "status": "ready", **_REGISTERED_VERSION},
               {"figure_id": "internal-B", "title": "参照", "status": "ready", **_REGISTERED_VERSION}]
    monkeypatch.setattr(selection, "observe_legacy_project",
                        lambda _: SimpleNamespace(figures=figures, require_current=lambda: None))
    selection.start_group_paper(root, out=tmp_path / "out", paper_dir=tmp_path / "paper", item_ids=["A"])
    assert [item["label"] for item in saved[-1][0]["items"]] == ["回收组 / E/0 · 实测曲线", "回收组 / E/0 · 参照"]
    figures[1]["title"] = "实测曲线"
    selection.start_group_paper(root, out=tmp_path / "out2", paper_dir=tmp_path / "paper2", item_ids=["A"])
    assert [item["label"] for item in saved[-1][0]["items"]] == ["回收组 / E/0 · internal-A", "回收组 / E/0 · internal-B"]
    refs = [["B", "internal-B"], ["A", "internal-A"], ["B", "internal-A"]]
    selection.start_group_paper(root, out=tmp_path / "out3", paper_dir=tmp_path / "paper3", figure_refs=refs)
    assert [(Path(item["project"]).name, item["figure_id"]) for item in saved[-1][0]["items"]] == [
        ("project-B", "internal-B"), ("project-A", "internal-A"), ("project-B", "internal-A")]
    assert saved[-1][1]["selection_origin"]["request"]["figure_refs"] == refs
    with pytest.raises(TaskControlError, match="distinct item/figure pairs") as duplicate:
        selection.start_group_paper(root, out=tmp_path / "out4", paper_dir=tmp_path / "paper4", figure_refs=[refs[0]] * 2)
    assert duplicate.value.reason_code == "paper_group_figures_invalid"




def test_first_group_completion_returns_fresh_owner_result_and_never_promotes_blocked(group, tmp_path, monkeypatch):
    root, _, _, _ = group
    checked = []
    current = {"status": "blocked", "recorded_status": "complete", "ready_to_use": False,
               "readiness_evaluated": True, "delivery_current": False,
               "readiness_scope": "Frozen package and selected source byte identities; no fresh native audit.",
               "blocker": {"reason_code": "paper_delivery_changed"}}
    monkeypatch.setattr(selection, "inspect_paper", lambda path: checked.append(path) or current)
    result = selection.start_group_paper(root, out=tmp_path / "out", paper_dir=tmp_path / "paper")
    assert result is current and result["ready_to_use"] is False
    assert checked == [tmp_path / "paper"]
    healthy = {"status": "complete", "recorded_status": "complete", "ready_to_use": True,
               "source_versions_current": True, "delivery_current": True, "readiness_evaluated": True,
               "readiness_scope": current["readiness_scope"]}
    monkeypatch.setattr(selection, "inspect_paper", lambda path: checked.append(path) or healthy)
    assert selection.start_group_paper(root, out=tmp_path / "healthy-out", paper_dir=tmp_path / "healthy-paper") is healthy
    source_drift = {**current, "delivery_current": True, "source_versions_current": False,
                    "blocker": {"reason_code": "paper_selection_changed"}}
    monkeypatch.setattr(selection, "inspect_paper", lambda path: source_drift)
    assert selection.start_group_paper(root, out=tmp_path / "source-out", paper_dir=tmp_path / "source-paper") is source_drift
    monkeypatch.setattr(selection, "start_paper", lambda *_, **__: {"status": "blocked", "blocker": {"reason_code": "paper_publication_changed"}})
    monkeypatch.setattr(selection, "inspect_paper", lambda *_: pytest.fail("An incomplete publication cannot acquire current delivery readiness"))
    assert selection.start_group_paper(root, out=tmp_path / "out2", paper_dir=tmp_path / "paper2")["status"] == "blocked"


def _saved_handle(child):
    handle = {"plot": child["project"], "plot_id": "plot:sealed", "plot_type": "ManagedPlot", "revision": 0}
    child["result"] = {"plot_objects": [handle]}
    return handle


def test_mixed_authority_lists_exact_members_before_any_publisher(group, tmp_path, monkeypatch):
    root, _, children, saved = group
    first = next(iter(children.values()))
    handle = _saved_handle(first)
    monkeypatch.setattr(selection, "start_managed_group_paper", lambda *a, **k: pytest.fail("Mixed selection cannot package"))
    monkeypatch.setattr(selection, "observe_plot_head", lambda *_: pytest.fail("Mixed selection cannot dispatch Managed reads"))
    paper, out = tmp_path / "paper", tmp_path / "out"
    with pytest.raises(TaskControlError) as broken:
        selection.start_group_paper(root, out=out, paper_dir=paper)
    assert broken.value.reason_code == "paper_group_mixed_authority"
    assert [item["authority"] for item in broken.value.repair["items"]] == ["ManagedPlot", "LegacyPlot"]
    assert broken.value.repair["items"][0]["plot"] == handle["plot"]
    assert not saved and not paper.exists() and not out.exists()


def test_managed_path_alias_cannot_duplicate_saved_figure(group, tmp_path, monkeypatch):
    from sciplot_core.project_lifecycle.errors import EngineError

    root, _, children, saved = group
    first, second = children.values()
    handle = _saved_handle(first)
    _saved_handle(second)["plot"] = str(Path(handle["plot"]).parent / "alias" / ".." / Path(handle["plot"]).name)
    monkeypatch.setattr(selection, "observe_plot_head", lambda _: {"document": {**handle, "revision": 2}})
    paper, out = tmp_path / "paper", tmp_path / "out"
    with pytest.raises(EngineError) as broken:
        selection.start_group_paper(root, out=out, paper_dir=paper)
    assert broken.value.reason_code == "managed_delivery_duplicate_plot"
    assert not saved and not paper.exists() and not out.exists()


def test_review_wire_selects_explicit_origins_and_exact_placed_occurrences(tmp_path):
    from copy import deepcopy
    from jsonschema import Draft202012Validator
    from sciplot_core.mcp_server.daily_schema_projection import discovery_tool
    from sciplot_core.mcp_server.schemas import tool_definitions
    from sciplot_core.task_paper_contract import normalize_archive_paper_request

    page = {"project_id": "one", "page_id": "main", "generation": "saved", "revision": 0,
            "member_sha256": "a" * 64}
    formats = ["pdf", "tiff_300", "source_data"]
    chooser = {"prior_label": "Same_Old_Name", "page_id": "main"}
    req = {"version": 1, "mode": "review", "title": "Revised issue", "project_file": "study.sciplot",
           "expected_project_id": "one", "out": "new-delivery",
           "reuse_issues": {"z": {"paper_dir": "review-z", "review_id": "b" * 64, "delivery_dir": "moved/z"},
                            "a": {"paper_dir": "review-a", "review_id": "c" * 64, "delivery_dir": "moved/a"}},
           "items": [{"kind": "panel", "panel_id": "data", "policy": "exact", "expected_page": page,
                      "label": "Placed", "formats": formats,
                      "reuse_from": {**chooser, "issue_id": "z", "panel_id": "data"}},
                     {"kind": "page", "policy": "current", "expected_page": page,
                      "label": "Complete", "formats": formats, "reuse_from": {**chooser, "issue_id": "a"}}]}
    result = normalize_archive_paper_request(req, base_dir=tmp_path)
    assert result["items"] == req["items"]
    assert list(result["reuse_issues"]) == ["a", "z"]
    assert result["reuse_issues"]["a"]["delivery_dir"] == str(tmp_path / "moved/a")
    assert result["reuse_issues"]["z"]["paper_dir"] == str(tmp_path / "review-z")
    [entry] = [discovery_tool(tool) for tool in tool_definitions("daily") if tool.name == "sciplot_paper_start"]
    wire = entry.input_schema["properties"]["request"]
    assert set(wire["properties"]) >= {"reuse_issue", "reuse_issues"}
    validator = Draft202012Validator(entry.input_schema)
    validator.validate({"request": req})
    for field in ("paper_dir", "review_id", "delivery_dir"):
        missing = deepcopy(req)
        del missing["reuse_issues"]["z"][field]
        errors = validator.iter_errors({"request": missing})
        assert any(error.validator == "required" and list(error.absolute_path) == ["request", "reuse_issues", "z"]
                   and field in error.validator_value for error in errors)

    mixed = {**req, "reuse_issue": {"paper_dir": "original", "review_id": "d" * 64}}
    with pytest.raises(TaskControlError) as mode:
        normalize_archive_paper_request(mixed, base_dir=tmp_path)
    assert mode.value.reason_code == "invalid_paper_request"

    legacy = mixed.copy()
    legacy.pop("reuse_issues")
    legacy["items"] = [{**req["items"][1], "reuse_from": chooser}]
    legacy = normalize_archive_paper_request(legacy, base_dir=tmp_path)
    assert legacy["reuse_issue"]["paper_dir"] == str(tmp_path / "original")
    assert "reuse_issues" not in legacy

    for field, value in (("issue_id", "unknown"), ("panel_id", "neighbour"), ("page_id", "elsewhere")):
        wrong = deepcopy(req)
        wrong["items"][0]["reuse_from"][field] = value
        with pytest.raises(TaskControlError) as refusal:
            normalize_archive_paper_request(wrong, base_dir=tmp_path)
        assert refusal.value.reason_code == "paper_prior_issue_scope"

    for formats in (["pdf"], ["pdf", "source_data"], ["pdf", "tiff_300"]):
        subset = deepcopy(req)
        subset["items"][0]["formats"] = formats
        assert normalize_archive_paper_request(subset, base_dir=tmp_path)["items"][0]["formats"] == formats
    missing_pdf = deepcopy(req)
    missing_pdf["items"][0]["formats"] = ["source_data"]
    with pytest.raises(TaskControlError) as disallowed:
        normalize_archive_paper_request(missing_pdf, base_dir=tmp_path)
    assert disallowed.value.reason_code == "invalid_paper_request"
