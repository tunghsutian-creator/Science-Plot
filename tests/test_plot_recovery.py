"""Explicit recovery uses the existing journal and never invents a new edit."""

import json
from copy import deepcopy

import pytest
from test_plot_engine import FakeBackend, SimulatedCrash, request
from test_plot_typed_intent import _request
from test_plot_typed_intent_recovery import _engine

from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.storage import commit, load_head, read, transaction_path, write
from sciplot_core.plot_document import seal_document
from sciplot_core.project_lifecycle.receipts import semantic_decision_id


def _bound(document, key="edit-1", base=0):
    return {"plot_id": document["plot_id"], "idempotency_key": key, "base_revision": base}


def _legacy(tmp_path, *, plot_id="test-plot"):
    tmp_path.mkdir(exist_ok=True)
    backend = FakeBackend(tmp_path / "backend")
    document, binding = backend.initial()
    document["plot_id"] = plot_id
    root = tmp_path / "plot"
    commit(root, document, binding, "import")
    return PlotService(backend), root, backend, document


def test_lost_review_summary_returns_frozen_decision_without_native_work(tmp_path):
    service, root, backend, document = _legacy(tmp_path)
    edit = request(changes=[{"op": "set", "target": ["title:main"], "property": "title.text", "value": "x" * 4096}])
    reviewed = service.patch(root, edit)
    assert reviewed["status"] == "needs_review"
    before = deepcopy(backend.calls)
    summary = service.describe(root)
    recovery = summary["recovery"]
    assert recovery["phase"] == "needs_review" and recovery["base_revision"] == 0
    assert recovery["current_revision"] == 0 and recovery["transaction_revision"] == 1
    assert recovery["preview"] == reviewed["preview"]
    assert recovery["scientific_audit"] == reviewed["scientific_audit"]
    assert summary["next_step"] == reviewed["next_step"]
    assert reviewed["next_step"]["plot"] == str(root)
    assert len(json.dumps(recovery).encode()) < 2500
    assert all(backend.calls[name] == before[name] for name in ("preview", "apply", "export", "render"))
    resumed = service.resume(root, _bound(document))
    assert resumed["status"] == "needs_review" and backend.native_writes == 0
    complete = service.decide(root, summary["next_step"]["request"])
    assert complete["status"] == "complete" and complete["revision"] == 1
    assert service.resume(root, _bound(document))["replayed"] is True
    assert backend.native_writes == 1


def test_coincident_command_keys_leave_each_plot_with_its_own_review(tmp_path):
    first, a, native_a, doc_a = _legacy(tmp_path / "first")
    second, b, native_b, doc_b = _legacy(tmp_path / "second", plot_id="second-plot")
    edit = request(changes=[{"op": "set", "target": ["title:main"], "property": "title.text", "value": "Reviewed"}])
    review_a = first.patch(a, edit)
    review_b = second.patch(b, {**edit, "plot_id": doc_b["plot_id"]})
    decision_a, decision_b = (review["next_step"]["request"] for review in (review_a, review_b))
    saved_a, saved_b = (read(transaction_path(root, "edit-1")) for root in (a, b))
    assert saved_a["id"] == saved_b["id"]
    assert decision_a["decision_id"] != decision_b["decision_id"]

    # Earlier pending journals did not store a separate confirmation. An old
    # cached request is replaced on read, without any journal or native write.
    assert "recorded_decision_id" not in saved_a
    assert PlotService(native_a).open(a)["next_step"] == review_a["next_step"]
    assert read(transaction_path(a, "edit-1")) == saved_a
    with pytest.raises(EngineError) as unknown:
        first.decide(a, {**decision_a, "decision_id": saved_a["id"]})
    assert unknown.value.reason_code == "document_decision_conflict"

    with pytest.raises(EngineError) as mismatch:
        second.decide(b, decision_a)
    assert mismatch.value.reason_code == "document_decision_conflict"
    assert load_head(a)["document"] == doc_a and load_head(b)["document"] == doc_b
    assert native_a.native_writes == native_b.native_writes == 0

    assert first.decide(a, decision_a)["revision"] == 1
    assert first.decide(a, decision_a)["replayed"] is True
    assert load_head(b)["document"] == doc_b
    assert second.decide(b, {**decision_b, "accept": False})["status"] == "rejected"
    assert native_a.native_writes == 1 and native_b.native_writes == 0


def test_confirmation_identity_tracks_frozen_preview_bytes_not_preview_location(tmp_path):
    service, root, _backend, _document = _legacy(tmp_path)
    preview = service.patch(root, request(width="1000pt"))
    journal = read(transaction_path(root, "edit-1"))
    previous_id = semantic_decision_id(journal)
    assert previous_id == preview["decision_id"]
    rendered = journal["review"]["preview"]
    rendered["path"] = str(tmp_path / "located-elsewhere.png")
    assert semantic_decision_id(journal) == previous_id
    rendered["sha256"] = "a" * 64
    assert semantic_decision_id(journal) != previous_id


def test_review_cannot_commit_after_its_base_changes(tmp_path):
    service, root, backend, document = _legacy(tmp_path)
    preview = service.patch(root, request(width="1000pt"))
    decision = preview["next_step"]["request"]
    head = load_head(root)
    other_revision = seal_document({**document, "revision": 1})
    commit(root, other_revision, head["binding"], "another-committed-edit")
    unchanged = read(transaction_path(root, "edit-1"))
    with pytest.raises(EngineError) as stale:
        service.decide(root, decision)
    assert stale.value.reason_code == "document_revision_conflict"
    assert load_head(root)["document"] == other_revision
    assert backend.native_writes == 0 and read(transaction_path(root, "edit-1")) == unchanged


def test_completed_historical_decision_keeps_its_original_replay(tmp_path):
    service, root, backend, _document = _legacy(tmp_path)
    preview = service.patch(root, request(width="1000pt"))
    decision = preview["next_step"]["request"]
    assert service.decide(root, decision)["status"] == "complete"
    saved = transaction_path(root, "edit-1")
    journal = read(saved)
    assert journal.pop("recorded_decision_id") == decision["decision_id"]
    write(saved, journal)  # Same completed record format as previous versions.
    assert service.decide(root, {**decision, "decision_id": journal["id"]})["replayed"] is True
    assert backend.native_writes == 1


@pytest.mark.parametrize("change,code", [
    ({"idempotency_key": "unknown"}, "document_transaction_unknown"),
    ({"plot_id": "wrong-plot"}, "document_identity_conflict"),
    ({"base_revision": 1}, "document_revision_conflict"),
    ({"base_revision": True}, "plot_invalid_resume"),
    ({"changes": []}, "plot_invalid_resume"),
])
def test_resume_binding_mismatch_never_reserves_or_applies(tmp_path, change, code):
    service, root, backend, document = _legacy(tmp_path)
    assert service.patch(root, request())["status"] == "complete"
    before = {str(path): path.read_bytes() for path in root.rglob("*.json")}
    writes = backend.native_writes
    with pytest.raises(ValueError) as failed:
        service.resume(root, {**_bound(document), **change})
    assert failed.value.reason_code == code
    assert backend.native_writes == writes
    assert {str(path): path.read_bytes() for path in root.rglob("*.json")} == before


@pytest.mark.parametrize("drift", ["source", "native"])
def test_review_recovery_refuses_drift_and_summary_cannot_offer_accept(tmp_path, drift):
    service, root, backend, document = _legacy(tmp_path)
    service.patch(root, request(changes=[{"op": "set", "target": ["title:main"], "property": "title.text", "value": "Reviewed"}]))
    path = backend.raw if drift == "source" else backend.native
    path.write_bytes(path.read_bytes() + b"external drift")
    summary = service.describe(root)
    assert summary["status"] == "stale" and summary["recovery"]["continuation_blocked"]
    assert summary["recovery"]["next_step"]["action"] == "resolve_changed_inputs"
    assert "guarded_resume" not in summary["recovery"]
    assert summary.get("next_step", {}).get("action") != "plot.decide"
    with pytest.raises(EngineError) as failed:
        service.resume(root, _bound(document))
    assert failed.value.reason_code == "document_inputs_changed"
    assert load_head(root)["document"]["revision"] == 0 and backend.native_writes == 0


def test_explicit_resume_recovers_uncertain_apply_once(tmp_path):
    service, root, backend, document = _legacy(tmp_path)
    backend.crash_after_apply = True
    with pytest.raises(SimulatedCrash):
        service.patch(root, request())
    assert backend.native_writes == 1 and load_head(root)["document"]["revision"] == 0
    calls = deepcopy(backend.calls)
    summary = service.describe(root)
    assert summary["status"] == "stale" and str(backend.native) in summary["changed_inputs"]
    assert summary["recovery"]["continuation_blocked"] is True
    assert summary["recovery"]["next_step"]["action"] == "resolve_changed_inputs"
    optional = summary["recovery"]["guarded_resume"]
    assert optional["request"] == _bound(document)
    assert optional["owner_validation_required"] and optional["automatic_retry"] is False
    assert all(backend.calls[name] == calls[name] for name in ("preview", "apply", "export", "render"))
    complete = PlotService(backend).resume(root, optional["request"])
    assert complete["status"] == "complete" and complete["revision"] == 1
    assert backend.native_writes == 1
    assert complete["scientific_hash"] == document["scientific_hash"]


@pytest.mark.parametrize("drift", ["source", "native"])
def test_guarded_legacy_apply_resume_refuses_external_bytes(tmp_path, drift):
    service, root, backend, document = _legacy(tmp_path)
    backend.crash_after_apply = True
    with pytest.raises(SimulatedCrash):
        service.patch(root, request())
    path = backend.raw if drift == "source" else backend.native
    path.write_bytes(path.read_bytes() + b"external change after interrupted own apply")
    external_bytes = path.read_bytes()
    summary = service.describe(root)
    assert summary["status"] == "stale" and str(path) in summary["changed_inputs"]
    assert summary["recovery"]["continuation_blocked"] is True
    assert summary["recovery"]["next_step"]["action"] == "resolve_changed_inputs"
    optional = summary["recovery"]["guarded_resume"]
    assert optional["request"] == _bound(document) and optional["owner_validation_required"]
    result = service.resume(root, optional["request"])
    assert result["status"] == "blocked" and result.get("ready_to_use") is not True
    assert backend.native_writes == 1 and load_head(root)["document"] == document
    assert path.read_bytes() == external_bytes


def test_explicit_resume_export_pending_preserves_committed_semantic_revision(tmp_path):
    service, root, backend, source, _ = _engine(tmp_path)
    document = load_head(root)["document"]
    source_bytes = source.read_bytes()
    backend.export_ready = False
    first = service.intent(root, _request(mode="apply"))
    assert first["status"] == "blocked" and first["commit_status"] == "committed"
    assert first["revision"] == 1 and backend.native_writes == 1
    backend.export_ready = True
    completed = service.resume(root, _bound(document, "same-key"))
    assert completed["status"] == "complete" and completed["revision"] == 1
    assert backend.native_writes == 1 and source.read_bytes() == source_bytes
    assert completed["scientific_hash"] == document["scientific_hash"]


@pytest.mark.parametrize("drift", ["source", "native"])
def test_uncertain_managed_resume_keeps_original_base_guards(tmp_path, monkeypatch, drift):
    service, root, backend, source, native = _engine(tmp_path)
    document = load_head(root)["document"]
    apply = backend.apply

    def crash_after_candidate(binding, review):
        apply(binding, review)
        raise SimulatedCrash()

    monkeypatch.setattr(backend, "apply", crash_after_candidate)
    with pytest.raises(SimulatedCrash):
        service.intent(root, _request(mode="apply"))
    monkeypatch.setattr(backend, "apply", apply)
    path = source if drift == "source" else native
    path.write_bytes(path.read_bytes() + b"external drift")
    result = service.resume(root, _bound(document, "same-key"))
    assert result["status"] == "blocked" and result["error"]["reason_code"] == "document_inputs_changed"
    assert load_head(root)["document"] == document and backend.native_writes == 1


def test_resume_of_historical_key_does_not_claim_current_delivery(tmp_path):
    service, root, backend, document = _legacy(tmp_path)
    service.patch(root, request())
    assert service.patch(root, request(key="later", revision=1, width="0.8pt"))["revision"] == 2
    writes = backend.native_writes
    result = service.resume(root, _bound(document))
    assert result["historical"] and result["ready_to_use"] is False and result["exports"] == []
    assert result["revision"] == 1 and result["current_revision"] == 2
    assert backend.native_writes == writes


def test_completed_export_offers_delivery_not_an_unsupported_resume(tmp_path):
    service, root, _, _ = _legacy(tmp_path)
    completed = service.export(root)
    assert completed["status"] == "complete"
    recovery = service.describe(root)["recovery"]
    assert recovery["next_step"] == {**completed["next_step"], "plot": str(root)}
    assert "resume" not in recovery


def test_deferred_comparison_recovery_preserves_the_export_action(tmp_path):
    from sciplot_core.plot_engine.storage import active, persist
    from sciplot_core.project_lifecycle.receipts import receipt

    service, root, backend, _ = _legacy(tmp_path)
    # The accepted comparison uses this same receipt form without starting
    # publication. Record it at the journal boundary, not in a mock describe.
    assert service.patch(root, request())["revision"] == 1
    transaction = active(root)
    transaction["export_deferred"] = True
    persist(root, transaction)

    recovery = service.describe(root)["recovery"]
    assert recovery["next_step"] == receipt(root, transaction)["next_step"] == {
        "action": "plot.export", "plot": str(root)}
    assert "resume" not in recovery
    writes = backend.native_writes
    assert service.export(root)["revision"] == 1
    assert backend.native_writes == writes
