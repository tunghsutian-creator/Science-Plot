"""Selected archive Save As never silently copies an unrelated scientific original."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_save_as import save_project_file_as
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, project_file_summary


@pytest.fixture
def shared_study(tmp_path):
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.project_commands import PreparedSource
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_managed_group import project_file_create_managed_group
    from sciplot_core.task_semantic_contract import validate_intent
    from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan

    raw = tmp_path.resolve() / "acquisitions.xlsx"
    book = Workbook()
    book.remove(book.active)
    for title, values in (("A", [1, 3]), ("B", [-1, 7]), ("unselected sheet", [88, 99])):
        sheet = book.create_sheet(title)
        sheet.append(("Temperature (C)", "Heat Flow (W/g)"))
        sheet.append((55, values[0]))
        sheet.append((61, values[1]))
    book.save(raw)
    unrelated = raw.with_name("unrelated secret.csv")
    unrelated.write_bytes(b"Temperature (C),Heat Flow (W/g)\n50,975\n52,987\n")
    originals = {path: path.read_bytes() for path in (raw, unrelated)}
    drafts, aliases = {}, {path: set() for path in originals}
    for i, name in enumerate(("A", "B", "UnselectedWorksheet", "UnselectedFile")):
        path = raw if i < 3 else unrelated
        intent = validate_intent({"x": {"quantity": "temperature"}, "y": {"quantity": "heat_flow"},
            "selection": {"blocks": [{"source_id": "source:0", "table_id": f"table:{i if i < 3 else 0}", "block_id": "block:0"}]}})
        plan = prepare_plan([path], intent)
        assert not plan["decisions"], plan["decisions"]
        managed = build_managed_request({"request": {"intent": intent}, "semantic_plan": plan,
                   "semantic_choices": {}, "task_dir": str(tmp_path), "intent_revision": 1})
        aliases[path].update(source["source_id"] for source in managed["data_binding"]["data_sources"])
        drafts[name] = managed
    sources = tuple(PreparedSource(f"{index + 1:032x}", str(path), sha256(data).hexdigest(), data, tuple(aliases[path]))
                    for index, (path, data) in enumerate(originals.items()))
    archive = tmp_path / "whole.sciplot"
    created = project_file_create_managed_group(archive, idempotency_key="selected-fork-fixture",
        request_identity={"fixture": "selected-fork"}, figure_ids=tuple(drafts),
        prepare=lambda: (drafts, sources), capabilities=COMPATIBILITY_CAPABILITIES)
    compose({"action": "archive-apply", "project_file": str(archive), "page_id": "main", "expected_revision": None,
        "operations": [{"op": "create_page", "name": "Paper never copied", "rows": 1, "columns": 2,
                          "width_mm": 210, "height_mm": 101},
            *({"op": "add_figure", "id": name, "plot_id": created["figures"][idx]["plot_id"], "row": 0, "column": col}
              for col, (idx, name) in enumerate(((0, "one"), (2, "unselected"))))]})
    for path in originals:
        path.unlink()
    selected = [project_file_summary(archive, name, {"scope": "summary"}) for name in ("B", "A")]
    options = {"expected_project_id": selected[0]["project_id"], "expected_generation": selected[0]["generation"],
               "selection": {"revisions": [row["revision_token"] for row in selected]}}
    return archive, raw, originals, selected, options


@pytest.mark.comprehensive
def test_selected_save_as_needs_review_for_whole_workbook_and_reopens_offline(shared_study, capsys, monkeypatch):
    import pymupdf
    from PIL import Image
    from sciplot_core.cli import main
    from sciplot_core.mcp_server.services import invoke_owner
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle import project_file_save_as as owner
    from sciplot_core.project_lifecycle.attachment_index import read_index
    from sciplot_core.project_store.repository import FileProjectStore

    archive, raw, originals, selected, options = shared_study
    before = archive.read_bytes()
    dest = archive.with_name("selected.sciplot")
    selection = archive.with_name("selection.json")
    selection.write_text(json.dumps(options["selection"]))
    captured, reads = [], []
    capture = owner._capture_member
    read = FileProjectStore.resolve_source

    def capture_selected(session, entry, *args, **kwargs):
        captured.append(entry["figure_id"])
        return capture(session, entry, *args, **kwargs)

    def read_selected(store, identity, version, **kwargs):
        reads.append(version)
        return read(store, identity, version, **kwargs)

    monkeypatch.setattr(owner, "_capture_member", capture_selected)
    monkeypatch.setattr(FileProjectStore, "resolve_source", read_selected)
    flags = ["project", "save-as-file", str(archive), "--out", str(dest), "--project-id",
             options["expected_project_id"], "--expected-generation", options["expected_generation"],
             "--selection", str(selection), "--json"]
    assert main(flags) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["status"] == "needs_approval" and not dest.exists()
    assert captured == ["B", "A"] and reads == []
    [original] = plan["complete_originals"]
    assert original["file_name"] == raw.name and original["retained_as_whole_file"]
    assert original["sha256"] == sha256(originals[raw]).hexdigest() and original["size_bytes"] == len(originals[raw])
    assert [row["table_selection"]["sheet"] for row in original["selected_uses"]] == ["B", "A"]
    assert "unselected sheets" in plan["disclosure"] and "unrelated secret" not in json.dumps(plan)
    request = plan["apply_request"]
    method = "sciplot_project_file_save_as"
    with pytest.raises(EngineError, match="Review a new disclosure"):
        invoke_owner(method, {**request, "output_file": str(dest.with_name("other.sciplot"))})
    changed = {"revisions": [dict(row) for row in request["selection"]["revisions"]]}
    changed["revisions"][0]["presentation_hash"] = "a" * 64
    with pytest.raises(EngineError, match="exact current"):
        invoke_owner(method, {**request, "selection": changed})
    assert not dest.exists() and before == archive.read_bytes()
    captured.clear()
    saved = invoke_owner(method, request)
    assert saved["status"] == "saved" and saved["selection_only"] and not saved["history_copied"]
    assert captured == ["B", "A"] and reads == [original["sha256"]]
    assert before == archive.read_bytes()
    assert saved["project_id"] != options["expected_project_id"]
    assert [row["original"]["plot_id"] for row in saved["figures"]] == [item["plot_id"] for item in selected]
    assert {row["plot_id"] for row in saved["figures"]}.isdisjoint({item["plot_id"] for item in selected})
    assert all(row["revision"] == 0 for row in saved["figures"])
    with project_file_read_session(dest) as reopened:
        index = read_index(reopened.store)
        assert {row["figure_id"]: row["catalog_order"] for row in index["attachments"].values()} == {"B": 0, "A": 1}
        assert not any(name.startswith(".sciplot_assembly/") for name in reopened.store.snapshot()["files"])
        [(sid, versions)] = reopened.store.snapshot()["sources"].items()
        assert list(versions) == [original["sha256"]]
        assert reopened.store.resolve_source(sid, original["sha256"]).read_bytes() == originals[raw]
    original_destination = dest.read_bytes()
    with pytest.raises(EngineError, match="never replaces"):
        invoke_owner(method, request)
    assert dest.read_bytes() == original_destination

    archive.rename(archive.with_name("disconnected.sciplot"))
    with closing(PlotService()) as service:
        copy_plot = saved["figures"][0]["plot_id"]
        reopened = service.open(dest, copy_plot)
        baseline = selected[0]
        assert reopened["scientific_hash"] == baseline["scientific_hash"]
        target = next(key for key, item in reopened["edit_targets"].items() if item["kind"] == "axis")
        edits = {"mode": "plan", "plot_id": copy_plot, "base_revision": reopened["revision"],
                 "idempotency_key": "only-edit-fork", "target_id": target, "property": "axis.label", "value": "Edited independent copy"}
        reviewed = service.intent(dest, edits)
        applied = service.intent(dest, reviewed["apply_request"])
        assert applied["status"] == "saved" and applied["revision"] == 1
        outcome = service.export(dest, handoff={"plot_id": copy_plot, "revision": 1,
            "expected_revision": applied["revision_token"], "output_dir": str(dest.with_name("figures")),
            "formats": ["pdf", "tiff_300"]})
        exports = {row["format"]: Path(row["path"]) for row in outcome["exports"]}
        with pymupdf.open(exports["pdf"]) as pdf:
            assert pdf[0].get_drawings() and "Edited independent copy" in pdf[0].get_text()
        with Image.open(exports["tiff_300"]) as tiff:
            assert tiff.info["dpi"] == pytest.approx((300, 300))
    assert archive.with_name("disconnected.sciplot").read_bytes() == before


@pytest.mark.comprehensive
def test_qt_selected_save_as_discloses_before_local_copy(shared_study, monkeypatch):
    from PyQt6 import QtWidgets
    from sciplot_core import plot_editor_fork

    archive, raw, originals, selected, options = shared_study
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dest = archive.with_name("qt-fork.sciplot")
    parent = QtWidgets.QWidget()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_: (str(dest), ""))
    messages = []
    approve = False

    def confirm(_parent, title, message, **kwargs):
        assert not dest.exists() and kwargs["scroll"] is True
        assert "未选中的工作表" in message and "不做脱敏" in message
        assert raw.name in message and sha256(originals[raw]).hexdigest() in message
        assert "unrelated secret" not in message
        messages.append(message)
        return approve

    monkeypatch.setattr(plot_editor_fork, "confirm", confirm)
    args = {"project_id": options["expected_project_id"], "generation": options["expected_generation"],
            "plot_ids": [row["plot_id"] for row in selected]}
    assert plot_editor_fork.save_selected_project(parent, archive, **args) is None and not dest.exists()
    approve = True
    assert plot_editor_fork.save_selected_project(parent, archive, **args) == {"path": str(dest), "figures": 2}
    assert messages[0] == messages[1] and dest.is_file()
    parent.close()
    assert qapp is not None


@pytest.mark.comprehensive
def test_selected_fork_refuses_stale_and_unknown_selected_dependencies(shared_study):
    from sciplot_core.project_lifecycle.attachment_index import read_index

    archive, _, _, selected, options = shared_study
    target = archive.with_name("not-saved.sciplot")
    approval = save_project_file_as(archive, target, **options)["plan_id"]

    def add_asset(plot_id, key):
        with project_file_read_session(archive) as session:
            index = read_index(session.store)
            entry = next(entry for entry in index["attachments"].values() if entry["plot_id"] == plot_id)
            name = entry["namespace"] + "/unknown-metadata.bin"
            scope = dict(expected_generation=session.opened_generation, read_set={name: None}, write_set=[name])
            session.store.reserve(key, key, **scope)
            session.store.publish(key, key, writes={name: b"unhandled opaque dependency"}, result={})
            return session.save(expected_generation=session.store.snapshot()["generation"]).generation

    unrelated = project_file_summary(archive, "UnselectedFile", {"scope": "summary"})
    unrelated_generation = add_asset(unrelated["plot_id"], "foreign-asset")
    with pytest.raises(EngineError, match="current project ID and generation"):
        save_project_file_as(archive, target, **options, approve_plan=approval)
    plan = save_project_file_as(archive, target, **{**options, "expected_generation": unrelated_generation})
    assert plan["status"] == "needs_approval" and not target.exists()

    selected_generation = add_asset(selected[0]["plot_id"], "selected-asset")
    before = archive.read_bytes()
    with pytest.raises(EngineError, match="unhandled figure asset"):
        save_project_file_as(archive, target, **{**options, "expected_generation": selected_generation})
    assert not target.exists() and archive.read_bytes() == before
