"""Public default edit entries belong to the attached project generation."""
from pathlib import Path

import pytest
from test_attached_semantic_repository import SourceAwareManagedBackend
from test_figure_document import request_for_figure

from sciplot_core.plot_engine import compat
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.task_common_edits import edit_task
from sciplot_core.task_shortcuts import style_task


def _inject_public_style_owner(monkeypatch, service):
    def owner(*, read_only_legacy):
        assert read_only_legacy is service.read_only_legacy is True
        return service

    monkeypatch.setattr(compat, "PlotService", owner)


@pytest.mark.parametrize("operation", ["common", "style", "outer_style"])
def test_public_default_attached_checkpoint_is_committed_before_patch(tmp_path, monkeypatch, operation):
    project = tmp_path / "project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    service = PlotService(SourceAwareManagedBackend(), read_only_legacy=True)
    monkeypatch.setattr("sciplot_core.task_common_edits.doctor_payload", lambda: {"kind": "doctor", "status": "ready", "checks": []})
    _inject_public_style_owner(monkeypatch, service)
    try:
        created = service.create(request_for_figure(tmp_path), project=project)
        root = Path(created["plot"])
        original = service.patch
        observed = []
        def patch(plot, request):
            entries = [name for name in store.snapshot()["files"] if name.endswith(("semantic-edit.json", "semantic-style.json"))]
            assert len(entries) == 1
            observed.append(store.read_bytes(entries[0]))
            return original(plot, request)
        monkeypatch.setattr(service, "patch", patch)
        result = (edit_task(root, font_size="9pt", service=service) if operation == "common" else
                  style_task(project if operation == "outer_style" else root, all_samples=True, width="1.2pt"))
        assert result["ready_to_use"] and result["revision"] == 1
        assert observed and result["scientific_hash"] == created["scientific_hash"]
    finally:
        service.close()


@pytest.mark.parametrize("operation", ["common", "style"])
def test_public_default_legacy_checkpoint_preserves_project_guard(tmp_path, monkeypatch, operation):
    """An internal common edit keeps project ownership; public Legacy style is read-only."""
    from test_plot_engine import FakeBackend
    from sciplot_core.project_store.runtime import project_runtime

    project = tmp_path / "project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    backend = FakeBackend(tmp_path / "backend")
    imported = backend.import_project
    def import_project(*args, **kwargs):
        document, binding = imported(*args, **kwargs)
        document["presentation"]["objects"]["series:E2"]["properties"]["style.line.color"] = "#000000"
        document["presentation"]["objects"]["series:E2"]["capabilities"]["style.line.color"] = {"type": "color", "risk": "presentation"}
        from sciplot_core.plot_document import seal_document
        document = seal_document(document)
        binding = {**binding, "project": str(project)}
        if operation == "style":
            binding.update(kind="sciplot_veusz_binding", document=str(backend.native))
        return document, binding
    monkeypatch.setattr(backend, "import_project", import_project)
    service = PlotService(backend, resolve_figure=lambda *_: {"project": str(project), "figure_id": "primary"})
    monkeypatch.setattr("sciplot_core.task_common_edits.doctor_payload", lambda: {"kind": "doctor", "status": "ready", "checks": []})
    try:
        with project_runtime(store):
            opened = service.open(project)
        root = Path(opened["plot"])
        if operation == "common":
            result = edit_task(root, palette="tol_bright", service=service)
            assert result["ready_to_use"] and result["revision"] == 1
            assert result["scientific_hash"] == opened["scientific_hash"]
        else:
            guarded = PlotService(backend, read_only_legacy=True)
            _inject_public_style_owner(monkeypatch, guarded)
            before = store.snapshot()
            original = backend.native.read_bytes()
            with pytest.raises(EngineError) as blocked:
                style_task(root, all_samples=True, width="1.2pt")
            assert blocked.value.reason_code == "legacy_conversion_required"
            assert store.snapshot() == before and backend.native_writes == 0
            assert backend.native.read_bytes() == original
    finally:
        service.close()


def test_bound_default_checkpoint_cold_replays_literal_intent_before_discovery(tmp_path, monkeypatch):
    import json
    from sciplot_core.plot_engine.edit_entry import read_edit_entry

    project = tmp_path / "project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    backend = SourceAwareManagedBackend()
    service = PlotService(backend)
    monkeypatch.setattr("sciplot_core.task_common_edits.doctor_payload", lambda: {"kind": "doctor", "status": "ready", "checks": []})
    created = service.create(request_for_figure(tmp_path), project=project)
    original_root = Path(created["plot"])
    first = edit_task(original_root, font_size="9pt", service=service)
    entry = Path(first["edit_entry"])
    logical = (entry / "semantic-edit.json").relative_to(project).as_posix()
    original = store.read_bytes(logical)
    saved = json.loads(original)
    assert saved["intent"]["target"] == saved["plot"] == str(original_root)
    assert saved["request"]["base_revision"] == 0
    history = {name: store.read_bytes(name) for name in store.snapshot()["files"] if "/revisions/" in name}
    bundle = store.export_bundle(tmp_path / "bundle")
    service.close()
    project.rename(tmp_path / "offline")
    moved = FileProjectStore.import_bundle(bundle, tmp_path / "moved")
    replay_entry = moved.root / entry.relative_to(project)
    cold = PlotService(SourceAwareManagedBackend())
    monkeypatch.setattr(cold, "open", lambda *_a, **_k: pytest.fail("replay discovered a new baseline"))
    try:
        replayed = edit_task(original_root, font_size="9pt", task_dir=replay_entry, service=cold)
        assert replayed["ready_to_use"] and replayed["revision"] == 1
        assert cold.backend.backend.calls["apply"] == 0
        assert {name: moved.read_bytes(name) for name in history} == history
        assert replayed["scientific_hash"] == created["scientific_hash"]
        assert moved.read_bytes(logical) == original
        assert read_edit_entry(replay_entry, "semantic-edit.json") == saved
    finally:
        cold.close()


@pytest.mark.parametrize("external", [False, True])
def test_checkpoint_survives_export_failure_and_never_rebinds(tmp_path, monkeypatch, external):
    from copy import deepcopy
    from sciplot_core.plot_engine.edit_entry import read_edit_entry

    project = tmp_path / "project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    backend = SourceAwareManagedBackend()
    service = PlotService(backend)
    monkeypatch.setattr("sciplot_core.task_common_edits.doctor_payload", lambda: {"kind": "doctor", "status": "ready", "checks": []})
    try:
        created = service.create(request_for_figure(tmp_path), project=project)
        root = Path(created["plot"])
        backend.fail_export = True
        first = edit_task(root, font_size="9pt", task_dir=tmp_path / "external" if external else None, service=service)
        assert first["commit_status"] == "committed" and first["export_status"] == "pending"
        entry = Path(first["edit_entry"])
        saved = deepcopy(read_edit_entry(entry, "semantic-edit.json"))
        counts = dict(backend.calls)
        backend.fail_export = False
        monkeypatch.setattr(service, "open", lambda *_a, **_k: pytest.fail("replay rebound intent"))
        replay = edit_task(root, font_size="9pt", task_dir=entry, service=service)
        assert replay["ready_to_use"] and replay["revision"] == 1
        assert backend.calls["apply"] == counts["apply"]
        assert read_edit_entry(entry, "semantic-edit.json") == saved
        with pytest.raises(ValueError):
            edit_task(root, font_size="10pt", task_dir=entry, service=service)
        assert read_edit_entry(entry, "semantic-edit.json") == saved
        assert any(name.endswith("semantic-edit.json") for name in store.snapshot()["files"]) is (not external)
    finally:
        service.close()


def test_recognized_outer_project_checkpoint_has_no_local_writer(tmp_path, monkeypatch):
    from sciplot_core.plot_engine.edit_entry import bind_edit_entry, edit_entry_owner, edit_entry_session, read_edit_entry
    from sciplot_core.project_lifecycle.repository import FileProjectRepository

    project = tmp_path / "native-project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    entry = project / "compatibility" / "native-style"
    saved = {"intent": {"plot": str(project)}, "request": {"idempotency_key": "same"}}
    monkeypatch.setattr(FileProjectRepository, "write", lambda *_: pytest.fail("checkpoint escaped generation owner"))
    with edit_entry_session(entry):
        assert bind_edit_entry(entry, "semantic-style.json", saved) == saved
    assert edit_entry_owner(entry) == "semantic-style.json"
    assert read_edit_entry(entry, "semantic-style.json") == saved
    assert "compatibility/native-style/semantic-style.json" in store.snapshot()["files"]
    with pytest.raises(ValueError):
        read_edit_entry(entry, "semantic-edit.json")


def test_default_checkpoint_exception_and_two_project_scopes_reset(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from sciplot_core.foundation.source_locations import selected_source_resolver
    from sciplot_core.plot_engine.edit_entry import edit_entry_session
    from sciplot_core.project_store.runtime import selected_project_store

    def invoke(name):
        project = tmp_path / name
        project.mkdir()
        store = FileProjectStore(project)
        store.snapshot(import_legacy=True)
        with pytest.raises(RuntimeError, match=name):
            with edit_entry_session(project / "compatibility" / "entry"):
                assert selected_project_store().root == project
                raise RuntimeError(name)
        assert selected_source_resolver() is None
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(invoke, ["A", "B"]))
    assert selected_source_resolver() is None


@pytest.mark.parametrize("protected", ["source", "output", "document", "revision"])
def test_internal_compatibility_exception_never_covers_scientific_or_execution_state(tmp_path, protected):
    from sciplot_core.plot_engine.edit_entry import admit_edit_entry

    root = tmp_path / "project/.sciplot_semantic/figure"
    entry = root / ("revisions/key" if protected == "revision" else "compatibility/key")
    head = {"document": {"scientific": {"data_sources": [{"path": str(tmp_path / "raw.csv")}]}},
            "binding": {"project": str(tmp_path / "project")}}
    if protected == "source":
        head["document"]["scientific"]["data_sources"][0]["path"] = str(root / "compatibility")
    elif protected != "revision":
        head["binding"][protected] = str(root / "compatibility")
    with pytest.raises(ValueError) as failed:
        admit_edit_entry(entry, root, head)
    assert failed.value.reason_code == "task_path_overlap"
    assert not entry.exists()


@pytest.mark.parametrize("public", ["shortcut", "facade"])
def test_cold_typed_style_keeps_selected_checkpoint_owner_through_execution(tmp_path, monkeypatch, public):
    import json
    from sciplot_core.foundation.source_locations import selected_source_resolver
    from sciplot_core.plot_engine.edit_entry import read_edit_entry

    project = tmp_path / "project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    original_service = PlotService(SourceAwareManagedBackend(), read_only_legacy=True)
    created = original_service.create(request_for_figure(tmp_path), project=project)
    old_root = Path(created["plot"])
    _inject_public_style_owner(monkeypatch, original_service)
    first = style_task(old_root, all_samples=True, width="1.2pt")
    assert first["ready_to_use"] and first["revision"] == 1
    logical = next(name for name in store.snapshot()["files"] if name.endswith("semantic-style.json"))
    original = store.read_bytes(logical)
    saved = json.loads(original)
    assert saved["intent"]["plot"] == saved["entry_intent"]["target"] == str(old_root)
    history = {name: store.read_bytes(name) for name in store.snapshot()["files"] if "/revisions/" in name}
    bundle = store.export_bundle(tmp_path / "bundle")
    project.rename(tmp_path / "offline-project")
    (tmp_path / "figure.csv").rename(tmp_path / "offline-source.csv")
    moved = FileProjectStore.import_bundle(bundle, tmp_path / "moved")
    entry = (moved.root / logical).parent
    cold_backend = SourceAwareManagedBackend()
    cold = PlotService(cold_backend, read_only_legacy=True)
    _inject_public_style_owner(monkeypatch, cold)
    monkeypatch.setattr(cold, "open", lambda *_a, **_k: pytest.fail("cold style discovered a fresh baseline"))
    monkeypatch.setattr(cold.targets, "resolve_open", lambda *_a, **_k: pytest.fail("cold style resolved a new target"))
    assert selected_source_resolver() is None
    replayed = (style_task(old_root, all_samples=True, width="1.2pt", task_dir=entry) if public == "shortcut" else
                compat.migrated_style(old_root, samples=None, all_samples=True, style={"width": "1.2pt"}, figure_id=None, task_dir=entry))
    assert replayed["ready_to_use"] and replayed["revision"] == 1, replayed
    assert cold_backend.calls["apply"] == 0
    assert {name: moved.read_bytes(name) for name in history} == history
    assert moved.read_bytes(logical) == original

    assert read_edit_entry(entry, "semantic-style.json") == saved
    assert selected_source_resolver() is None
    def unexpected_owner(*, read_only_legacy):
        pytest.fail(f"constructed an owner for a different frozen intent ({read_only_legacy=})")

    monkeypatch.setattr(compat, "PlotService", unexpected_owner)
    with pytest.raises(ValueError) as conflict:
        style_task(old_root, all_samples=True, width="2pt", task_dir=entry)
    assert conflict.value.reason_code == "document_idempotency_conflict"
    assert selected_source_resolver() is None
    assert moved.read_bytes(logical) == original


@pytest.mark.parametrize("name", ["semantic-edit.json", "semantic-style.json"])
@pytest.mark.parametrize("role", ["missing", "file", "directory", "foreign", "task", "multiple", "invalid", "array"])
def test_checkpoint_observation_classifies_all_owners_before_selected_decode(tmp_path, monkeypatch, name, role):
    import json
    from test_project_member_observation import project, publish
    from sciplot_core.plot_engine.edit_entry import read_edit_entry
    from sciplot_core.project_store.errors import ProjectStoreError
    from sciplot_core.project_store.runtime import project_runtime

    store, _, _ = project(tmp_path)
    entry = store.root / "compatibility/request"
    prefix = "compatibility/request/"
    payload = {"intent": {"plot": str(store.root)}, "plot": str(store.root), "request": {}}
    foreign = "semantic-style.json" if name == "semantic-edit.json" else "semantic-edit.json"
    writes = {}
    if role in {"file", "multiple", "invalid", "array"}:
        writes[prefix + name] = {"invalid": b"not JSON", "array": b"[]"}.get(role, json.dumps(payload).encode())
    if role == "directory":
        writes[prefix + name + "/child"] = b"occupied directory"
    if role in {"foreign", "multiple", "task"}:
        writes[prefix + ("task.json" if role == "task" else foreign)] = b"unselected invalid JSON"
    if writes:
        publish(store, writes)
    observed, original = [], store.observe_members
    def observe(names=(), **options):
        observed.append((names, options))
        return original(names, **options)
    monkeypatch.setattr(store, "observe_members", observe)
    with project_runtime(store):
        if role in {"foreign", "task", "multiple"}:
            with pytest.raises(ValueError) as failed:
                read_edit_entry(entry, name)
            assert failed.value.reason_code == "document_idempotency_conflict"
        elif role == "directory":
            with pytest.raises(ProjectStoreError, match="not a member of this generation"):
                read_edit_entry(entry, name)
        elif role in {"invalid", "array"}:
            with pytest.raises(ValueError):
                read_edit_entry(entry, name)
        else:
            assert read_edit_entry(entry, name) == (payload if role == "file" else None)
    assert observed == [((prefix + "semantic-style.json", prefix + "semantic-edit.json", prefix + "task.json"), {"projection": True})]


@pytest.mark.parametrize("change", ["create", "delete"])
def test_local_checkpoint_keeps_fresh_selected_probe_after_owner_scan(tmp_path, monkeypatch, change):
    import json
    from sciplot_core.plot_engine.edit_entry import read_edit_entry
    from sciplot_core.project_lifecycle.repository import FileProjectRepository

    entry = tmp_path / "external"
    entry.mkdir()
    path = entry / "semantic-edit.json"
    payload = {"intent": {}, "plot": str(tmp_path), "request": {}}
    if change == "delete":
        path.write_text(json.dumps(payload))
    calls, original = [], FileProjectRepository.exists
    def exists(repository, candidate):
        value = original(repository, candidate)
        calls.append(candidate.name)
        if len(calls) == 3:
            if change == "create":
                path.write_text(json.dumps(payload))
            else:
                path.unlink()
        return value
    monkeypatch.setattr(FileProjectRepository, "exists", exists)
    assert read_edit_entry(entry, "semantic-edit.json") == (payload if change == "create" else None)
    assert calls == ["semantic-style.json", "semantic-edit.json", "task.json", "semantic-edit.json"]


@pytest.mark.parametrize("name", ["semantic-edit.json", "semantic-style.json"])
def test_checkpoint_probe_and_entry_lease_each_observe_fresh_generation(tmp_path, name):
    import json
    from test_project_member_observation import project, publish
    from sciplot_core.plot_engine.edit_entry import edit_entry_session, read_edit_entry
    from sciplot_core.project_store.runtime import project_runtime

    store, _, _ = project(tmp_path)
    entry = store.root / "compatibility/request"
    logical = "compatibility/request/" + name
    payload = {"intent": {"plot": str(store.root)}, "plot": str(store.root), "request": {"version": 1}}
    publish(store, {logical: json.dumps(payload).encode()})
    with project_runtime(store):
        assert read_edit_entry(entry, name) == payload
        payload["request"]["version"] = 2
        publish(store, {logical: json.dumps(payload).encode()})
        with edit_entry_session(entry):
            assert read_edit_entry(entry, name) == payload
            foreign = "semantic-style.json" if name == "semantic-edit.json" else "semantic-edit.json"
            publish(store, {"compatibility/request/" + foreign: b"invalid JSON"})
            with pytest.raises(ValueError) as failed:
                read_edit_entry(entry, name)
            assert failed.value.reason_code == "document_idempotency_conflict"


@pytest.mark.parametrize("failure", ["recorded_root", "physical_errno"])
def test_checkpoint_observation_keeps_recorded_root_and_unrelated_physical_failures(tmp_path, monkeypatch, failure):
    from test_project_member_observation import project
    from sciplot_core.plot_engine.edit_entry import read_edit_entry
    from sciplot_core.project_store.errors import ProjectRecoveryRequired
    from sciplot_core.project_store.io import StoreIO
    from sciplot_core.project_store.runtime import project_runtime

    store, _, _ = project(tmp_path)
    if failure == "recorded_root":
        with store._locked() as (io, current):
            io.write("local_resource_roots.json", {"project_id": current["project_id"],
                "generation": current["generation"], "roots": {"": {"device": -1, "inode": -1}}})
        error, message = ProjectRecoveryRequired, "root changed ownership"
    else:
        original = StoreIO.physical
        def physical(io, name, *, owned=True):
            if name.endswith("/revisions/00000000.json"):
                raise PermissionError(13, "unrelated projection denied", name)
            return original(io, name, owned=owned)
        monkeypatch.setattr(StoreIO, "physical", physical)
        error, message = PermissionError, "unrelated projection denied"
    with project_runtime(store), pytest.raises(error, match=message):
        read_edit_entry(store.root / "compatibility/request", "semantic-edit.json")
