"""Saved-work discovery never promotes hashes, copies or stale records to authority."""

from delivery_identity_helpers import write_legacy_delivery_launcher

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from sciplot_core import task_saved_work as work
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_tree import source_tree_sha256
from sciplot_core.delivery_binding import DeliveryBinding
from sciplot_core.plot_engine.storage import commit
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_storage import save_task
from test_managed_external_mutation import _canonical


def inventory(root):
    return {str(path): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in root.rglob("*") if path.is_file() and not path.is_symlink()}


@pytest.fixture
def saved_fact_attachment(tmp_path):
    from managed_plot_helpers import request_for_source
    from test_attached_semantic_repository import application
    from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation
    from sciplot_core.project_lifecycle.attachment_index import Attachment, INDEX, encode, read_index
    from sciplot_core.project_store import FileProjectStore
    from sciplot_core.project_store.runtime import project_runtime

    project = tmp_path / 'project'
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    with project_runtime(store):
        created = application().create(request_for_source(project))
    snapshot = store.snapshot()
    index = read_index(store, snapshot)
    entry = next(iter(index['attachments'].values()))
    prefix = entry['namespace'] + '/'
    entry['archived_derivatives'] = {'renders/empty.bin': prefix + 'archive/empty.bin',
        'ir/history.json': prefix + 'archive/bucket/history.json'}
    writes = {INDEX: encode(index), prefix + 'archive/empty.bin': b'',
              prefix + 'archive/bucket/history.json': b'{"fixture":"inert derived history"}'}
    mutation = ProjectMutation(writes, {})
    command = ProjectCommand.create('semantic_record', 'saved-fact-archive', project_id=snapshot['project_id'],
        expected_generation=snapshot['generation'],
        read_set={name: snapshot['files'].get(name, {}).get('sha256') for name in writes},
        write_set=list(writes), request={'prepared_digest': mutation.prepared_digest})
    ProjectCommands(store).publish_prepared(command, mutation)
    snapshot = store.snapshot()
    entry = next(iter(read_index(store, snapshot)['attachments'].values()))
    attachment = Attachment(store, entry)
    output = attachment.output
    assert output is not None
    for product in output.glob('artifacts/*/document.vsz'):
        product.unlink()  # The existing pure adapter has no compiler marker.
    return store, snapshot, attachment, created


def test_saved_fact_namespace_has_one_admission_and_consumes_each_member(saved_fact_attachment, monkeypatch):
    from collections import Counter
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_store import state
    from sciplot_core.project_store.io import StoreIO

    store, snapshot, attachment, created = saved_fact_attachment
    prefix = attachment.entry['namespace'] + '/'
    names = tuple(name for name in snapshot['files'] if name.startswith(prefix))
    reads, gets, calls = Counter(), Counter(), []
    original_history, original_get = state._read_checked_head, StoreIO.get
    original_observe, original_evidence = store.observe_members, evidence._document_evidence
    def history(io):
        reads['head'] += 1
        return original_history(io)
    def get(io, entry):
        gets[entry.get('file_id')] += 1
        return original_get(io, entry)
    def observe(requested=(), **kwargs):
        calls.append((tuple(requested), kwargs))
        result = original_observe(requested, **kwargs)
        if len(calls) == 1:
            # Count this finite capture, before the independent runtime/source
            # admission and final fresh-generation fence enter their own reads.
            assert reads['head'] == 1
            assert set(requested) == set(names)
            assert kwargs == {'generation': snapshot['generation'], 'projection': False}
            assert all(gets[snapshot['files'][name]['file_id']] == 2 for name in names)
        return result
    def semantic(*args, **kwargs):
        # An empty archived object is valid data, not an absent member.
        from sciplot_core.project_lifecycle.context import content_snapshot
        assert content_snapshot(attachment.origin / 'renders/empty.bin')['bytes'] == b''
        return original_evidence(*args, **kwargs)
    before = inventory(store.root)
    monkeypatch.setattr(state, '_read_checked_head', history)
    monkeypatch.setattr(StoreIO, 'get', get)
    monkeypatch.setattr(store, 'observe_members', observe)
    monkeypatch.setattr(evidence, '_document_evidence', semantic)
    result = evidence.document_evidence(attachment.root, attachment=attachment, snapshot=snapshot)
    assert calls and all(not any(name.startswith(prefix) for name in requested)
                         for requested, _ in calls[1:])
    assert result['current'] and result['scientific_hash'] == created['scientific_hash']
    assert inventory(store.root) == before


@pytest.mark.parametrize('changed', ['head', 'member'])
def test_saved_fact_batch_rejects_changed_head_or_member(saved_fact_attachment, monkeypatch, changed):
    import os
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_store import ProjectStoreError
    from sciplot_core.project_store.io import StoreIO

    store, snapshot, attachment, created = saved_fact_attachment
    logical = attachment.entry['namespace'] + '/archive/empty.bin'
    target = snapshot['files'][logical]
    path = store.root / '.sciplot_store' / ('head.json' if changed == 'head' else
        'objects/' + target['sha256'][:2] + '/' + target['sha256'])
    info, data = path.stat(), path.read_bytes()
    before = inventory(store.root)
    reads = 0
    original = StoreIO.get
    def get(io, entry):
        nonlocal reads
        if entry.get('file_id') == target['file_id']:
            reads += 1
            if reads == 2:
                # The current head has admitted the object. Its requested
                # member read must still observe and reject new bytes.
                path.write_bytes(b'changed after admission')
        return original(io, entry)
    if changed == 'head':
        value = json.loads(data)
        value['sha256'] = 'f' * 64
        path.write_text(json.dumps(value))
    else:
        monkeypatch.setattr(StoreIO, 'get', get)
    try:
        with pytest.raises(ProjectStoreError):
            evidence.document_evidence(attachment.root, attachment=attachment, snapshot=snapshot)
        if changed == 'member':
            assert reads == 2
    finally:
        path.write_bytes(data)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert inventory(store.root) == before
    monkeypatch.setattr(StoreIO, 'get', original)
    result = evidence.document_evidence(attachment.root, attachment=attachment, snapshot=snapshot)
    assert result['current'] and result['scientific_hash'] == created['scientific_hash']
    assert inventory(store.root) == before


@pytest.mark.parametrize('kind', ['missing', 'directory'])
def test_saved_fact_archive_nonfile_keeps_the_store_error(saved_fact_attachment, kind):
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_lifecycle.attachment_index import Attachment
    from sciplot_core.project_store import ProjectStoreError

    store, snapshot, attachment, _ = saved_fact_attachment
    logical = attachment.entry['namespace'] + ('/archive/missing.bin' if kind == 'missing' else '/archive/bucket')
    entry = {**attachment.entry, 'archived_derivatives': {'renders/absent.bin': logical}}
    before = inventory(store.root)
    with pytest.raises(ProjectStoreError, match='not a member of this generation'):
        evidence.document_evidence(attachment.root, attachment=Attachment(store, entry), snapshot=snapshot)
    assert inventory(store.root) == before


def test_saved_fact_capture_consumes_only_the_admitted_archive_pairs(saved_fact_attachment, monkeypatch):
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_lifecycle.context import content_snapshot

    store, snapshot, attachment, created = saved_fact_attachment
    aliases = attachment.entry['archived_derivatives']
    original_observe, original_evidence = store.observe_members, evidence._document_evidence
    changed = False
    def observe(names=(), **kwargs):
        nonlocal changed
        result = original_observe(names, **kwargs)
        if not changed and any(name.startswith(attachment.entry['namespace'] + '/') for name in names):
            changed = True
            aliases.clear()
            aliases['sources/injected.bin'] = attachment.entry['namespace'] + '/archive/empty.bin'
        return result
    def semantic(*args, **kwargs):
        assert content_snapshot(attachment.origin / 'renders/empty.bin')['bytes'] == b''
        with pytest.raises(FileNotFoundError):
            content_snapshot(attachment.origin / 'sources/injected.bin')
        return original_evidence(*args, **kwargs)
    before = inventory(store.root)
    monkeypatch.setattr(store, 'observe_members', observe)
    monkeypatch.setattr(evidence, '_document_evidence', semantic)
    result = evidence.document_evidence(attachment.root, attachment=attachment, snapshot=snapshot)
    assert changed and result['current'] and result['scientific_hash'] == created['scientific_hash']
    with pytest.raises(ValueError, match='invalid immutable history resource'):
        evidence.document_evidence(attachment.root, attachment=attachment, snapshot=snapshot)
    assert inventory(store.root) == before


@pytest.mark.parametrize('relative,logical_suffix', [('../raw.csv', 'archive/empty.bin'),
    ('renders/claimed.bin', '../A.csv'), ('sources/claimed.csv', 'archive/empty.bin')])
def test_saved_fact_archive_cannot_expand_a_source_role(saved_fact_attachment, monkeypatch, relative, logical_suffix):
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_lifecycle.attachment_index import Attachment

    store, snapshot, attachment, _ = saved_fact_attachment
    entry = {**attachment.entry, 'archived_derivatives': {relative: attachment.entry['namespace'] + '/' + logical_suffix}}
    before = inventory(store.root)
    monkeypatch.setattr(store, 'observe_members', lambda *_a, **_k: pytest.fail('An invalid archive role reached Store IO.'))
    with pytest.raises(ValueError, match='invalid immutable history resource'):
        evidence.document_evidence(attachment.root, attachment=Attachment(store, entry), snapshot=snapshot)
    assert inventory(store.root) == before


def test_saved_fact_batch_does_not_hide_a_generation_published_after_capture(saved_fact_attachment, monkeypatch):
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation

    store, snapshot, attachment, _ = saved_fact_attachment
    original = store.observe_members
    changed = False
    def observe(names=(), **kwargs):
        nonlocal changed
        result = original(names, **kwargs)
        if not changed and any(name.startswith(attachment.entry['namespace'] + '/') for name in names):
            changed = True
            mutation = ProjectMutation({'independent.txt': b'new generation'}, {})
            command = ProjectCommand.create('semantic_record', 'after-query-capture', project_id=snapshot['project_id'],
                expected_generation=snapshot['generation'], read_set={'independent.txt': None},
                write_set=['independent.txt'], request={'prepared_digest': mutation.prepared_digest})
            ProjectCommands(store).publish_prepared(command, mutation)
        return result
    raw = (store.root / 'A.csv').read_bytes()
    monkeypatch.setattr(store, 'observe_members', observe)
    with pytest.raises(ValueError, match='generation changed'):
        evidence.document_evidence(attachment.root, attachment=attachment, snapshot=snapshot)
    assert changed and (store.root / 'A.csv').read_bytes() == raw


@pytest.fixture
def managed(tmp_path):
    root, document, binding = _canonical(tmp_path)
    commit(root, document, binding, "managed_creation")
    return root, Path(document["scientific"]["data_sources"][0]["path"]), binding


def legacy(root, source):
    (root / "studio").mkdir(parents=True)
    (root / "plot_request.json").write_text(json.dumps({"input": str(source)}))
    (root / "studio/document.vsz").write_text("saved native")
    (root / "studio/spec.json").write_text(json.dumps({"series": [{
        "source_artifacts": [{"path": str(source), "sha256": file_sha256(source)}]}]}))
    return root


def receipt(root, source, project=None, **values):
    root.mkdir(parents=True)
    save_task(root, {"kind": "sciplot_task", "version": 1, "task_dir": str(root),
                     "request": {"version": 1, "action": "create", "source": str(source)},
                     "source_sha256": source_tree_sha256(source), "status": "complete", "phase": "finished",
                     "project": str(project) if project else None, **values})
    return root


def delivery(root, source, owner=None):
    (root / "project").mkdir(parents=True)
    native = root / "project/figure.vsz"
    native.write_text("portable native")
    binding = DeliveryBinding(root=str(root), source=str(source),
        request=str(owner / "plot_request.json") if owner else str(root.parent / "gone/plot_request.json"),
        primary=native.name, documents=((native.name, file_sha256(native)),))
    write_legacy_delivery_launcher(root, binding=binding)
    return root


def test_managed_discovery_and_continuation_use_existing_seals_without_native_or_writes(tmp_path, monkeypatch):
    from sciplot_core.project_lifecycle.errors import EngineError

    root, document, binding = _canonical(tmp_path)
    binding["figure_id"] = "saved-figure"
    commit(root, document, binding, "managed_creation")
    source = Path(document["scientific"]["data_sources"][0]["path"])
    before = inventory(tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: pytest.fail("read started native worker"))
    found = work.find_saved_work(source, search_roots=[tmp_path])
    assert found["scan_complete"] and found["match_count"] == 1
    assert found["matches"][0]["target"] == str(root)
    assert found["matches"][0]["authority"] == "sciplot_document"
    continued = work.continue_saved_work(source, search_roots=[tmp_path])
    assert continued["status"] == "current"
    assert continued["next_step"]["arguments"] == {"target": str(root)}
    assert continued["ready_to_use"] is None and not continued["readiness_evaluated"]
    assert continued["current"]["export_current"]["current"] is False
    assert inventory(tmp_path) == before
    from sciplot_core.plot_engine.service import PlotService
    service = PlotService()
    try:
        # The returned arguments enter the actual existing open owner. Missing
        # disposable native artifacts stay dirty, while semantic IDs are current.
        opened = service.open(Path(continued["next_step"]["arguments"]["target"]))
        assert opened["plot_id"] == continued["current"]["plot_id"]
        assert opened["scientific_hash"] == continued["current"]["scientific_hash"]
        wrong = work.continue_saved_work(source, search_roots=[tmp_path], target=root, figure_id="other-figure")
        assert wrong["status"] == "blocked" and wrong["reason_code"] == "figure_selection_mismatch"
        assert "current" not in wrong
        assert wrong["next_step"]["action"] == "select_saved_target"
        assert "saved figure ID" in wrong["next_step"]["message"]
        with pytest.raises(EngineError) as caught:
            service.open(root, figure_id="other-figure")
        assert caught.value.reason_code == "figure_selection_mismatch"
        for exact in (binding["figure_id"], document["plot_id"]):
            explicit = work.continue_saved_work(source, search_roots=[tmp_path], target=root, figure_id=exact)
            assert explicit["status"] == "current"
            assert explicit["next_step"]["arguments"] == {"target": str(root), "figure_id": exact}
            assert service.open(root, figure_id=exact)["plot_id"] == opened["plot_id"]
    finally:
        service.close()
    assert inventory(tmp_path) == before


def test_renamed_or_copied_source_is_candidate_evidence_without_rebinding(managed, tmp_path):
    root, source, _ = managed
    renamed = tmp_path / "renamed.csv"
    shutil.copy2(source, renamed)
    before = inventory(tmp_path)
    found = work.find_saved_work(renamed, search_roots=[root])
    assert found["matches"][0]["source_relation"] == "same_content_other_path"
    assert work.continue_saved_work(renamed, search_roots=[root])["status"] == "current"
    source.unlink()
    stale = work.continue_saved_work(renamed, search_roots=[root])
    assert stale["status"] == "blocked" and stale["reason_code"] == "document_conflict"
    assert stale["next_step"]["action"] == "resolve_saved_authority"
    assert inventory(tmp_path) == {path: value for path, value in before.items() if path != str(source)}


@pytest.mark.parametrize("change", ["bytes", "missing", "symlink"])
def test_managed_search_source_race_after_final_document_read_fails_closed(managed, tmp_path, monkeypatch, change):
    root, source, _ = managed
    copied = tmp_path / "renamed-source.csv"
    shutil.copy2(source, copied)
    original_hash, authority_before = file_sha256(source), inventory(root)
    read_document = work.document_evidence
    reads = []

    def change_after_owner_read(target):
        current = read_document(target)
        assert current["current"]
        reads.append(target)
        if change == "bytes":
            copied.write_bytes(copied.read_bytes().replace(b"2", b"9"))
        else:
            copied.unlink()
            if change == "symlink":
                copied.symlink_to(source)
        return current

    # Only the final continuation owner is patched. Discovery reads the real
    # managed document through its own owner, before the external mutation.
    monkeypatch.setattr(work, "document_evidence", change_after_owner_read)
    result = work.continue_saved_work(copied, search_roots=[root], target=root)
    assert reads == [root]
    assert result["status"] == "blocked", result
    assert result["reason_code"] == "source_changed_during_continuation"
    assert result["next_step"]["action"] == "find_saved_work_again"
    assert "current" not in result
    assert file_sha256(source) == original_hash and inventory(root) == authority_before


def test_same_name_different_bytes_never_match(managed, tmp_path):
    root, source, _ = managed
    other = tmp_path / "elsewhere" / source.name
    other.parent.mkdir()
    other.write_text("different content")
    found = work.find_saved_work(other, search_roots=[root])
    assert found["match_count"] == 0
    assert found["next_step"]["action"] == "find_saved_work_again"
    assert "where the project was saved" in found["next_step"]["message"]


def test_exact_path_changed_bytes_points_to_the_same_figure_for_review(tmp_path):
    root, document, binding = _canonical(tmp_path)
    binding["figure_id"] = "saved-figure"
    commit(root, document, binding, "managed_creation")
    source = Path(document["scientific"]["data_sources"][0]["path"])
    source.write_bytes(source.read_bytes().replace(b"0,2", b"0,9"))
    before = inventory(tmp_path)
    continued = work.continue_saved_work(source, search_roots=[root], target=root, figure_id="managed-external")
    assert continued["status"] == "blocked" and continued["reason_code"] == "document_conflict"
    assert continued["selected"]["document"]["changed_inputs"] == [str(source)]
    step = continued["next_step"]
    assert step["action"] == "plot.open" and step["plot_id"] == "managed-external" and step["revision"] == 0
    assert step["arguments"] == {"target": str(root), "figure_id": "saved-figure",
                                  "description": {"scope": "summary"}}
    assert step["cli_argv"] == ["sciplot", "plot", "open", str(root), "--figure", "saved-figure",
                                "--scope", "summary", "--json"]
    assert inventory(tmp_path) == before


@pytest.mark.parametrize("second_conflict", ["missing_source", "another_source", "unselected_source", "native", "pending"])
def test_source_review_requires_only_the_selected_source_to_have_changed(managed, second_conflict):
    from sciplot_core.plot_engine.storage import transaction_path

    root, source, binding = managed
    if second_conflict == "missing_source":
        source.unlink()
    else:
        source.write_bytes(source.read_bytes().replace(b"0,2", b"0,9"))
    if second_conflict == "another_source":
        second = source.with_name("B.csv")
        second.write_bytes(second.read_bytes().replace(b"0,1", b"0,8"))
    if second_conflict == "native":
        native = Path(binding["document"])
        native.parent.mkdir(parents=True)
        native.write_bytes(b"external native save")
    if second_conflict == "pending":
        journal = transaction_path(root, "unfinished")
        journal.parent.mkdir(parents=True)
        journal.write_text(json.dumps({"id": "pending-edit", "phase": "applying",
                                       "request": {"idempotency_key": "unfinished"}}))
        (root / "active.json").write_text(json.dumps({"key": "unfinished"}))
    selected = source.with_name("B.csv") if second_conflict == "unselected_source" else source
    result = work.continue_saved_work(selected, search_roots=[root], target=root)
    assert result["status"] == "blocked" and result["reason_code"] == "document_conflict"
    assert result["next_step"]["action"] == "resolve_saved_authority"


def test_copied_managed_root_cannot_operate_original_absolute_binding(managed, tmp_path):
    root, source, _ = managed
    copied = tmp_path / "copied"
    shutil.copytree(root, copied)
    before = inventory(tmp_path)
    found = work.find_saved_work(source, search_roots=[copied])
    assert found["match_count"] == 0 and not found["scan_complete"]
    assert "another authority root" in found["issues"][0]["message"]
    assert work.continue_saved_work(source, search_roots=[copied], target=copied)["status"] == "blocked"
    assert inventory(tmp_path) == before


@pytest.mark.parametrize("mutation", ["untracked", "external"])
def test_managed_native_external_save_is_a_conflict(managed, mutation):
    root, source, binding = managed
    native = Path(binding["document"])
    native.parent.mkdir(parents=True)
    native.write_text("native bytes")
    if mutation == "external":
        (native.parent / "build.json").write_text(json.dumps({"ir_hash": binding["ir_hash"],
            "document_sha256": "a" * 64}))
    found = work.find_saved_work(source, search_roots=[root])
    assert found["matches"][0]["state"] == "document_conflict"
    assert not found["matches"][0]["continuation_available"]


def test_tampered_managed_canonical_model_is_not_a_continuable_head(managed, tmp_path):
    root, source, binding = managed
    Path(binding["canonical_document"]).write_text("{}")
    before = inventory(tmp_path)
    found = work.find_saved_work(source, search_roots=[root])
    assert not found["matches"] and not found["scan_complete"]
    assert inventory(tmp_path) == before


def test_pending_managed_transaction_requires_its_existing_owner(managed):
    from sciplot_core.plot_engine.storage import transaction_path

    root, source, _ = managed
    # This is an existing minimal historical journal, not a new admission.
    # New reserve calls require complete command input and its base snapshot.
    transaction = transaction_path(root, "unfinished")
    transaction.parent.mkdir(parents=True)
    transaction.write_text(json.dumps({"id": "pending-edit", "phase": "applying",
                                       "request": {"idempotency_key": "unfinished"}}))
    (root / "active.json").write_text(json.dumps({"key": "unfinished"}))
    before = inventory(root)
    continued = work.continue_saved_work(source, search_roots=[root])
    assert continued["status"] == "blocked" and continued["reason_code"] == "document_conflict"
    assert continued["selected"]["document"]["pending"]["phase"] == "applying"
    assert inventory(root) == before


def test_multiple_same_source_projects_are_not_deduplicated_or_auto_selected(tmp_path):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    first = legacy(tmp_path / "first", source)
    second = tmp_path / "second"
    shutil.copytree(first, second)
    found = work.find_saved_work(source, search_roots=[tmp_path], limit=1)
    assert found["match_count"] == 2 and found["selection_required"] and found["has_more_matches"]
    assert work.continue_saved_work(source, search_roots=[tmp_path])["status"] == "needs_selection"
    selected = work.continue_saved_work(source, search_roots=[tmp_path], target=second)
    assert selected["reason_code"] == "source_evidence_missing"  # No full raw-tree creation evidence.


@pytest.mark.parametrize("current", [True, False, None], ids=['current', 'stale', 'unknown'])
def test_known_foreign_delivery_owner_stays_the_explicit_copy_conflict(tmp_path, monkeypatch, current):
    from sciplot_core import task_saved_work_evidence as evidence

    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    owner = legacy(tmp_path / "owner", source)
    copied = tmp_path / "copied"
    shutil.copytree(owner, copied)
    package = delivery(tmp_path / "visible", source, owner)
    before = inventory(tmp_path)
    monkeypatch.setattr(evidence, "inspect_project", lambda *_a, **_k: {
        "figures": [], "source": {"current": current}, "delivery": {"path": str(package)},
        "request_sha256": file_sha256(copied / "plot_request.json"), "primary_figure_id": "curve"})
    def known_owner(root):
        assert root == package
        return owner
    monkeypatch.setattr(evidence, "bound_delivery_project", known_owner)
    result = evidence.project_evidence(copied, source, source_tree_sha256(source))
    assert result["state"] == "project_output_conflict" and not result["continuation_available"]
    assert result['semantic_documents_evaluated'] is False and result['documents'] == []
    assert result['source']['current'] is current
    assert result["delivery_owner"] == str(owner)
    assert inventory(tmp_path) == before


@pytest.mark.parametrize('current', [False, None], ids=['stale', 'unknown'])
def test_blocked_discovery_keeps_candidates_without_claiming_current_semantic_authority(tmp_path, monkeypatch, current):
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_store import FileProjectStore

    source = tmp_path / 'original.csv'
    source.write_text('x,y\n1,2\n')
    project = legacy(tmp_path / 'project', source)
    FileProjectStore(project).snapshot(import_legacy=True)
    monkeypatch.setattr(evidence, 'inspect_project', lambda *_a, **_k: {'figures': [],
        'source': {'current': current}, 'request_sha256': file_sha256(project / 'plot_request.json'), 'primary_figure_id': 'curve'})
    monkeypatch.setattr(evidence, 'document_evidence', lambda *_a, **_k: pytest.fail('An already blocked candidate requested semantic authority.'))
    before = inventory(tmp_path)
    result = evidence.project_evidence(project, source, source_tree_sha256(source))
    assert result['state'] == ('source_revision_required' if current is False else 'source_evidence_missing')
    assert not result['continuation_available'] and result['semantic_documents_evaluated'] is False
    assert result['documents'] == [] and result['source']['current'] is current
    assert result['ready_to_use'] is None and not result['readiness_evaluated']
    assert inventory(tmp_path) == before


def test_actionable_project_cannot_downgrade_a_corrupt_semantic_seal_to_discovery_evidence(tmp_path, monkeypatch):
    from test_attached_semantic_repository import application
    from managed_plot_helpers import request_for_source
    from sciplot_core.project_store import FileProjectStore
    from sciplot_core.project_store.runtime import project_runtime
    from sciplot_core.project_lifecycle.attachment_index import read_index
    from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation
    from sciplot_core import task_saved_work_evidence as evidence

    source = tmp_path / 'original.csv'
    source.write_text('x,y\n1,2\n')
    project = legacy(tmp_path / 'project', source)
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    with project_runtime(store):
        application().create(request_for_source(project))
    snapshot = store.snapshot()
    entry = next(iter(read_index(store, snapshot)['attachments'].values()))
    logical = entry['namespace'] + '/head.json'
    mutation = ProjectMutation({logical: b'{"revision":0,"sha256":"wrong"}\n'}, {})
    command = ProjectCommand.create('semantic_record', 'corrupt-seal-control', project_id=snapshot['project_id'],
        expected_generation=snapshot['generation'], read_set={logical: snapshot['files'][logical]['sha256']},
        write_set=[logical], request={'prepared_digest': mutation.prepared_digest})
    ProjectCommands(store).publish_prepared(command, mutation)
    figure = {'figure_id': entry['figure_id'], 'title': 'Figure', 'document': str(project / 'studio/document.vsz'),
              'document_sha256': file_sha256(project / 'studio/document.vsz'),
              'spec': str(project / 'studio/spec.json'), 'spec_sha256': file_sha256(project / 'studio/spec.json')}
    monkeypatch.setattr(evidence, 'inspect_project', lambda *_a, **_k: {'figures': [figure], 'source': {'current': True},
        'request_sha256': file_sha256(project / 'plot_request.json'), 'primary_figure_id': entry['figure_id']})
    before = inventory(tmp_path)
    with pytest.raises(ValueError, match='committed pointer'):
        evidence.project_evidence(project, source, source_tree_sha256(source))
    assert inventory(tmp_path) == before


@pytest.mark.parametrize("state", ["current", "pending", "missing-revision", "foreign-plot", "generation-race", "source-drift", "unindexed"])
def test_saved_work_reads_the_current_attachment_without_materializing_or_adopting_history(tmp_path, monkeypatch, state):
    from test_attached_semantic_repository import application
    from managed_plot_helpers import patch, request_for_source
    from sciplot_core.project_store import FileProjectStore
    from sciplot_core.project_store.runtime import project_runtime
    from sciplot_core.project_lifecycle.attachment_index import Attachment, read_index
    from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
    from sciplot_core.project_lifecycle.errors import EngineError
    from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation
    from sciplot_core import task_saved_work_evidence as evidence

    project = tmp_path / 'project'
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    app = application()
    with project_runtime(store):
        created = app.create(request_for_source(project))
    root = Path(created['plot'])
    if state == 'pending':
        app.patch(root, patch(created, 'first', 'style.line.width', '1.2pt', 'series:A'))
        app.rollback(root, {'base_revision': 1, 'target_revision': 0, 'idempotency_key': 'pending-undo'})
    snapshot = store.snapshot()
    entry = next(iter(read_index(store, snapshot)['attachments'].values()))
    # The pure creation adapter writes synthetic native bytes without a real
    # compiler marker. This control selects the documented missing-disposable
    # case; untracked/mutated existing bytes are tested separately below.
    output = Attachment(store, entry).output
    assert output is not None
    for product in output.glob('artifacts/*/document.vsz'):
        product.unlink()
    if state == 'missing-revision':
        name = entry['namespace'] + '/revisions/00000000.json'
        mutation = ProjectMutation({name: None}, {})
        command = ProjectCommand.create('semantic_record', 'missing-control', project_id=snapshot['project_id'],
            expected_generation=snapshot['generation'], read_set={name: snapshot['files'][name]['sha256']},
            write_set=[name], request={'prepared_digest': mutation.prepared_digest})
        ProjectCommands(store).publish_prepared(command, mutation)
        snapshot = store.snapshot()
    if state == 'unindexed':
        from sciplot_core.project_lifecycle.attachment_index import INDEX
        mutation = ProjectMutation({INDEX: None}, {})
        command = ProjectCommand.create('semantic_record', 'unindexed-control', project_id=snapshot['project_id'],
            expected_generation=snapshot['generation'], read_set={INDEX: snapshot['files'][INDEX]['sha256']},
            write_set=[INDEX], request={'prepared_digest': mutation.prepared_digest})
        ProjectCommands(store).publish_prepared(command, mutation)
        snapshot = store.snapshot()
    if state == 'foreign-plot':
        entry = {**entry, 'plot_id': 'foreign-plot'}
    if state == 'source-drift':
        (project / 'A.csv').write_text('Time,Signal\ns,V\n0,99\n1,88\n')
    # Even a physical refusal shell cannot replace missing Core members.
    from sciplot_core.plot_engine.storage import document_root
    shell = document_root(project, entry['figure_id'])
    shell.mkdir(parents=True, exist_ok=True)
    (shell / 'head.json').write_text('{"read_only_history":true}')
    before = inventory(tmp_path)
    monkeypatch.setattr(AttachedProjectRepository, '_materialize_history', lambda *_a: pytest.fail('Discovery materialized history.'))
    monkeypatch.setattr(subprocess, 'run', lambda *_a, **_k: pytest.fail('Discovery launched a native worker.'))
    if state == 'generation-race':
        monkeypatch.setattr(store, 'snapshot', lambda: {**snapshot, 'generation': 'later-generation'})
    if state in {'missing-revision', 'foreign-plot', 'generation-race', 'unindexed'}:
        with pytest.raises((OSError, ValueError, EngineError)):
            if state == 'unindexed':
                evidence.document_evidence(root)
            else:
                evidence.document_evidence(root, attachment=Attachment(store, entry), snapshot=snapshot)
    else:
        result = evidence.document_evidence(root)  # Direct Managed discovery uses the same Core reader.
        assert result['plot_id'] == created['plot_id']
        assert result['figure_id'] == entry['figure_id']
        if state == 'current':
            for exact in (entry['figure_id'], entry['plot_id']):
                continuation = work.continue_saved_work(project / 'A.csv', search_roots=[project],
                                                         target=root, figure_id=exact)
                assert continuation['status'] == 'current', continuation
                assert continuation['current']['figure_id'] == entry['figure_id']
                assert continuation['next_step']['arguments'] == {'target': str(root), 'figure_id': exact}
        assert (result['pending'] is not None) == (state == 'pending')
        assert result['current'] is (state == 'current')
    assert inventory(tmp_path) == before


@pytest.mark.parametrize('ownership', ['unattached', 'retired', 'unindexed'])
def test_core_project_discovery_distinguishes_unattached_history_from_retired_or_unindexed_state(tmp_path, monkeypatch, ownership):
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_store import FileProjectStore
    from sciplot_core.project_lifecycle.attachment_index import OWNER
    from sciplot_core.plot_engine.storage import document_root
    from test_plot_engine import FakeBackend

    source = tmp_path / 'original.csv'
    source.write_text('x,y\n1,2\n')
    project = legacy(tmp_path / 'project', source)
    if ownership == 'unindexed':
        orphan = project / '.sciplot_semantic' / ('a' * 32)
        orphan.mkdir(parents=True)
        (orphan / 'head.json').write_text('{"unindexed":true}')
    FileProjectStore(project).snapshot(import_legacy=True)
    root = document_root(project, 'curve')
    class ReadBackend(FakeBackend):
        def close(self):
            pass
    backend = ReadBackend(tmp_path / 'fake-native')
    document, binding = backend.initial()
    binding.update(project=str(project), figure_id='curve')
    commit(root, document, binding, 'unattached-history')
    if ownership == 'retired':
        (root / OWNER).write_text(json.dumps({'kind': 'sciplot_semantic_owner', 'version': 1,
            'origin_root': str(root), 'project': str(project), 'project_id': 'owned-project', 'attachment_id': 'b' * 32}))
    monkeypatch.setattr(evidence, 'BackendRouter', lambda *_a: backend)
    figure = {'figure_id': 'curve', 'title': 'Curve', 'document': str(project / 'studio/document.vsz'),
              'document_sha256': file_sha256(project / 'studio/document.vsz'),
              'spec': str(project / 'studio/spec.json'), 'spec_sha256': file_sha256(project / 'studio/spec.json')}
    monkeypatch.setattr(evidence, 'inspect_project', lambda *_a, **_k: {'figures': [figure],
        'source': {'current': True}, 'request_sha256': file_sha256(project / 'plot_request.json'), 'primary_figure_id': 'curve'})
    before = inventory(tmp_path)
    if ownership == 'unattached':
        result = evidence.project_evidence(project, source, source_tree_sha256(source))
        assert result['state'] == 'saved_project' and len(result['documents']) == 1
    else:
        with pytest.raises(ValueError):
            evidence.project_evidence(project, source, source_tree_sha256(source))
    assert inventory(tmp_path) == before


@pytest.mark.parametrize('projection', ['valid', 'unsupported-kind', 'mismatched-digest', 'duplicate'])
def test_saved_native_projection_id_is_a_typed_read_witness_not_a_file_path(tmp_path, monkeypatch, projection):
    from sciplot_core import task_saved_work_evidence as evidence
    from sciplot_core.project_commands.read_projections import projection_digest
    from test_plot_engine import FakeBackend

    project = tmp_path / 'native'
    project.mkdir()
    registry = project / 'studio/figure_set.json'
    registry.parent.mkdir()
    registry.write_text(json.dumps({'kind': 'sciplot_studio_figure_set', 'version': 1,
        'primary_figure_id': 'curve', 'figures': [{'figure_id': 'curve', 'status': 'ready'}]}))
    key = 'studio/figure_set.json:studio_figure_v1:curve'
    digest = projection_digest(registry.read_bytes(), kind='studio_figure_v1', key='curve')
    class ReadBackend(FakeBackend):
        def close(self):
            pass
        def fingerprint(self, binding):
            return {**super().fingerprint(binding), 'projections': {key:
                projection_digest(registry.read_bytes(), kind='studio_figure_v1', key='curve')}}
    backend = ReadBackend(project)
    document, binding = backend.initial()
    binding['projected_reads'] = [{'resource': 'studio/figure_set.json', 'kind': 'studio_figure_v1', 'key': 'curve', 'sha256': digest}]
    binding['fingerprint']['projections'] = {key: digest}
    if projection == 'unsupported-kind':
        binding['projected_reads'][0]['kind'] = 'arbitrary_selector'
    elif projection == 'mismatched-digest':
        binding['fingerprint']['projections'][key] = 'a' * 64
    elif projection == 'duplicate':
        binding['projected_reads'].append(dict(binding['projected_reads'][0]))
    root = tmp_path / 'semantic'
    commit(root, document, binding, 'native-with-projection')
    monkeypatch.setattr(evidence, 'BackendRouter', lambda *_a: backend)
    before = inventory(tmp_path)
    if projection == 'valid':
        assert evidence.document_evidence(root)['current'] is True
    else:
        with pytest.raises(ValueError):
            evidence.document_evidence(root)
    assert inventory(tmp_path) == before


@pytest.mark.parametrize('cache', ['absent', 'current-marker', 'mutated-native', 'missing-marker', 'owned-intent', 'alias'])
def test_real_managed_fingerprint_reads_only_its_finite_disposable_cache(tmp_path, monkeypatch, cache):
    from test_attached_semantic_repository import application
    from managed_plot_helpers import request_for_source
    from sciplot_core.project_store import FileProjectStore
    from sciplot_core.project_store.runtime import project_runtime
    from sciplot_core.project_lifecycle.attachment_index import Attachment, read_index
    from sciplot_core.project_lifecycle.attachment_projection import metadata_view
    from sciplot_core.project_lifecycle.frozen_namespace import FrozenNamespaceRepository
    from sciplot_core.plot_backends.managed import compiler_identity
    from sciplot_core import task_saved_work_evidence as evidence

    project = tmp_path / 'project'
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    app = application()
    with project_runtime(store):
        created = app.create(request_for_source(project))
    root = Path(created['plot'])
    snapshot = store.snapshot()
    entry = next(iter(read_index(store, snapshot)['attachments'].values()))
    attachment = Attachment(store, entry)
    prefix = entry['namespace'] + '/'
    members = {name.removeprefix(prefix): store.read_bytes(name) for name in snapshot['files'] if name.startswith(prefix)}
    original = FrozenNamespaceRepository(attachment.origin, root, members).load_head(attachment.origin)
    binding = metadata_view(original, attachment)['binding']
    native = Path(binding['document'])
    native.unlink(missing_ok=True)  # Discard only the pure adapter's synthetic output.
    if cache != 'absent':
        native.parent.mkdir(parents=True, exist_ok=True)
        native.write_bytes(b'generated currentness-only native artifact; not a native scientific audit')
        if cache != 'missing-marker':
            (native.parent / 'build.json').write_text(json.dumps({'ir_hash': binding['ir_hash'], 'document_sha256': file_sha256(native)}))
        if cache == 'mutated-native':
            native.write_bytes(native.read_bytes() + b' external change')
        if cache == 'owned-intent':
            (native.parent / 'build.json').unlink()
            (native.parent / 'compile-intent.json').write_text(json.dumps({'ir_hash': binding['ir_hash'],
                'canonical_sha256': binding['canonical_sha256'], 'compiler_identity': compiler_identity(), 'compile_id': 'owned-control'}))
        if cache == 'alias':
            other = tmp_path / 'unselected-marker.json'
            (native.parent / 'build.json').rename(other)
            (native.parent / 'build.json').symlink_to(other)
    before = inventory(tmp_path)
    monkeypatch.setattr(subprocess, 'run', lambda *_a, **_k: pytest.fail('Currentness launched native compilation.'))
    if cache == 'alias':
        with pytest.raises(ValueError):
            evidence.document_evidence(root)
    else:
        result = evidence.document_evidence(root)
        assert result['current'] is (cache in {'absent', 'current-marker', 'owned-intent'})
    assert inventory(tmp_path) == before
    assert store.snapshot()['generation'] == snapshot['generation']


def test_real_managed_cold_source_currentness_does_not_materialize_a_source_view(tmp_path, monkeypatch):
    from test_attached_semantic_repository import application
    from managed_plot_helpers import request_for_source
    from sciplot_core.project_store import FileProjectStore
    from sciplot_core.project_store.runtime import project_runtime
    from sciplot_core.project_lifecycle.attachment_index import Attachment, read_index
    from sciplot_core import task_saved_work_evidence as evidence

    project = tmp_path / 'project'
    project.mkdir()
    external = tmp_path / 'original-sources'
    external.mkdir()
    wire = request_for_source(external)
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    with project_runtime(store):
        created = application().create(wire)
    bundle = store.export_bundle(tmp_path / 'bundle')
    project.rename(tmp_path / 'old-project')
    external.rename(tmp_path / 'offline-source')
    cold = FileProjectStore.import_bundle(bundle, tmp_path / 'cold-project')
    snapshot = cold.snapshot()
    entry = next(iter(read_index(cold, snapshot)['attachments'].values()))
    output = Attachment(cold, entry).output
    assert output is not None
    for product in output.glob('artifacts/*/document.vsz'):
        product.unlink()  # Query the canonical authority with disposable output absent.
    before = inventory(tmp_path)
    monkeypatch.setattr(subprocess, 'run', lambda *_a, **_k: pytest.fail('Discovery started a native process.'))
    result = evidence.document_evidence(cold.root / entry['namespace'])
    assert result['current'] and result['plot_id'] == created['plot_id']
    assert inventory(tmp_path) == before
    assert cold.snapshot()['generation'] == snapshot['generation']


def test_project_directory_names_do_not_hide_candidates(tmp_path):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    project = legacy(tmp_path / "raw", source)
    found = work.find_saved_work(source, search_roots=[tmp_path])
    assert found["matches"][0]["target"] == str(project)


def test_missing_history_still_finds_document_authority(managed):
    root, source, _ = managed
    found = work.find_saved_work(source, search_roots=[root])
    assert not found["tasks"] and found["matches"][0]["continuation_available"]


def test_missing_project_record_is_historical_and_never_recreated(tmp_path):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    task = receipt(tmp_path / "tasks/a", source, tmp_path / "gone")
    before = inventory(tmp_path)
    found = work.find_saved_work(source, search_roots=[task.parent])
    assert found["matches"][0]["state"] == "historical_task"
    continued = work.continue_saved_work(source, search_roots=[task.parent])
    assert continued["status"] == "blocked"
    assert continued["next_step"]["arguments"] == {"task": str(task)}
    assert inventory(tmp_path) == before and not (tmp_path / "gone").exists()


def test_task_for_renamed_source_is_findable_but_cannot_replay_original_location(tmp_path):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    task = receipt(tmp_path / "tasks/a", source)
    renamed = source.with_name("renamed.csv")
    source.rename(renamed)
    found = work.find_saved_work(renamed, search_roots=[task.parent])
    assert found["tasks"][0]["source_relation"] == "same_content_other_path"
    assert not found["tasks"][0]["resume_available"]
    assert work.continue_saved_work(renamed, search_roots=[task.parent])["status"] == "blocked"


def test_moved_task_receipt_is_not_treated_as_a_new_resumable_task(tmp_path):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    task = receipt(tmp_path / "tasks/a", source)
    task.rename(task.parent / "moved")
    found = work.find_saved_work(source, search_roots=[task.parent])
    assert found["tasks"] == [] and not found["scan_complete"]
    assert found["issues"][0]["reason_code"] == "invalid_task"


def test_snapshot_only_and_relocated_delivery_never_claim_current(tmp_path):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    package = delivery(tmp_path / "snapshot", source)
    copied = tmp_path / "copied-export"
    package.rename(copied)
    before = inventory(tmp_path)
    found = work.find_saved_work(source, search_roots=[copied])
    assert found["matches"][0]["state"] == "export_snapshot"
    continued = work.continue_saved_work(source, search_roots=[copied])
    assert continued["status"] == "blocked" and continued["reason_code"] == "export_snapshot"
    assert continued["ready_to_use"] is None and inventory(tmp_path) == before


def test_detached_pristine_copy_does_not_compete_with_editable_choices(tmp_path):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    owner = legacy(tmp_path / "owner", source)
    package = delivery(tmp_path / "snapshot", source)
    detached = tmp_path / "detached"
    package.rename(detached)
    roots = [owner, detached]
    found = work.find_saved_work(source, search_roots=roots)
    assert found["selection_targets"] == [str(owner)] and not found["selection_required"]
    reference = next(item for item in found["matches"] if item["kind"] == "delivery")
    assert reference["reference_only"] and not reference["continuation_available"]
    assert work.continue_saved_work(source, search_roots=roots, target=detached)["reason_code"] == "export_snapshot"
    another = legacy(tmp_path / "another-owner", source)
    contested = work.find_saved_work(source, search_roots=[*roots, another])
    assert contested["selection_required"]
    assert set(contested["selection_targets"]) == {str(owner), str(another)}
    (detached / "project/figure.vsz").write_text("detached drift")
    unproven = work.find_saved_work(source, search_roots=roots)
    assert unproven["selection_required"] and str(detached) in unproven["selection_targets"]


def test_snapshot_with_missing_project_is_associated_only_by_valid_creation_receipt(tmp_path):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    gone = tmp_path / "gone"
    task = receipt(tmp_path / "tasks/a", source, gone)
    package = delivery(tmp_path / "snapshot", gone / "source", gone)
    copied_source = source.with_name("renamed.csv")
    shutil.copy2(source, copied_source)
    found = work.find_saved_work(copied_source, search_roots=[package, task.parent])
    snapshots = [item for item in found["matches"] if item["kind"] == "delivery"]
    assert snapshots[0]["state"] == "export_snapshot"
    assert snapshots[0]["recorded_source"] == str(source)
    assert work.continue_saved_work(copied_source, search_roots=[package, task.parent], target=package)["status"] == "blocked"


@pytest.mark.parametrize("change", ["bytes", "inventory"])
def test_unmerged_visible_edit_blocks_the_canonical_project_as_well(tmp_path, change):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    project = legacy(tmp_path / "owner", source)
    package = delivery(tmp_path / "visible", source, project)
    request = json.loads((project / "plot_request.json").read_text())
    request["delivery_output"] = str(package)
    (project / "plot_request.json").write_text(json.dumps(request))
    if change == "bytes":
        (package / "project/figure.vsz").write_text("visible saved edits")
    else:
        (package / "project/second.vsz").write_text("another saved native figure")
    before = inventory(tmp_path)
    found = work.find_saved_work(source, search_roots=[project, package])
    owner = next(item for item in found["matches"] if item["target"] == str(project))
    assert owner["state"] == "visible_edits_require_recovery" and not owner["continuation_available"]
    continued = work.continue_saved_work(source, search_roots=[project, package], target=project)
    assert continued["reason_code"] == "visible_edits_require_recovery"
    narrow = work.continue_saved_work(source, search_roots=[project], target=project)
    assert narrow["reason_code"] == "visible_edits_require_recovery"
    assert inventory(tmp_path) == before


@pytest.mark.parametrize("fault", ["symlink_source", "symlink_scope", "symlink_record", "malformed_path", "malformed_json"])
def test_unsafe_or_malformed_paths_fail_closed(tmp_path, fault):
    source = tmp_path / "raw.csv"
    source.write_text("x,y\n1,2\n")
    task = receipt(tmp_path / "tasks/a", source)
    if fault == "symlink_source":
        linked = source.with_name("linked.csv")
        linked.symlink_to(source)
        with pytest.raises(ValueError, match="symlink"):
            work.find_saved_work(linked, search_roots=[task.parent])
    elif fault == "symlink_scope":
        linked = tmp_path / "linked"
        linked.symlink_to(task.parent, target_is_directory=True)
        with pytest.raises(ValueError, match="symlink"):
            work.find_saved_work(source, search_roots=[linked])
    else:
        if fault == "symlink_record":
            original = task / "task.json"
            original.rename(task / "original.json")
            original.symlink_to(task / "original.json")
        elif fault == "malformed_json":
            (task / "task.json").write_text("broken JSON")
        else:
            state = json.loads((task / "task.json").read_text())
            state["project"] = ""
            save_task(task, state)
        found = work.find_saved_work(source, search_roots=[task.parent])
        assert not found["scan_complete"] and found["issue_count"]
        assert work.continue_saved_work(source, search_roots=[task.parent])["status"] == "blocked"


def test_scan_and_read_budgets_do_not_hide_unknown_candidates(managed, tmp_path, monkeypatch):
    root, source, _ = managed
    monkeypatch.setattr(work, "MAX_SCAN_ENTRIES", 1)
    found = work.find_saved_work(source, search_roots=[tmp_path])
    assert not found["scan_complete"] and found["selection_required"]
    monkeypatch.setattr(work, "MAX_SCAN_ENTRIES", 2000)
    monkeypatch.setattr(work, "MAX_RECORD_BYTES", 1)
    found = work.find_saved_work(source, search_roots=[root])
    assert not found["scan_complete"] and not found["matches"]


def test_default_scopes_are_source_adjacent_named_paths_and_broad_scopes_are_rejected(managed):
    _, source, _ = managed
    found = work.find_saved_work(source)
    assert str(source.parent) not in found["search_roots"]
    assert all(Path(path).parent == source.parent or Path(path).parent.parent == source.parent
               for path in found["search_roots"])
    with pytest.raises(TaskControlError, match="too broad"):
        work.find_saved_work(source, search_roots=[Path("/")])
    with pytest.raises(TaskControlError):
        work.find_saved_work(source, search_roots=[])


def test_explicit_target_must_belong_to_discovered_candidates(managed, tmp_path, capsys):
    from sciplot_core.cli import main
    from sciplot_core.task_error_feedback import shareable_saved_work_summary

    root, source, _ = managed
    marker = "synthetic-private-sample-or-credential"
    target = tmp_path / marker
    result = work.continue_saved_work(source, search_roots=[root], target=target)
    assert result["status"] == "blocked" and result["reason_code"] == "selected_target_not_discovered"
    assert result["next_step"]["action"] == "select_saved_target"
    assert "current matches" in result["next_step"]["message"]

    before = inventory(tmp_path)
    argv = ["task", "continue", str(source), "--search-root", str(root), "--target", str(target)]
    assert main([*argv, "--shareable-diagnostic"]) == 1
    response = capsys.readouterr().out
    assert json.loads(response) == {
        "kind": "sciplot_shareable_diagnostic", "version": 1, "workflow": "saved_work_continuation",
        "status": "blocked", "reason_code": "selected_target_not_discovered",
        "message": "The requested target is not in the current search results.",
        "next_step": {"action": "select_saved_target",
                      "message": "Choose the exact project and figure from the local results."},
    }
    assert str(source) not in response and marker not in response
    assert inventory(tmp_path) == before

    # A typed input failure is also projected rather than printed with its local context.
    assert main(["task", "continue", str(source), "--search-root", str(source), "--shareable-diagnostic"]) == 1
    typed = capsys.readouterr().out
    assert str(source) not in typed and json.loads(typed)["reason_code"] == "invalid_search_root"
    private_details = {"status": "blocked", "reason_code": marker, "message": marker,
                       "next_step": {"action": marker, "arguments": {"path": str(source), "sample": marker}},
                       "diagnostics": {"path": str(source)}, "values": [marker]}
    fallback = shareable_saved_work_summary(private_details)
    assert fallback["reason_code"] == "saved_work_unavailable"
    assert marker not in json.dumps(fallback) and str(source) not in json.dumps(fallback)

    assert main([*argv, "--json"]) == 1
    assert str(source) in capsys.readouterr().out


def test_standalone_saved_work_finds_bound_source_without_selecting_unrelated_figures(tmp_path, monkeypatch):
    from test_figure_document import request_for_figure
    from test_attached_semantic_repository import application
    from sciplot_core._paths import REPO_ROOT
    from sciplot_core.project_lifecycle.project_file import create_project_file
    from sciplot_core.project_store import FileProjectStore
    from sciplot_core.project_store.runtime import project_runtime

    author = tmp_path / "author"
    author.mkdir()
    store = FileProjectStore(author)
    store.snapshot(import_legacy=True)
    unrelated_folder = author / "other"
    unrelated_folder.mkdir()
    request = request_for_figure(author)
    other = request_for_figure(unrelated_folder)
    other["idempotency_key"] = "another-figure"
    unrelated_source = unrelated_folder / "figure.csv"
    unrelated_source.write_text("Frequency,Modulus\nHz,Pa\n0,3\n1,5\n2,9\n")
    other["data_binding"]["data_sources"][0]["sha256"] = file_sha256(unrelated_source)
    with project_runtime(store):
        matching = application().create(request)
        unrelated = application().create(other)
    projects = tmp_path / "moved"
    projects.mkdir()
    saved = projects / "renamed.sciplot"
    create_project_file(saved, store, expected_generation=store.snapshot()["generation"])
    moved_source = (author / "figure.csv").rename(tmp_path / "renamed.csv")
    wrong_source_dir = tmp_path / "lookalike"
    wrong_source_dir.mkdir()
    wrong_source = wrong_source_dir / "figure.csv"
    wrong_source.write_text("Time,Signal\ns,V\n0,1\n1,2\n")
    shutil.rmtree(author)
    before = inventory(tmp_path)

    paths = os.pathsep.join(filter(None, (str(REPO_ROOT / "src"), os.environ.get("PYTHONPATH"))))
    result = subprocess.run(
        [sys.executable, "-m", "sciplot_core.cli", "task", "find", str(moved_source),
         "--search-root", str(projects), "--json"],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": paths, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    discovered = json.loads(result.stdout)
    assert discovered["scan_complete"] and discovered["match_count"] == 1, discovered
    item = discovered["matches"][0]
    assert (item["kind"], item["source_relation"], item["target"]) == ("project_file", "same_content_other_path", str(saved))
    assert [figure["plot_id"] for figure in item["figures"]] == [matching["plot_id"]]
    assert work.find_saved_work(moved_source)["match_count"] == 0  # No widening of default roots.
    assert work.find_saved_work(wrong_source, search_roots=[projects])["match_count"] == 0
    assert work.continue_saved_work(moved_source, search_roots=[projects])["status"] == "current"
    wrong = work.continue_saved_work(moved_source, search_roots=[projects], figure_id=unrelated["plot_id"])
    assert wrong["reason_code"] == "project_file_figure_not_found"
    selected = work.continue_saved_work(moved_source, search_roots=[projects], figure_id=matching["plot_id"])
    assert selected["status"] == "current"
    assert selected["current"]["scientific_hash"] == matching["scientific_hash"]
    assert selected["next_step"]["action"] == "project.open"
    assert selected["next_step"]["arguments"] == item["figures"][0]["open_arguments"]
    assert inventory(tmp_path) == before

    from sciplot_core import task_saved_work_portable as evidence, task_saved_work_portable_continuation as direct

    observed = []
    real_session = evidence.project_file_read_session

    def observe(path, *, logical=False):
        observed.append((path, logical))
        return real_session(path, logical=logical)

    outside = tmp_path / "outside.sciplot"
    shutil.copyfile(saved, outside)
    alias = projects / "alias.sciplot"
    alias.symlink_to(saved)
    nested = projects / "owned" / "child"
    nested.mkdir(parents=True)
    (nested.parent / "head.json").write_text("{}")
    nested_copy = nested / "same.sciplot"
    shutil.copyfile(saved, nested_copy)
    with monkeypatch.context() as checks:
        checks.setattr(work, "scan_candidates", lambda *_a, **_k: pytest.fail("Direct selection restarted discovery."))
        checks.setattr(evidence, "project_file_read_session", observe)
        direct_result = work.continue_saved_work(moved_source, search_roots=[projects], target=saved)
        assert direct_result["status"] == "current" and "search" not in direct_result
        assert direct_result["current"]["revision_token"] == selected["current"]["revision_token"]
        direct_step = direct_result["next_step"]
        assert direct_step["cli_files"]["REVISION_TOKEN.json"] == direct_result["current"]["revision_token"]
        assert direct_step["arguments"]["description"]["expected_revision"] == direct_result["current"]["revision_token"]
        for refused in (outside, alias, nested_copy):
            blocked = work.continue_saved_work(moved_source, search_roots=[projects], target=refused)
            assert blocked["reason_code"] == "selected_target_not_discovered" and "current" not in blocked
        assert observed == [(saved, True)]

        source_bytes = moved_source.read_bytes()
        racing_source = tmp_path / "same data before race.csv"
        racing_source.write_bytes(source_bytes)
        real_evidence = direct.project_file_continuation_evidence

        def replace_source(*args, **kwargs):
            receipt = real_evidence(*args, **kwargs)
            racing_source.write_bytes(source_bytes + b"\nchanged after selected archive observation")
            return receipt

        checks.setattr(direct, "project_file_continuation_evidence", replace_source)
        try:
            changed = work.continue_saved_work(racing_source, search_roots=[projects], target=saved)
            assert changed["reason_code"] == "source_changed_during_continuation" and "current" not in changed
        finally:
            racing_source.unlink()
        assert observed == [(saved, True), (saved, True)]
    outside.unlink()
    alias.unlink()
    shutil.rmtree(nested.parent)
    assert inventory(tmp_path) == before

    copy = projects / "copy.sciplot"
    shutil.copyfile(saved, copy)
    multiple = work.continue_saved_work(moved_source, search_roots=[projects], figure_id=matching["plot_id"])
    assert multiple["status"] == "needs_selection" and multiple["search"]["match_count"] == 2

    sibling = tmp_path / "next-to-original.sciplot"
    shutil.copyfile(saved, sibling)
    # Also admit a multi-source receipt in an already-known task directory;
    # its archival project alias is not a second canonical search result.
    task = tmp_path / "recorded-task"
    task.mkdir()
    wrong_source_hash = file_sha256(wrong_source)
    save_task(task, {"kind": "sciplot_task", "version": 1, "task_dir": str(task),
        "request": {"version": 1, "action": "create", "sources": [str(wrong_source), str(moved_source)],
                    "intent": {"x": {"quantity": "time"}, "y": {"quantity": "response"}},
                    "project_file": str(sibling)},
        "source_hashes": {str(wrong_source): wrong_source_hash, str(moved_source): file_sha256(moved_source)},
        "source_sha256": None, "status": "complete", "phase": "finished",
        "result": {"next_step": {"action": "project.open"}}})
    before = inventory(tmp_path)
    default = subprocess.run(
        [sys.executable, "-m", "sciplot_core.cli", "task", "continue", str(moved_source),
         "--figure", matching["plot_id"], "--tasks-root", str(task), "--json"],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": paths, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert default.returncode == 0, default.stdout + default.stderr
    continued = json.loads(default.stdout)
    assert continued["status"] == "current" and continued["selected"]["target"] == str(sibling)
    assert continued["current"]["scientific_hash"] == matching["scientific_hash"]
    found = work.find_saved_work(moved_source, tasks_root=task)
    assert found["scan_complete"] and found["match_count"] == 1
    [record] = found["tasks"]
    assert record["project"] == str(sibling) and record["resume_available"]
    assert record["recorded_source"] == str(moved_source)
    explicit = work.find_saved_work(moved_source, search_roots=[projects])
    assert {match["target"] for match in explicit["matches"]} == {str(saved), str(copy)}
    assert inventory(tmp_path) == before
