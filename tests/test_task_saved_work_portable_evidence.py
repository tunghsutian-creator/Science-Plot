"""Portable work discovery matches actual admitted originals, not filename guesses."""
from contextlib import contextmanager
from hashlib import sha256
import json

import pytest

from sciplot_core.cli import main
from sciplot_core.native_process import PersistentWorker
from sciplot_core.project_lifecycle.context import digest
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_figure
from sciplot_core.project_store import projection
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core import task_saved_work_portable as owner


def _create(tmp_path, capsys):
    current = tmp_path / "My measured force.csv"
    sibling = tmp_path / "Other force.csv"
    current.write_text("Time,Force\ns,N\n0,1\n1,3\n2,2\n3,5\n")
    sibling.write_text("Time,Force\ns,N\n0,401\n1,621\n2,819\n3,772\n")
    archive = tmp_path / "Original paper.sciplot"
    cases = []
    for raw in (current, sibling):
        options = (["--project-file", str(archive)] if not cases else
                   ["--append-to", str(archive), "--expected-generation", cases[-1]["generation"]])
        assert main(["task", "create", str(raw), "--rule", "ordinary_xy", "--x", "time", "--y", "force",
                     *options, "--task-dir", str(tmp_path / f"create-{len(cases)}"), "--json"]) == 0
        cases.append(json.loads(capsys.readouterr().out)["result"])
    moved = archive.rename(tmp_path / "Moved saved work.sciplot")
    return moved, current, current.read_bytes(), cases


@pytest.mark.comprehensive
def test_portable_source_match_is_logical_pinned_and_never_falls_back_from_live_bytes(tmp_path, capsys, monkeypatch):
    archive, literal, raw, (figure, sibling) = _create(tmp_path, capsys)
    physical = literal.rename(tmp_path / "Renamed different basename.csv")
    sha = sha256(raw).hexdigest()
    base = archive.read_bytes(), archive.stat().st_ino
    openings = []
    selected_open = owner.project_file_read_session
    selected_observe = FileProjectStore.observe_members

    @contextmanager
    def open_exact(path, **kwargs):
        assert kwargs == {"logical": True}
        with selected_open(path, **kwargs) as session:
            openings.append(session.project_id)
            yield session

    def observe_logical(store, *args, **kwargs):
        assert store.observation_only
        assert kwargs.get("projection") is False and not kwargs.get("physical")
        return selected_observe(store, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("Discovery must not physically project, render or save a portable project.")

    with monkeypatch.context() as scoped:
        scoped.setattr(owner, "project_file_read_session", open_exact)
        scoped.setattr(FileProjectStore, "observe_members", observe_logical)
        scoped.setattr(projection, "install", forbidden)
        scoped.setattr(PersistentWorker, "run", forbidden)

        request = {"max_manifest_bytes": 1 << 20}
        match, current = owner.project_file_continuation_evidence(archive, physical, sha, **request)
        assert openings == [figure["project_id"]]
        assert match is not None and current is not None
        assert not match["figure_selection_required"] and match["source_status"] == "live"
        [chosen] = match["figures"]
        assert chosen["plot_id"] == figure["plot_id"] != sibling["plot_id"]
        assert chosen["revision_token"] == current["revision_token"] == figure["revision_token"]
        assert current["edit_targets"] and chosen["match_kind"] == "current" and not chosen["read_only"]
        assert chosen["open_arguments"]["description"]["expected_revision"] == figure["revision_token"]
        [witness] = chosen["source_matches"]
        assert witness["recorded_source"] == str(literal) and witness["sha256"] == sha
        assert witness["source_relation"] == match["source_relation"] == "same_content_other_path"

        offline, offline_current = owner.project_file_continuation_evidence(archive, literal, None, offline=True, **request)
        assert len(openings) == 2 and offline_current == current
        assert offline is not None and offline["source_status"] == offline["source_relation"] == "recorded_offline"
        assert offline["recorded_source"] == str(literal) and offline["recorded_source_sha256"] == sha
        missing_same_basename = tmp_path / "otherfolder" / literal.name
        assert owner.project_file_evidence(archive, missing_same_basename, None, offline=True, **request) is None
        literal.write_bytes(raw.replace(b"1,3", b"1,99"))
        mismatched = sha256(literal.read_bytes()).hexdigest()
        assert owner.project_file_evidence(archive, literal, mismatched, **request) is None
        assert owner.project_file_evidence(archive, literal, None, offline=True, **request) is None
    assert (archive.read_bytes(), archive.stat().st_ino) == base


@pytest.mark.comprehensive
def test_portable_match_reports_existing_pending_journal_without_authorizing_continuation(tmp_path, capsys):
    archive, literal, raw, (figure, _) = _create(tmp_path, capsys)
    with project_file_read_session(archive) as session:
        attached, _ = saved_project_file_figure(session, figure["plot_id"], exact_plot_id=True)
        root = attached.attachment.root
        # A real reserved member journal in this temporary synthetic archive.
        request = {"idempotency_key": "finite pending saved-work test"}
        with attached.lease(root):
            attached.reserve(root, {"id": digest(request["idempotency_key"]), "request": request, "phase": "planned"})
        session.save(expected_generation=session.store.snapshot()["generation"])
    signature = archive.read_bytes(), archive.stat().st_ino
    match, current = owner.project_file_continuation_evidence(
        archive, literal, sha256(raw).hexdigest(), max_manifest_bytes=1 << 20)
    assert match is not None and current is None
    [choice] = match["figures"]
    assert not match["continuation_available"] and not choice["continuation_available"]
    assert match["state"] == "project_file_pending" and choice["pending"] == {"phase": "planned"}
    assert (archive.read_bytes(), archive.stat().st_ino) == signature


@pytest.mark.comprehensive
@pytest.mark.parametrize("changed", ["archive_identity", "original_appeared"])
def test_portable_continuation_refuses_a_change_after_selecting_exact_summary(tmp_path, capsys, monkeypatch, changed):
    from sciplot_core.project_lifecycle.errors import EngineError

    archive, literal, raw, _ = _create(tmp_path, capsys)
    signature = archive.read_bytes(), archive.stat().st_ino
    summarize = owner._summarize
    offline = changed == "original_appeared"
    if offline:
        literal.unlink()
    instructions = {"source_changed_during_continuation" if offline else "project_file_open_conflict"}

    def replace_after_proving(*args, **kwargs):
        current = summarize(*args, **kwargs)
        if offline:
            literal.write_bytes(raw + b"4,99\n")
        else:
            replacement = archive.with_name("Competing exact bytes.sciplot")
            replacement.write_bytes(signature[0])
            replacement.replace(archive)
        return current

    monkeypatch.setattr(owner, "_summarize", replace_after_proving)
    with pytest.raises(EngineError) as failure:
        owner.project_file_continuation_evidence(archive, literal, None if offline else sha256(raw).hexdigest(),
                                                 max_manifest_bytes=1 << 20, offline=offline)
    assert failure.value.reason_code in instructions
    assert archive.read_bytes() == signature[0]
    assert (archive.stat().st_ino == signature[1]) is offline


@pytest.mark.comprehensive
def test_restart_witness_can_resume_moved_offline_figure_but_not_a_competing_copy(tmp_path, capsys, monkeypatch):
    from sciplot_core.task_saved_work import continue_saved_work, find_saved_work

    archive, original, raw, (created, _) = _create(tmp_path, capsys)
    # The previous target no longer exists; its completed creation receipt remains.
    roots = [tmp_path]
    found = find_saved_work(original, search_roots=roots)
    assert found["query_source_identity"] == {"state": "observed", "raw_file_sha256": sha256(raw).hexdigest(),
                                             "receipt_tree_sha256": found["source_sha256"]}
    assert found["source_sha256"] != sha256(raw).hexdigest()
    assert found["tasks"] and any(item["state"] == "historical_task" for item in found["matches"])
    assert found["selection_targets"] == [str(archive)] and not found["selection_required"]
    [match] = [item for item in found["matches"] if item["kind"] == "project_file"]
    [figure] = match["figures"]
    [witness] = figure["saved_witnesses"]
    assert witness["original"]["sha256"] == sha256(raw).hexdigest()
    assert found["matches"][0]["figures"][0]["source_matches"][0]["digest_domain"] == "archived_original_file_bytes"
    original.unlink()
    signature = archive.read_bytes(), archive.stat().st_ino
    plain_continue = continue_saved_work(original, search_roots=roots)
    assert plain_continue["status"] == "current"
    continued = continue_saved_work(saved_witness=witness, search_roots=roots)
    assert continued["status"] == "current" and continued["query_source_identity"]["state"] == "offline"
    assert continued["current"]["revision_token"] == created["revision_token"]
    assert continued["current"]["edit_targets"]
    from sciplot_core import task_saved_work_portable_continuation as continuation

    def unexpected_read(_):
        pytest.fail("An unauthenticated witness cannot observe source bytes.")

    forged = witness | {"revision_token": witness["revision_token"] | {"presentation_hash": "0" * 64}}
    with monkeypatch.context() as no_read:
        no_read.setattr(continuation, "observe_search_source", unexpected_read)
        assert continue_saved_work(saved_witness=forged, search_roots=roots)["reason_code"] == "saved_witness_not_current"
        unrelated = witness | {"original": witness["original"] | {"recorded_source": str(tmp_path / "unrelated.csv")}}
        assert continue_saved_work(saved_witness=unrelated, search_roots=roots)["reason_code"] == "saved_witness_not_current"
        outside = witness | {"original": witness["original"] | {"recorded_source": str(tmp_path.parent / "other-scope.csv")}}
        assert continue_saved_work(saved_witness=outside, search_roots=roots)["reason_code"] == "saved_witness_source_scope_required"
    clone = archive.with_name("Competitor.sciplot")
    clone.write_bytes(signature[0])
    assert continue_saved_work(saved_witness=witness, search_roots=roots)["status"] == "needs_selection"
    assert continue_saved_work(original, search_roots=roots)["status"] == "needs_selection"
    clone.unlink()
    original.write_bytes(raw + b"4,123\n")
    assert continue_saved_work(saved_witness=witness, search_roots=roots)["reason_code"] == "saved_witness_source_changed"
    assert (archive.read_bytes(), archive.stat().st_ino) == signature
