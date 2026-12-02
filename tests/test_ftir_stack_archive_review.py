"""Exact source review authoring for one standalone measured FTIR stack."""

import csv
import json

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle import project_file_append
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources
from sciplot_core.project_lifecycle.project_file_summary import project_file_summary
from sciplot_core.task_control import resume_task, start_task
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_storage import load_task


def _source(path, samples=2, size=31, *, mode="Transmittance", mixed=False, dense_labels=False):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([name for i in range(samples) for name in
                         ("Wavenumber", "Absorbance" if mixed and i else mode)])
        writer.writerow([unit for i in range(samples) for unit in
                         ("cm^-1", "%" if mode == "Transmittance" and not (mixed and i) else "a.u.")])
        writer.writerow([f"E{i:02}" for i in range(samples) for _ in range(2)])
        for j in range(size):
            row = []
            for i in range(samples):
                x = 400 + j*3000/(size-1) + i*.25
                y = (80 - i + (j % 13)/20 if dense_labels
                     else 62 + 2*i + 15*abs((j/size-.48)*2) - 6*((j % (7+i))/(7+i)))
                row.extend((None, None) if i == 0 and j == size//2 and not dense_labels else (x, y))
            writer.writerow(row)
    return path


def _request(source, target, *, response="transmittance", mode="stacked_offset"):
    return {"version": 1, "action": "create", "sources": [str(source)], "project_file": str(target),
            "curve_display": mode, "intent": {"rule_id": "ftir_spectrum",
            "x": {"quantity": "wavenumber", "direction": "descending"}, "y": {"quantity": response}}}


def _approve(result):
    return {"expected_question_id": result["question"]["question_id"], "confirm_plan": True}


def _cli(capsys, *args, code=0):
    status = main([*map(str, args), "--full", "--json"])
    captured = capsys.readouterr()
    assert status == code, captured.out + captured.err
    return json.loads(captured.out)


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples,size", [(2, 31), (8, 601)])
def test_exact_named_stack_review_save_and_lost_ack_offline(tmp_path, capsys, monkeypatch, samples, size):
    original = _source(tmp_path / "FTIR.csv", samples, size)
    sha = file_sha256(original)
    target, task = tmp_path / "FTIR.sciplot", tmp_path / "task"
    review = _cli(capsys, "task", "create", original, "--rule", "ftir_spectrum", "--curve-display", "stacked_offset",
                  "--project-file", target, "--task-dir", task)
    question = review["question"]
    proof = question["evidence"]
    assert review["status"] == "needs_input" and question["field"] == "semantic_plan"
    assert proof["display_stack"] == "spectral_stack_v1" and proof["sources"][0]["sha256"] == sha
    assert proof["response_mode"] == "transmittance"
    assert [row["sample"] for row in proof["selected"]] == [f"E{i:02}" for i in range(samples)]
    assert [row["point_count"] for row in proof["selected"]] == [size] * samples
    assert proof["selected"][0]["missing_row_indices"] == [3 + size//2] and proof["selected"][0]["finite_point_count"] == size - 1
    assert [(row["x_column_index"], row["y_column_index"], row["x_unit"], row["y_unit"])
            for row in proof["selected"]] == [(2*i, 2*i+1, "cm^-1", "%") for i in range(samples)]
    with pytest.raises(TaskControlError, match="requires confirmation"):
        resume_task(task, {"retry": True})
    with pytest.raises(TaskControlError, match="different source-bound plan"):
        resume_task(task, {**_approve(review), "expected_question_id": "a"*64})
    assert not target.exists() and not list(tmp_path.rglob("*.vsz"))

    answered = tmp_path / "approve.json"
    answered.write_text(json.dumps(_approve(review)))
    create = project_file_append.create_project_file
    writes = []

    def lose_ack(path, store, *, expected_generation):
        receipt = create(path, store, expected_generation=expected_generation)
        writes.append((receipt, path.stat().st_ino))
        if samples == 2:
            raise ProjectFileSaveUnconfirmed(receipt)
        return receipt

    with monkeypatch.context() as fault:
        fault.setattr(project_file_append, "create_project_file", lose_ack)
        saved = _cli(capsys, "task", "resume", task, "--response", answered, code=int(samples == 2))
    assert len(writes) == 1
    original.unlink()
    response = _cli(capsys, "task", "resume", task, "--retry")
    receipt, inode = writes[0]
    assert not response["ready_to_use"] and response["result"]["generation"] == receipt.generation
    assert file_sha256(target) == receipt.sha256 and target.stat().st_ino == inode
    if samples == 2:
        assert saved["blocker"]["reason_code"] == "project_file_save_unconfirmed"
        assert response["result"]["status"] == "already_saved"
    pinned = response["result"]
    assert project_file_summary(target, pinned["plot_id"])["revision_token"] == pinned["revision_token"]
    template = load_task(task)["managed_request"]["template_definition"]["figure_spec"]
    view, = template["views"]
    assert view["display_stack"] == "spectral_stack_v1"
    assert len(view["layers"]) == samples and all(
        [mark["type"] for mark in layer["marks"]] == ["line"] for layer in view["layers"])
    assert next(axis for axis in template["scales"] if axis["id"] == "scale:x")["direction"] == "descending"
    assert not list(tmp_path.rglob("*.pdf"))


@pytest.mark.comprehensive
def test_stack_wrong_response_source_mutation_cancel_and_occupied_destination_do_not_write(tmp_path):
    original = _source(tmp_path / "abs.csv", mode="Absorbance")
    mixed = _source(tmp_path / "mixed.csv", mixed=True)
    invalid_target = tmp_path / "wrong.sciplot"
    invalid = start_task(_request(mixed, invalid_target), task_dir=tmp_path / "mixed")
    assert invalid["status"] == "blocked" and invalid["blocker"]["reason_code"] == "ftir_stack_source_contract_invalid"
    mismatched = start_task(_request(original, invalid_target, response="transmittance"), task_dir=tmp_path / "mismatch")
    assert mismatched["blocker"]["reason_code"] == "ftir_stack_source_contract_invalid"
    paths = [tmp_path / f"{name}.sciplot" for name in ("occupied", "cancel", "changed")]
    tasks = [tmp_path / name for name in ("busy", "cancelled", "changed")]
    pending = [start_task(_request(original, out, response="absorbance"), task_dir=task)
               for task, out in zip(tasks, paths, strict=True)]
    assert pending[0]["question"]["evidence"]["response_mode"] == "absorbance"
    assert pending[0]["question"]["evidence"]["selected"][0]["y_unit"] == "a.u."
    paths[0].write_bytes(b"independent owner")
    occupied = resume_task(tasks[0], _approve(pending[0]))
    assert occupied["blocker"]["reason_code"] == "project_file_destination_exists"
    assert paths[0].read_bytes() == b"independent owner"
    original.write_text(original.read_text().replace("400.0,", "399.0,", 1))
    assert resume_task(tasks[2], _approve(pending[2]))["blocker"]["reason_code"] == "source_changed"
    original.unlink()
    assert resume_task(tasks[1], {**_approve(pending[1]), "confirm_plan": False})["status"] == "cancelled"
    assert resume_task(tasks[1], {"retry": True})["status"] == "cancelled"
    assert not invalid_target.exists() and not any(out.exists() for out in paths[1:])


@pytest.mark.comprehensive
def test_selected_sealed_stack_and_unchanged_raw_ftir_share_archive_writer(tmp_path, monkeypatch):
    original = _source(tmp_path / "FTIR.csv", 3)
    target, task = tmp_path / "Current.sciplot", tmp_path / "task"
    raw_request = _request(original, target, mode="raw_overlay")
    # Existing raw choices need finite original samples; retain a separate
    # benign source without gaps for the unchanged raw-create assertion.
    initial = start_task(_request(original, target), task_dir=task)
    first = resume_task(task, _approve(initial))["result"]
    default_task = tmp_path / "raw"
    raw_path, raw_target = _source(tmp_path / "only-two.csv", size=7, dense_labels=True), tmp_path / "Raw.sciplot"
    ordinary = start_task({**raw_request, "sources": [str(raw_path)], "project_file": str(raw_target)},
                          task_dir=default_task)
    assert ordinary["status"] == "complete"
    raw_spec = load_task(default_task)["managed_request"]["template_definition"]["figure_spec"]
    assert "display_stack" not in raw_spec["views"][0]
    witness = (file_sha256(target), target.stat().st_ino)
    original.unlink()
    (item,) = inspect_project_file_sources(target, {})["sources"]
    archived = {key: item[key] for key in ("source_id", "sha256")}
    request = {"mode": "plan", "rule_id": "ftir_spectrum", "curve_display": "stacked_offset",
               "expected_project_id": first["project_id"], "idempotency_key": "appended-spectra",
               "archived_source": archived,
               "x": {"quantity": "wavenumber", "direction": "descending"}, "y": {"quantity": "transmittance"},
               "blocks": [{"table_id": "table:0", "block_id": f"block:{i}", "x_column_index": 2*i, "y_column_index": 2*i+1}
                          for i in (2, 0)]}

    def append(payload, generation=first["generation"]):
        return project_file_append.project_file_append_xy(target, payload, expected_generation=generation,
                                                          capabilities=COMPATIBILITY_CAPABILITIES)
    planned = append(request)
    assert (file_sha256(target), target.stat().st_ino) == witness
    assert planned["status"] == "needs_review" and planned["curve_display"] == "stacked_offset"
    assert [row["sample"] for row in planned["blocks"]] == ["E00", "E02"]
    assert planned["blocks"][0]["missing_row_indices"] == [18] and planned["blocks"][0]["finite_pair_count"] == 30
    apply = planned["apply_request"]
    assert append({**apply, "mode": "lookup"})["status"] == "not_found"
    for invalid, gen in (
        ({**request, "blocks": [{**request["blocks"][0], "y_column_index": 1}, request["blocks"][1]]}, first["generation"]),
        ({**apply, "approval_id": "0"*64}, first["generation"]),
        ({**apply, "expected_project_id": "different"}, first["generation"]),
        (apply, "stale-generation"),
    ):
        with pytest.raises(EngineError):
            append(invalid, gen)
        assert (file_sha256(target), target.stat().st_ino) == witness
    real_save = ProjectFileSession.save
    saves = []

    def lose_ack(self, *, expected_generation):
        receipt = real_save(self, expected_generation=expected_generation)
        saves.append(receipt)
        raise ProjectFileSaveUnconfirmed(receipt)

    with monkeypatch.context() as fault:
        fault.setattr(ProjectFileSession, "save", lose_ack)
        with pytest.raises(EngineError) as unconfirmed:
            append(apply)
    assert unconfirmed.value.reason_code == "project_file_save_unconfirmed" and len(saves) == 1
    after = (file_sha256(target), target.stat().st_ino)
    assert after != witness and after[0] == saves[0].sha256
    result = append({**apply, "mode": "lookup"})
    assert result["status"] == "already_saved" and result["plot_id"] != first["plot_id"]
    assert result["generation"] == saves[0].generation
    assert append(apply)["revision_token"] == result["revision_token"]
    assert (file_sha256(target), target.stat().st_ino) == after
    assert project_file_summary(target, first["plot_id"])["revision_token"] == first["revision_token"]

    # Absence of a stack opt-in retains the established named raw route.
    plain = {key: val for key, val in request.items() if key != "curve_display"}
    plain["idempotency_key"] = "raw-only"
    plain["blocks"] = [request["blocks"][0]]
    raw_review = append(plain, generation=result["generation"])
    assert raw_review["status"] == "needs_review" and "curve_display" not in raw_review
    raw_receipt = append(raw_review["apply_request"], generation=result["generation"])
    assert raw_receipt["status"] == "saved" and len({first["plot_id"], result["plot_id"], raw_receipt["plot_id"]}) == 3



@pytest.mark.comprehensive
def test_explicit_original_stack_append_rechecks_archive_generation_and_keeps_siblings(tmp_path, capsys):
    original = _source(tmp_path / "first.csv")
    target, task = tmp_path / "open.sciplot", tmp_path / "create"
    first = resume_task(task, _approve(start_task(_request(original, target), task_dir=task)))["result"]
    new_source = _source(tmp_path / "abs.csv", mode="Absorbance")
    new_task = tmp_path / "append"
    review = _cli(capsys, "task", "create", new_source, "--rule", "ftir_spectrum", "--curve-display", "stacked_offset",
                  "--append-to", target, "--expected-project-id", first["project_id"], "--expected-generation", first["generation"],
                  "--task-dir", new_task, "--x", "wavenumber", "--y", "absorbance")
    assert review["question"]["evidence"]["response_mode"] == "absorbance"
    fence = (file_sha256(target), target.stat().st_ino)
    stale_request = _request(new_source, target, response="absorbance")
    stale_request.pop("project_file")
    stale_request.update(append_to=str(target), expected_project_id=first["project_id"], expected_generation="not-current")
    stale_task = tmp_path / "stale"
    stale = start_task(stale_request, task_dir=stale_task)
    refusal = resume_task(stale_task, _approve(stale))
    assert refusal["blocker"]["reason_code"] == "project_file_generation_conflict"
    assert (file_sha256(target), target.stat().st_ino) == fence
    approved = resume_task(new_task, _approve(review))["result"]
    assert approved["status"] == "saved" and approved["generation"] != first["generation"]
    original.unlink()
    new_source.unlink()
    assert project_file_summary(target, first["plot_id"])["revision_token"] == first["revision_token"]
    assert project_file_summary(target, approved["plot_id"])["revision_token"] == approved["revision_token"]
