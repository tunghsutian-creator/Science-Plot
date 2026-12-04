"""Final task delivery reuses the sealed native-snapshot owner without recreating science."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from sciplot_core.task_control import start_task, resume_task, inspect_task
from sciplot_core import task_semantic_creation as semantic, task_semantic_delivery as delivery
from sciplot_core.task_storage import load_task, save_task, task_summary


def _timed_semantic_backend(tmp_path, monkeypatch, *, decisions, fail_delivery=False, current_id="plot:timed"):
    """Account for known owner work without native runtime or wall-clock sleeps."""
    from sciplot_core import task_timing
    from sciplot_core import task_semantic_plan
    from sciplot_core.project_lifecycle import managed_application
    from sciplot_core.plot_protocol import socket_client
    from sciplot_core.task_semantic_owner import create_managed

    now, calls = [0.0], {"create": 0, "delivery": 0, "describe": 0}
    owner_calls = []
    monkeypatch.setattr(task_timing, "perf_counter", lambda: now[0])
    def work(seconds):
        now[0] += seconds
    def plan(paths, intent):
        work(2)
        return {"resolution_version": 1, "intent": intent, "sources": [], "decisions": decisions}
    def select(plan, intent, choices):
        # This timing control mocks scientific preparation and compilation;
        # its empty source stand-in must not enter the real choice resolver.
        assert plan["resolution_version"] == 1 and plan["intent"] == intent
        return {**plan, "decisions": [], "resolved_choices": dict(choices)}
    def build(state):
        work(3)
        return {"idempotency_key": "timed-attempt", "out": str(tmp_path / ".sciplot" / "artifacts")}
    identity = {"revision": 0, "scientific_hash": "science", "presentation_hash": "presentation"}
    def create(wire):
        calls["create"] += 1
        work(5)
        return {"status": "complete", "ready_to_use": True, "plot": str(tmp_path / "managed"),
                "plot_id": "plot:timed", "exports": [{"path": "/sealed/figure.pdf"}], **identity}
    def package(wire):
        calls["delivery"] += 1
        work(7)
        if fail_delivery and calls["delivery"] == 1:
            return {"status": "partial", "ready_to_use": False,
                    "next_step": {"action": "retry_same_request"}}
        return {"status": "complete", "ready_to_use": True,
                "delivery": {"index": "/delivery/index.json"}}
    def describe(plot, *, description):
        assert plot == tmp_path / "managed" and description == {"scope": "summary"}
        calls["describe"] += 1
        work(11)
        return {"status": "current", "pending": None, "plot_id": current_id, **identity,
                "export_current": {"current": True, "byte_inventory_verified": True}}
    monkeypatch.setattr(semantic, "prepare_plan", plan)
    monkeypatch.setattr(task_semantic_plan, "selected_table_plan", select)
    monkeypatch.setattr(semantic, "build_managed_request", build)
    monkeypatch.setattr(semantic, "execute_managed", lambda _state, wire: create_managed(wire))
    monkeypatch.setattr(delivery, "delivery_current", lambda state: True)
    monkeypatch.setattr(delivery, "handoff_paths", lambda state: {"images": ["/delivery/figure.tiff"]})

    def no_nested_transport(*_args, **_kwargs):
        pytest.fail("Task operations belong to the already-local application, not a nested transport.")

    def new_owner():
        methods = []
        owner_calls.append(methods)

        def invoke(operation, *args, **kwargs):
            assert "closed" not in methods
            methods.append(operation.__name__)
            return operation(*args, **kwargs)

        return SimpleNamespace(
            create=lambda wire: invoke(create, wire),
            deliver=lambda wire: invoke(package, wire),
            describe=lambda plot, **options: invoke(describe, plot, **options),
            close=lambda: methods.append("closed"),
        )

    monkeypatch.setattr(managed_application, "managed_task_application", new_owner)
    monkeypatch.setattr(socket_client, "call", no_nested_transport)
    source = tmp_path / "original.csv"
    source.write_text("Time,Mass\ns,%\n0,100\n1,99\n")
    request = {"version": 1, "action": "create", "sources": [str(source)],
               "intent": {"x": {"quantity": "time"}, "y": {"quantity": "mass"}}}
    return request, work, calls, owner_calls


def _assert_timing_receipt(task, result, *, calls, total, last):
    saved = load_task(task)
    assert result["local_timing"] == saved["local_timing"]
    assert result["updated_at"] == saved["updated_at"]
    timing = result["local_timing"]
    assert timing["calls"] == calls
    assert timing["total_seconds"] == total
    assert timing["last_call_seconds"] == last
    assert sum(timing["last_call_phases_seconds"].values()) == last
    assert timing["external_model_seconds"] is None
    assert result["external_model_tokens"] is None


@pytest.mark.parametrize("needs_choice", [False, True], ids=["explicit-create", "question-resume"])
def test_semantic_call_timing_matches_saved_receipt_after_current_evidence(tmp_path, monkeypatch, needs_choice):
    decisions = [{"field": "time_boundary", "options": ["preserve_endpoint", "next_sample"]}] if needs_choice else []
    request, work, calls, owner_calls = _timed_semantic_backend(tmp_path, monkeypatch, decisions=decisions)
    task = tmp_path / "task"
    result = start_task(request, task_dir=task)
    if needs_choice:
        assert result["status"] == "needs_input"
        _assert_timing_receipt(task, result, calls=1, total=2, last=2)
        work(1000)  # Time between calls belongs to the user, not local execution.
        result = resume_task(task, {"expected_question_id": result["question"]["question_id"],
                                   "confirm_plan": True, "choices": {"time_boundary": "next_sample"}})
    assert result["status"] == "complete" and result["ready_to_use"] is True
    assert result["next_step"]["images"] == ["/delivery/figure.tiff"]
    _assert_timing_receipt(task, result, calls=2 if needs_choice else 1, total=28, last=26 if needs_choice else 28)
    assert result["local_timing"]["last_call_phases_seconds"]["checking_current_project"] == 11
    assert calls == {"create": 1, "delivery": 1, "describe": 1}
    assert owner_calls == [["create", "package", "describe", "closed"]]


@pytest.mark.parametrize("replacement", ["plot:replaced", None])
def test_legacy_delivery_does_not_certify_another_plot_with_identical_content(tmp_path, monkeypatch, replacement):
    request, _, calls, _ = _timed_semantic_backend(tmp_path, monkeypatch, decisions=[], current_id=replacement)
    task = tmp_path / "task"
    result = start_task(request, task_dir=task)
    assert load_task(task)["result"]["plot_id"] == "plot:timed"
    assert calls == {"create": 1, "delivery": 1, "describe": 1}
    assert result["native_delivery_current"] is True
    assert result["ready_to_use"] is False
    assert result["next_step"]["action"] == "resolve_current_evidence"


def test_semantic_delivery_retry_timing_excludes_wait_and_inspect_is_read_only(tmp_path, monkeypatch):
    request, work, calls, owner_calls = _timed_semantic_backend(tmp_path, monkeypatch, decisions=[], fail_delivery=True)
    task = tmp_path / "task"
    failed = start_task(request, task_dir=task)
    assert failed["status"] == "blocked" and failed["phase"] == "delivering"
    _assert_timing_receipt(task, failed, calls=1, total=17, last=17)
    work(1000)
    done = resume_task(task, {"retry": True})
    assert done["status"] == "complete" and done["ready_to_use"] is True
    _assert_timing_receipt(task, done, calls=2, total=35, last=18)
    assert calls == {"create": 1, "delivery": 2, "describe": 1}
    before = (task / "task.json").read_bytes()
    work(1000)
    inspected = inspect_task(task)
    assert inspected["local_timing"] == done["local_timing"]
    assert (task / "task.json").read_bytes() == before
    # A completed idempotent replay queries current evidence without executing
    # another attempt or changing the historical active-attempt receipt.
    replay = resume_task(task, {"retry": True})
    assert replay["ready_to_use"] is True and replay["local_timing"] == done["local_timing"]
    assert (task / "task.json").read_bytes() == before
    assert calls == {"create": 1, "delivery": 2, "describe": 3}
    assert owner_calls == [
        ["create", "package", "closed"],
        ["package", "describe", "closed"],
        ["describe", "closed"],
        ["describe", "closed"],
    ]

    # A sealed receipt with a JSON boolean cannot certify integer revision zero.
    malformed = load_task(task)
    assert type(malformed["result"]["revision"]) is int and malformed["result"]["revision"] == 0
    malformed["result"]["revision"] = False
    save_task(task, malformed)
    before = (task / "task.json").read_bytes()
    inspected = inspect_task(task)
    assert inspected["ready_to_use"] is False
    assert inspected["next_step"]["action"] == "resolve_current_evidence"
    assert (task / "task.json").read_bytes() == before
    assert calls == {"create": 1, "delivery": 2, "describe": 4}


def test_delivery_failure_resumes_same_frozen_request_without_create_or_retransform(tmp_path, monkeypatch):
    source = tmp_path / "original.csv"
    source.write_text("Time,Mass\ns,%\n0,100\n1,99\n")
    request = {"version": 1, "action": "create", "sources": [str(source)],
               "intent": {"x": {"quantity": "time"}, "y": {"quantity": "mass"}}}
    creates, packages = [], []
    monkeypatch.setattr(semantic, "prepare_plan", lambda paths, intent: {"sources": [], "decisions": []})
    monkeypatch.setattr(semantic, "build_managed_request", lambda state: {"idempotency_key": "frozen-science", "out": str(tmp_path / ".sciplot" / "artifacts")})
    monkeypatch.setattr(semantic, "current_result", lambda state: task_summary(state))
    def create(state, wire):
        creates.append(wire)
        return {"status": "complete", "ready_to_use": True, "plot": str(tmp_path / "managed"),
                "plot_id": "plot:test", "revision": 0, "exports": [{"path": "/sealed/figure.pdf"}]}
    monkeypatch.setattr(semantic, "execute_managed", create)
    def package(wire):
        packages.append(wire)
        # The actual delivery owner supplies and guards CSV/native/launchers;
        # this isolated workflow test controls only a transient publication loss.
        if len(packages) == 1:
            return {"status": "partial", "ready_to_use": False, "checkpoint": "/checkpoint",
                    "items": [{"error": {"reason_code": "interrupted_publication", "message": "saved for retry"}}],
                    "next_step": {"action": "retry_same_request", "method": "plot.deliver"}}
        return {"status": "complete", "ready_to_use": True, "delivery": {"index": "/delivery/index.json"}}
    monkeypatch.setattr(delivery, "execute_delivery", package)
    task = tmp_path / "task"
    first = start_task(request, task_dir=task)
    assert first["status"] == "blocked" and first["phase"] == "delivering"
    assert first["next_step"]["action"] == "retry_same_task"
    assert len(creates) == len(packages) == 1
    result = resume_task(task, {"retry": True})
    assert result["status"] == "complete" and len(creates) == 1 and len(packages) == 2
    assert packages[0] == packages[1] and packages[0]["mode"] == "native_snapshot"
    assert not Path(packages[0]["out"]).is_relative_to(tmp_path / ".sciplot" / "artifacts")


def test_final_delivery_inventory_is_required_for_ready(tmp_path):
    from sciplot_core.plot_engine.storage import digest, write
    from sciplot_core.plot_engine.managed_delivery_continuation import delivery_inventory
    out, checkpoint = tmp_path / "delivery", tmp_path / "checkpoint"
    out.mkdir()
    checkpoint.mkdir()
    (out / "plotting.csv").write_text("x,y\n0,100\n")
    request = {"out": str(out), "idempotency_key": "frozen"}
    record = {"request": request, "status": "complete", "delivery_files": delivery_inventory(out)}
    write(checkpoint / "delivery.json", {**record, "state_sha256": digest(record)})
    state = {"delivery_request": request, "delivery_result": {"status": "complete", "ready_to_use": True, "checkpoint": str(checkpoint)}}
    assert delivery.delivery_current(state)
    (out / "plotting.csv").write_text("x,y\n0,101\n")
    assert not delivery.delivery_current(state)
