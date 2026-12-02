"""Discriminating common-intent compilation, CLI and durable recovery coverage."""

from argparse import ArgumentParser
from copy import deepcopy
import json
from pathlib import Path

import pytest
from test_plot_typed_intent import _document
from test_plot_typed_intent_recovery import _engine
from test_plot_engine import SimulatedCrash

from sciplot_core.cli.parsers.common_edits import register_common_edit_command
from sciplot_core.cli.dispatch import common_edits as cli
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.plot_engine.managed_updates import prepare_update
from sciplot_core.plot_engine.storage import load_head, read
from sciplot_core.plot_ir.figure_document import figure_spec, store_spec
from sciplot_core.task_common_edits import common_edit_capabilities, compile_common_edit, edit_task, normalize_common_edit
from sciplot_core import task_common_edits as edits


def test_closed_chinese_english_and_explicit_flags_normalize_to_identical_intent():
    expected = {"palette": "tol_bright", "font_size": "9pt", "legend_font_size": "7pt"}
    assert normalize_common_edit(intent="换配色 tol_bright；统一字号 9pt；图例字号 7pt") == expected
    assert normalize_common_edit(intent="palette tol_bright; font size 9pt; legend font size 7pt") == expected
    assert normalize_common_edit(**expected) == expected
    assert normalize_common_edit(intent="隐藏图例") == {"legend_visible": False}
    assert normalize_common_edit(intent="legend position 0.8,0.9") == {"legend_position": [.8, .9]}


@pytest.mark.parametrize("options", [
    {}, {"intent": "把图弄好看"}, {"intent": "换配色 蓝色"}, {"intent": "font size 9"},
    {"intent": "font size 9pt; font size 10pt"}, {"intent": "hide legend; show legend"},
    {"intent": "palette tol_bright;"}, {"intent": "font size 9pt", "font_size": "10pt"},
    {"font_size": "0pt"}, {"font_size": "2pt"}, {"font_size": 9}, {"legend_visible": "false"},
    {"legend_position": [True, .5]}, {"legend_position": [float('nan'), .5]},
    {"legend_position": "best"}, {"palette": "PRIVATE"}, {"font_family": "\n"},
    {"scientific": True}, {"palette": ["tol_bright"]},
])
def test_invalid_or_ambiguous_input_has_zero_document_or_task_mutation(monkeypatch, tmp_path, options):
    monkeypatch.setattr(edits, "doctor_payload", lambda: pytest.fail("queried invalid input"))
    monkeypatch.setattr(edits, "PlotService", lambda: pytest.fail("opened invalid input"))
    with pytest.raises(EngineError) as error:
        edit_task(tmp_path / "never-opened", task_dir=tmp_path / "never-reserved", **options)
    assert error.value.repair["request_executed"] is False
    assert not list(tmp_path.iterdir())


def test_batch_changes_only_requested_fields_and_preserves_all_science_and_style(tmp_path):
    document = _document(tmp_path, annotation=True)
    spec = figure_spec(document)
    spec["theme"] = {
        "project": {"line": {"line_style": "dash"}}, "figure": {"axis": {"font_weight": "bold"}}}
    spec["views"][0]["style"] = {"annotation": {"font_size_pt": 5, "color": "#123456"}}
    spec["views"][0]["axes"][0]["style"] = {"font_family": "Arial", "line_width_pt": 1.3, "tick_direction": "out"}
    spec["views"][0]["layers"][0]["marks"][0]["style"] = {"line_width_pt": 2.1, "line_style": "dot"}
    spec["guides"][0]["style"] = {"font_weight": "bold", "frame_visible": True}
    document = store_spec(document, spec)
    before = deepcopy(document)
    request = compile_common_edit(document, normalize_common_edit(palette="tol_bright", font_size="9pt", font_family="Helvetica", legend_font_size="7pt"), "one")
    after, diff, risk, execute = prepare_update(document, request)
    changed = figure_spec(after)
    assert risk == "presentation" and not execute
    assert after["scientific_hash"] == before["scientific_hash"]
    assert after["scientific"] == before["scientific"] and document == before
    assert changed["composition"] == spec["composition"] and changed["layout"] == spec["layout"]
    assert changed["scales"] == spec["scales"]
    expected = deepcopy(spec)
    for kind in ("axis", "legend", "annotation", "text"):
        expected["theme"]["figure"][kind] = {**expected["theme"]["figure"].get(kind, {}), "font_family": "Helvetica", "font_size_pt": 9.}
    expected["views"][0]["style"]["annotation"]["font_size_pt"] = 9.
    for item in [*expected["views"][0]["axes"], *expected["annotations"], *expected["guides"]]:
        item["style"].update(font_family="Helvetica", font_size_pt=9.)
    expected["guides"][0]["style"]["font_size_pt"] = 7.
    for mark in expected["views"][0]["layers"][0]["marks"]:
        mark["style"]["line_color" if mark["type"] == "line" else "marker_color"] = "#4477aa"
    assert changed == expected and diff
    assert (tmp_path / "figure.csv").read_text() == "Frequency,Modulus\nHz,Pa\n0,1\n5,5\n10,15\n"


@pytest.mark.parametrize("change", ["nonmeasurement", "bar", "too_many", "no_legend", "v2_hide", "v2_position"])
def test_current_authority_and_palette_ambiguity_fail_closed(tmp_path, change):
    document = _document(tmp_path)
    spec = figure_spec(document)
    options = {"palette": "tol_bright"}
    layer = spec["views"][0]["layers"][0]
    if change == "nonmeasurement":
        layer["role"] = "prediction"
    elif change == "bar":
        layer["marks"] = [{"id": "mark:bar", "type": "bar", "baseline": 0, "width_data": 1, "style": {}}]
    elif change == "too_many":
        # The compiler checks the complete current target inventory; it never cycles colors.
        spec["views"][0]["layers"] = [deepcopy(layer) for _ in range(8)]
    elif change == "no_legend":
        spec["guides"] = []
        options = {"legend_font_size": "7pt"}
    elif change == "v2_hide":
        options = {"legend_visible": False}
    else:
        options = {"legend_position": [.8, .9]}
    if change == "too_many":
        # Deliberately bypass document revalidation to isolate target-count guard.
        monkey_spec = spec
        from unittest.mock import patch
        with patch.object(edits, "figure_spec", return_value=monkey_spec), pytest.raises(EngineError):
            compile_common_edit(document, options, "bad")
    else:
        document = store_spec(document, spec)
        before = deepcopy(document)
        with pytest.raises(EngineError):
            compile_common_edit(document, options, "bad")
        assert document == before


def test_legacy_uses_only_advertised_shadow_properties_and_retains_other_native_state():
    document = {"plot_type": "LegacyPlot", "plot_id": "old", "revision": 4,
        "presentation": {"objects": {
            "s": {"kind": "series", "properties": {}, "capabilities": {"style.line.color": {"type": "color"}}},
            "a": {"kind": "axis", "properties": {}, "capabilities": {"font.size": {"type": "physical_size"}}},
            "g": {"kind": "legend", "properties": {}, "capabilities": {"font.size": {"type": "physical_size"}, "legend.visible": {"type": "boolean"}, "legend.position": {"type": "number_pair"}}}}}}
    patch = compile_common_edit(document, normalize_common_edit(palette="tol_bright", font_size="9pt", legend_font_size="7pt", legend_visible=False, legend_position=[.8, .9]), "old-key")
    values = {(item["target"][0], item["property"]): item["value"] for item in patch["changes"]}
    assert values == {("s", "style.line.color"): "#4477AA", ("a", "font.size"): "9pt", ("g", "font.size"): "7pt", ("g", "legend.visible"): False, ("g", "legend.position"): [.8, .9]}
    with pytest.raises(EngineError) as error:
        compile_common_edit(document, {"font_family": "Arial"}, "bad")
    assert error.value.reason_code == "common_edit_unavailable"


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(edits, "doctor_payload", lambda: {"kind": "sciplot_doctor", "status": "ready", "checks": []})


def test_lost_success_reply_and_same_intent_replay_preserve_original_request_and_one_revision(tmp_path, monkeypatch, ready):
    service, root, backend, source, native = _engine(tmp_path)
    monkeypatch.setattr(service, "open", lambda *_a, **_k: {"status": "current", "plot": str(root), "plot_id": "intent-test", "revision": 0})
    entry = tmp_path / "edit-entry"
    original = service.patch
    requests = []
    def lost_reply(plot, request):
        requests.append(deepcopy(request))
        result = original(plot, request)
        assert result["status"] == "complete"
        raise ConnectionError("reply lost after committed export")
    monkeypatch.setattr(service, "patch", lost_reply)
    with pytest.raises(ConnectionError):
        edit_task(root, task_dir=entry, font_size="9pt", service=service)
    assert load_head(root)["document"]["revision"] == 1
    saved = read(entry / "semantic-edit.json")
    monkeypatch.setattr(service, "open", lambda *_a, **_k: pytest.fail("rebound original intent to fresh base"))
    monkeypatch.setattr(service, "patch", original)
    replay = edit_task(root, task_dir=entry, intent="统一字号 9pt", service=service)
    assert replay["replayed"] and replay["revision"] == 1 and backend.native_writes == 1
    assert saved["request"] == requests[0] and saved["request"]["base_revision"] == 0
    with pytest.raises(EngineError) as conflict:
        edit_task(root, task_dir=entry, font_size="10pt", service=service)
    assert conflict.value.reason_code == "document_idempotency_conflict"
    assert backend.native_writes == 1


def test_uncertain_apply_uses_original_engine_journal_and_can_recover_once(tmp_path, monkeypatch, ready):
    service, root, backend, source, native = _engine(tmp_path)
    monkeypatch.setattr(service, "open", lambda *_a, **_k: {"status": "current", "plot": str(root), "plot_id": "intent-test", "revision": 0})
    entry = tmp_path / "uncertain"
    apply = backend.apply
    def interrupted(binding, review):
        apply(binding, review)
        raise SimulatedCrash()
    monkeypatch.setattr(backend, "apply", interrupted)
    with pytest.raises(SimulatedCrash):
        edit_task(root, task_dir=entry, legend_font_size="7pt", service=service)
    monkeypatch.setattr(backend, "apply", apply)
    replay = edit_task(root, task_dir=entry, legend_font_size="7pt", service=service)
    assert replay["status"] == "complete" and load_head(root)["document"]["revision"] == 1
    assert backend.native_writes == 1


def test_cli_registration_and_dispatch_are_directly_runnable_without_request_file(monkeypatch, capsys):
    parser = ArgumentParser()
    register_common_edit_command(parser.add_subparsers(dest="task_action", required=True))
    args = parser.parse_args(["edit", "/saved path", "--palette", "tol_bright", "--font-size", "9pt", "--legend-font-size", "7pt", "--json"])
    calls = []
    monkeypatch.setattr(cli, "edit_task", lambda target, **options: calls.append((target, options)) or {"status": "complete", "revision": 1})
    assert cli.dispatch_common_edit(args) == 0
    assert calls[0][0] == Path("/saved path")
    assert calls[0][1]["font_size"] == "9pt" and calls[0][1]["legend_visible"] is None
    assert json.loads(capsys.readouterr().out) == {"status": "complete", "revision": 1}
    with pytest.raises(SystemExit):
        parser.parse_args(["edit", "/saved", "--hide-legend", "--show-legend"])
    capabilities = common_edit_capabilities()
    assert capabilities["model_required"] is False
    assert "font_family" in capabilities["availability"]["ManagedPlot_FigureSpec_v2"]
    assert "legend_visible" not in capabilities["availability"]["ManagedPlot_FigureSpec_v2"]


def test_export_pending_replays_committed_revision_without_reapplying(tmp_path, monkeypatch, ready):
    service, root, backend, source, native = _engine(tmp_path)
    monkeypatch.setattr(service, "open", lambda *_a, **_k: {"status": "current", "plot": str(root), "plot_id": "intent-test", "revision": 0})
    backend.export_failures = [RuntimeError("export failed after native commit")]
    entry = tmp_path / "pending-export"
    first = edit_task(root, task_dir=entry, font_size="9pt", service=service)
    assert first["status"] == "blocked" and first["export_status"] == "pending" and first["commit_status"] == "committed" and first["revision"] == 1
    assert backend.native_writes == 1
    before = load_head(root)["document"]
    monkeypatch.setattr(service, "open", lambda *_a, **_k: pytest.fail("queried today's base for export retry"))
    retried = edit_task(root, task_dir=entry, font_size="9pt", service=service)
    assert retried["status"] == "complete" and retried["revision"] == 1
    assert load_head(root)["document"] == before and backend.native_writes == 1


@pytest.mark.parametrize("description", [
    {"status": "stale", "changed_inputs": ["native"]},
    {"status": "dirty", "artifact_status": "missing"},
])
def test_currentness_and_pending_continuation_do_not_reserve_a_new_edit(tmp_path, monkeypatch, ready, description):
    class Reader:
        def open(self, *_a, **_k):
            return description
        def patch(self, *_a, **_k):
            pytest.fail("mutated unavailable current state")
    entry = tmp_path / "unallocated"
    result = edit_task(tmp_path / "target", task_dir=entry, font_size="9pt", service=Reader())
    assert result["status"] == "blocked" and result["current_status"] == description["status"]
    assert not entry.exists()


def test_task_entry_cannot_pollute_source_or_revision_storage(tmp_path, monkeypatch, ready):
    service, root, backend, source, native = _engine(tmp_path)
    monkeypatch.setattr(service, "open", lambda *_a, **_k: {"status": "current", "plot": str(root), "plot_id": "intent-test", "revision": 0})
    for entry in (root, root / "revisions" / "malicious", source):
        with pytest.raises(EngineError) as error:
            edit_task(root, task_dir=entry, font_size="9pt", service=service)
        assert error.value.reason_code == "task_path_overlap"
    assert backend.native_writes == 0 and load_head(root)["document"]["revision"] == 0


def test_unrelated_common_edit_preserves_existing_recovery_step(tmp_path, ready):
    from test_plot_recovery import _legacy
    from test_plot_engine import request

    service, root, backend, _ = _legacy(tmp_path)
    reviewed = service.patch(root, request(changes=[{"op": "set", "target": ["title:main"],
        "property": "title.text", "value": "Previously authorized review"}]))
    entry = tmp_path / "new-intent-not-executed"
    result = edit_task(root, task_dir=entry, font_size="9pt", service=service)
    assert result["reason_code"] == "document_transaction_pending" and result["request_executed"] is False
    assert result["next_step"] == reviewed["next_step"]
    assert result["recovery"]["idempotency_key"] == "edit-1"
    assert not entry.exists() and backend.native_writes == 0


def _portable_common_fixture(tmp_path):
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from test_project_file_append import _ordinary_request

    raw = tmp_path / "original.csv"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nRun A,Run A\n50,-0.025\n51,0.013\n52,0.11\n")
    archive = tmp_path / "Figure.sciplot"
    saved = project_file_create_xy(archive, _ordinary_request(raw), capabilities=COMPATIBILITY_CAPABILITIES)
    return raw, archive, saved


@pytest.mark.focused
def test_common_archive_alias_is_the_same_exact_typed_plan_and_never_reserves_a_directory(
    tmp_path, monkeypatch, capsys,
):
    from contextlib import closing, contextmanager

    from sciplot_core.cli import main
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle import project_file_intent
    from sciplot_core.task_common_archive_edits import project_file_read_session
    from sciplot_core import task_common_archive_edits

    raw, archive, saved = _portable_common_fixture(tmp_path)
    original, before = raw.read_bytes(), archive.read_bytes()
    raw.unlink()  # The shortcut must use the same portable fixture as direct intent.
    entry = tmp_path / "stable entry"
    with closing(PlotService()) as service:
        opened = service.open(archive, saved["plot_id"])
        [layer] = [key for key, row in opened["edit_targets"].items() if row["kind"] == "layer"]
        calls = []

        @contextmanager
        def opened_archive(path, **kwargs):
            calls.append(path)
            with project_file_read_session(path, **kwargs) as session:
                yield session

        monkeypatch.setattr(task_common_archive_edits, "project_file_read_session", opened_archive)
        monkeypatch.setattr(project_file_intent, "project_file_read_session", opened_archive)
        monkeypatch.setattr(edits, "doctor_payload", lambda: pytest.fail("portable plan ran directory doctor"))
        monkeypatch.setattr(edits, "read_edit_entry", lambda *_: pytest.fail("portable plan read a directory journal"))
        assert main(["task", "edit", str(archive), "--figure", saved["plot_id"], "--task-dir", str(entry),
                     "--rename-series", layer, "Rate A", "--json"]) == 0
        quick = json.loads(capsys.readouterr().out)
        assert calls == [archive] and not entry.exists()
        archive_fields = {"plot_id", "base_revision", "expected_project_id", "expected_revision",
                          "idempotency_key", "target_id", "property", "value"}
        sealed = quick["apply_request"]
        direct_request = {field: sealed[field] for field in archive_fields} | {"mode": "plan"}
        direct = service.intent(archive, direct_request)
        assert not direct["saved"] and not quick["saved"]
        assert {field: direct["apply_request"][field] for field in archive_fields} == {
            field: sealed[field] for field in archive_fields}
        assert quick["status"] == direct["status"]
        assert quick["next_step"] == {"action": "plot.intent", "plot": str(archive),
                                     "request_field": "apply_request", "approval_required": True}
        assert archive.read_bytes() == before and not entry.exists() and not raw.exists()
    assert original.startswith(b"Temperature,Heat Flow")


@pytest.mark.focused
def test_common_archive_shortcut_rejects_nonmatching_options_before_touching_any_state(tmp_path, monkeypatch):
    from sciplot_core import task_common_archive_edits

    path = tmp_path / "not-opened.sciplot"
    lost = tmp_path / "do not reserve"
    monkeypatch.setattr(task_common_archive_edits, "project_file_read_session", lambda *_: pytest.fail("opened unsupported input"))
    monkeypatch.setattr(edits, "doctor_payload", lambda: pytest.fail("queried unsupported input"))
    with pytest.raises(EngineError) as caught:
        edit_task(path, task_dir=lost, legend_position=[0.8, 0.9], series_labels={"literal": "Prepared"})
    assert caught.value.reason_code == "common_edit_unavailable"
    assert caught.value.repair["fields"] == ["legend_position"]
    assert caught.value.repair["request_executed"] is False
    assert not list(tmp_path.iterdir())
