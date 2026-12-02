"""Review and save physical DMA pairs using the existing standalone owner."""

import csv
import json

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle import project_file_append
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed
from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources
from sciplot_core.project_lifecycle.project_file_summary import project_file_summary
from sciplot_core.task_contract import TaskControlError, validate_task_request
from sciplot_core.task_control import resume_task, start_task
from sciplot_core.task_storage import load_task

_RULE = "dma_temperature_sweep"


def _source(path, samples=2, size=13, *, rate=False):
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        header = []
        for i in range(samples):
            x_unit, y_unit = ("°C", "GPa") if i % 2 else ("K", "kPa")
            x = "Temperature Ramp Rate" if rate else "Temperature"
            header += [f"{x} ({x_unit})", f"DMA {i:02} Storage Modulus ({y_unit})"]
        writer.writerow(header)
        for j in range(size):
            t = (j if j < 5 else j-1) if j < size-1 else j-3
            values = []
            for i in range(samples):
                y = (0 if j == 0 else -3.611 if j == 1 else 500 / (j + 1) + i)
                values += [t if i % 2 else t+273.15,
                           None if i == 0 and j == 4 else (y*1e-6 if i % 2 else y)]
            writer.writerow(values)
    return path


def _request(path, archive):
    return {"version": 1, "action": "create", "sources": [str(path)], "project_file": str(archive),
            "intent": {"rule_id": _RULE, "x": {"quantity": "temperature"}, "y": {"quantity": "storage_modulus"}}}


def _confirm(review):
    return {"expected_question_id": review["question"]["question_id"], "confirm_plan": True}


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples,size", [(2, 13), (10, 501)])
def test_reviewed_dma_native_archive_can_recover_exact_save_without_original(tmp_path, monkeypatch, capsys, samples, size):
    original = _source(tmp_path / "DMA.csv", samples, size)
    sha = file_sha256(original)
    target, task = tmp_path / "Measured DMA.sciplot", tmp_path / "task"

    def cli(*args, code=0):
        result = main([*map(str, args), "--full", "--json"])
        captured = capsys.readouterr()
        assert result == code, captured.out + captured.err
        return json.loads(captured.out)

    review = cli("task", "create", original, "--rule", _RULE, "--project-file", target, "--task-dir", task)
    question = review["question"]
    assert review["status"] == "needs_input" and question["field"] == "semantic_plan"
    assert not target.exists() and not list(tmp_path.rglob("*.vsz"))
    assert question["evidence"]["sources"][0]["sha256"] == sha
    pairs = question["evidence"]["blocks"]
    assert len(pairs) == samples and [item["finite_pair_count"] for item in pairs] == [size-1, *([size]*(samples-1))]
    assert pairs[0]["missing_pair_count"] == 1 and pairs[0]["physical_row_count"] == size
    assert pairs[0]["data_end_row"] == size + pairs[0]["data_start_row"]
    assert [(r["coordinates"]["x"]["column_index"], r["coordinates"]["y"]["column_index"]) for r in pairs] == [
        (2*i, 2*i+1) for i in range(samples)]
    assert pairs[0]["coordinates"]["x"]["source_unit"] == "K" and pairs[0]["coordinates"]["y"]["source_unit"] == "kPa"
    assert pairs[1]["coordinates"]["y"]["source_unit"] == "GPa"
    assert pairs[0]["coordinates"]["x"]["unit"] == "°C" and pairs[1]["coordinates"]["y"]["unit"] == "MPa"
    with pytest.raises(TaskControlError, match="requires confirmation"):
        resume_task(task, {"retry": True})
    with pytest.raises(TaskControlError, match="different source-bound plan"):
        resume_task(task, {**_confirm(review), "expected_question_id": "a"*64})
    assert not target.exists()

    answer = tmp_path / "approve.json"
    answer.write_text(json.dumps(_confirm(review)))
    create = project_file_append.create_project_file
    landed = []

    def lose_ack(path, store, *, expected_generation):
        receipt = create(path, store, expected_generation=expected_generation)
        landed.append(receipt)
        raise ProjectFileSaveUnconfirmed(receipt)

    with monkeypatch.context() as fault:
        fault.setattr(project_file_append, "create_project_file", lose_ack)
        refused = cli("task", "resume", task, "--response", answer, code=1)
    assert refused["blocker"]["reason_code"] == "project_file_save_unconfirmed", refused
    assert len(landed) == 1 and file_sha256(target) == landed[0].sha256
    original.unlink()
    retried = cli("task", "resume", task, "--retry")
    assert retried["status"] == "complete" and not retried["ready_to_use"]
    receipt = retried["result"]
    assert receipt["status"] == "already_saved" and receipt["generation"] == landed[0].generation
    assert file_sha256(target) == landed[0].sha256 and not list(tmp_path.rglob("*.pdf"))
    assert project_file_summary(target, receipt["plot_id"])["revision_token"] == receipt["revision_token"]
    with pytest.raises(EngineError) as unsupported:
        project_file_append.project_file_append_xy(target, load_task(task)["managed_request"],
            expected_generation=receipt["generation"], capabilities=COMPATIBILITY_CAPABILITIES)
    assert unsupported.value.reason_code == "project_file_append_unsupported"


@pytest.mark.comprehensive
def test_dma_archive_scientific_cancellation_rate_and_changed_original_do_not_save(tmp_path):
    original = _source(tmp_path / "DMA.csv")
    multiple = _request(original, tmp_path / "New.sciplot")
    with pytest.raises(TaskControlError):
        validate_task_request({**multiple, "sources": [str(original), str(tmp_path / "another.csv")]})
    rate = _source(tmp_path / "rate.csv", rate=True)
    rate_out = tmp_path / "rate.sciplot"
    result = start_task(_request(rate, rate_out), task_dir=tmp_path / "rate task")
    assert result["status"] == "blocked" and result["blocker"]["reason_code"] == "dma_temperature_source_contract_invalid"
    assert not rate_out.exists()

    cancel_out = tmp_path / "cancel.sciplot"
    cancel_task = tmp_path / "cancelled"
    cancelling = start_task(_request(original, cancel_out), task_dir=cancel_task)
    changed_out, changed_task = tmp_path / "changed.sciplot", tmp_path / "changed"
    pending = start_task(_request(original, changed_out), task_dir=changed_task)
    original.write_text(original.read_text().replace("273.15", "273.25", 1))
    changed = resume_task(changed_task, _confirm(pending))
    assert changed["blocker"]["reason_code"] == "source_changed"
    original.unlink()
    cancelled = resume_task(cancel_task, {**_confirm(cancelling), "confirm_plan": False})
    assert cancelled["status"] == "cancelled" and resume_task(cancel_task, {"retry": True})["status"] == "cancelled"
    assert not changed_out.exists() and not cancel_out.exists() and not list(tmp_path.rglob("*.vsz"))


@pytest.mark.comprehensive
def test_dma_sealed_source_review_append_and_lookup_keep_unselected_saved_figure(tmp_path):
    original = _source(tmp_path / "DMA original.csv")
    target, task = tmp_path / "Current.sciplot", tmp_path / "task"
    first = resume_task(task, _confirm(start_task(_request(original, target), task_dir=task)))["result"]
    before = file_sha256(target)
    original.unlink()
    allowed, = inspect_project_file_sources(target, {})["sources"]
    query = {key: allowed[key] for key in ("source_id", "sha256")}
    reading = inspect_project_file_sources(target, {**query, "sheet": None, "rule_id": _RULE,
        "expected_project_id": first["project_id"], "expected_generation": first["generation"],
        "windows": [{"row_start": 0, "row_end": 6, "column_start": 0, "column_end": 4}]})
    assert reading["rule_id"] == _RULE and len(reading["blocks"]) == 2 and len(reading["windows"]) == 1
    measured = reading["blocks"][0]
    assert measured["measurement"]["missing_pair_count"] == 1
    assert [(c["index"], c["quantity"], c["unit"]) for c in measured["columns"]] == [
        (0, "temperature", "K"), (1, "storage_modulus", "kPa")]
    request = {"mode": "plan", "rule_id": _RULE, "expected_project_id": first["project_id"],
        "idempotency_key": "one-existing-measured-block", "archived_source": query,
        "blocks": [{"table_id": measured["candidate_id"], "block_id": measured["block_id"],
                    "x_column_index": 0, "y_column_index": 1}],
        "x": {"quantity": "temperature"}, "y": {"quantity": "storage_modulus"}}

    def append(change, generation=first["generation"]):
        return project_file_append.project_file_append_xy(target, change, expected_generation=generation,
                                                          capabilities=COMPATIBILITY_CAPABILITIES)
    planned = append(request)
    assert planned["status"] == "needs_review" and file_sha256(target) == before
    assert planned["blocks"][0]["finite_pair_count"] == 12 and planned["blocks"][0]["missing_pair_count"] == 1
    approved = planned["apply_request"]
    for wrong, generation in (({**approved, "approval_id": "b"*64}, first["generation"]),
                              (approved, "stale-generation"), ({**approved, "expected_project_id": "another"}, first["generation"])):
        with pytest.raises(EngineError):
            append(wrong, generation)
        assert file_sha256(target) == before
    assert append({**approved, "mode": "lookup"})["status"] == "not_found"
    assert file_sha256(target) == before
    result = append(approved)
    assert result["status"] == "saved" and result["plot_id"] != first["plot_id"]
    after = file_sha256(target)
    assert after != before
    assert append({**approved, "mode": "lookup"})["revision_token"] == result["revision_token"]
    assert file_sha256(target) == after
    assert project_file_summary(target, first["plot_id"])["revision_token"] == first["revision_token"]
    assert project_file_summary(target, result["plot_id"])["revision_token"] == result["revision_token"]

    live = _source(tmp_path / "New acquisition.csv")
    added = _request(live, target)
    added.pop("project_file")
    added.update(append_to=str(target), expected_generation=result["generation"])
    with pytest.raises(TaskControlError):
        validate_task_request(added)
    added["expected_project_id"] = first["project_id"]
    competing = start_task({**added, "expected_generation": first["generation"]}, task_dir=tmp_path / "stale task")
    refused = resume_task(tmp_path / "stale task", _confirm(competing))
    assert refused["blocker"]["reason_code"] == "project_file_generation_conflict"
    assert file_sha256(target) == after
    third = start_task(added, task_dir=tmp_path / "new acquisition")
    assert third["status"] == "needs_input" and file_sha256(target) == after
    bound = resume_task(tmp_path / "new acquisition", _confirm(third))["result"]
    assert bound["status"] == "saved" and bound["plot_id"] not in {first["plot_id"], result["plot_id"]}
    assert project_file_summary(target, first["plot_id"])["revision_token"] == first["revision_token"]
    assert project_file_summary(target, result["plot_id"])["revision_token"] == result["revision_token"]
