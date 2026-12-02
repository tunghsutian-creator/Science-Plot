"""Explicit scientific review and recoverable two-figure flexural archive creation."""

from contextlib import closing
import json

import pytest
from openpyxl import Workbook, load_workbook

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle import project_file_managed_group
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed
from sciplot_core.task_contract import TaskControlError, validate_task_request
from sciplot_core.task_control import resume_task, start_task

_IDS = ("flexural_stress_vs_strain", "flexural_strength_by_sample")


def _study(path, *, missing=False):
    path.mkdir()
    for i in range(2):
        book = Workbook()
        curve = book.active
        curve.title = "Representative_Curve"
        for row in (["Strain", "Flexural stress"], ["%", "MPa"], ["Representative", "Representative"],
                    *[(step / 5, 2 * step + i + 1 if step else 0) for step in range(12)]):
            curve.append(row)
        if missing and not i:
            curve.cell(8, 2).value = None
            curve.cell(11, 1).value = curve.cell(10, 1).value
        specimens = book.create_sheet("All_Specimens")
        for j, row in enumerate([["Filename", "Yield strength (MPa)", "Flexural strength (MPa)"],
                                 ["part1", 1.1, 11 + i], ["part2", 2, 20 + i], ["part3", 6.2, 62 + i]]):
            specimens.append(row[:2] if missing and not i and j == 2 else row)
        meta = book.create_sheet("DataStudio_Metadata")
        meta.append(["label", f"Foam {i + 1}"])
        ignored = book.create_sheet("Private")
        ignored.sheet_state = "hidden"
        ignored.append(["Do not attribute this", -8037])
        book.save(path / f"Foam {i + 1}.xlsx")
    return path


def _mutate_latest_workbook(root):
    target = sorted(root.glob("*.xlsx"))[-1]
    before = file_sha256(target)
    book = load_workbook(target)
    strength = book["All_Specimens"].cell(2, 3)
    strength.value += 100.0
    book.save(target)
    book.close()
    assert file_sha256(target) != before


def _request(source, target):
    return {"version": 1, "action": "create", "source": str(source),
            "rule_id": "flexural_curve", "project_file": str(target)}


@pytest.mark.comprehensive
def test_reviewed_flexural_creation_saves_one_atomic_group_and_recovers_without_workbooks(tmp_path, monkeypatch, capsys):
    source = _study(tmp_path / "originals", missing=True)
    archive, task = tmp_path / "reviewed.sciplot", tmp_path / "checkpoint"

    def cli(*args, status=0):
        code = main([*map(str, args), "--json"])
        captured = capsys.readouterr()
        assert code == status, captured.out + captured.err
        return json.loads(captured.out)

    with pytest.raises(TaskControlError, match="new .sciplot path only"):
        validate_task_request({**_request(source, archive), "template": "curve"})
    review = cli("task", "create", source, "--rule", "flexural_curve", "--project-file", archive,
                 "--task-dir", task, "--full")
    question = review["question"]
    assert review["status"] == "needs_input" and question["field"] == "flexural_source_review"
    assert not archive.exists() and not list(tmp_path.rglob("*.vsz"))
    assert review["next_step"]["response_template"] == {"confirm_plan": True, "expected_question_id": question["question_id"]}
    first, second = question["evidence"]["workbooks"]
    assert first["representative"]["role"] == "supplied_representative"
    assert first["representative"]["omitted_rows"] == [7]
    assert first["specimens"]["omitted_rows"] == [2]
    assert first["specimens"]["valid_n"] == 2 and second["specimens"]["valid_n"] == 3
    assert first["specimens"]["strength"]["column_index"] == 2
    assert first["sha256"] == file_sha256(source / "Foam 1.xlsx")
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps(review["next_step"]["response_template"]))
    publish = project_file_managed_group.create_project_file
    landed = []

    def lost(path, store, *, expected_generation):
        receipt = publish(path, store, expected_generation=expected_generation)
        landed.append(receipt)
        raise ProjectFileSaveUnconfirmed(receipt)

    with monkeypatch.context() as failure:
        failure.setattr(project_file_managed_group, "create_project_file", lost)
        refused = cli("task", "resume", task, "--response", answer, "--full", status=1)
    assert refused["blocker"]["reason_code"] == "project_file_save_unconfirmed"
    assert len(landed) == 1 and file_sha256(archive) == landed[0].sha256
    for path in source.glob("*.xlsx"):
        path.unlink()
    def no_reparse(*_args, **_kwargs):
        pytest.fail("recover the saved group, not the original data")

    with monkeypatch.context() as observe:
        observe.setattr("sciplot_core.semantic_sources.curated_mechanical_workbooks.read_curated_mechanical_workbooks",
                        no_reparse)
        saved = cli("task", "resume", task, "--retry", "--full")
    result = saved["result"]
    assert result["status"] == "already_saved" and result["generation"] == landed[0].generation
    assert saved["status"] == "complete" and not saved["ready_to_use"]
    assert tuple(item["figure_id"] for item in result["figures"]) == _IDS
    assert not result["export_performed"] and file_sha256(archive) == landed[0].sha256
    with closing(PlotService()) as service:
        current = [service.open(archive, figure["plot_id"]) for figure in result["figures"]]
    assert [row["scientific_hash"] for row in current] == [row["scientific_hash"] for row in result["figures"]]


def test_flexural_review_rejects_wrong_question_cancel_and_corrupted_source(tmp_path, monkeypatch):
    source = _study(tmp_path / "originals")
    def run(when):
        archive = tmp_path / f"{when}.sciplot"
        task = tmp_path / when
        reviewed = start_task(_request(source, archive), task_dir=task)
        question = reviewed["question"]
        response = {"confirm_plan": True, "expected_question_id": question["question_id"]}
        if when == "cancel":
            with pytest.raises(TaskControlError, match="current flexural workbook") as wrong:
                resume_task(task, {**response, "expected_question_id": "c" * 64})
            assert wrong.value.reason_code == "stale_task_question"
            result = resume_task(task, {**response, "confirm_plan": False})
            assert result["status"] == "cancelled"
        elif when == "after-review":
            _mutate_latest_workbook(source)
            result = resume_task(task, response)
            assert result["blocker"]["reason_code"] == "source_changed"
        else:
            bound, actual = [], project_file_managed_group.bind_managed_member

            def after_bind(*args, **kwargs):
                item = actual(*args, **kwargs)
                bound.append(item[0]["scientific_hash"])
                if len(bound) == 2:
                    _mutate_latest_workbook(source)
                return item

            with monkeypatch.context() as change:
                change.setattr(project_file_managed_group, "bind_managed_member", after_bind)
                result = resume_task(task, response)
            assert len(bound) == 2
            assert result["status"] == "blocked" and result["blocker"]["reason_code"] == "source_changed"
        assert not archive.exists() and not list(tmp_path.glob(".sciplot-save-*"))

    for phase in ("cancel", "after-review", "mid-apply"):
        run(phase)
