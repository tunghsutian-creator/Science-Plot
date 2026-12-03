import json
from copy import deepcopy

import pytest
from openpyxl import load_workbook

from test_workbook_correction_fixture import make_archive
from workbook_correction_fixture import write_workbook


@pytest.mark.comprehensive
def test_workbook_correction_refusal_cancel_stale_and_saved_receipt(tmp_path, capsys, monkeypatch):
    from sciplot_core.project_lifecycle import project_file_series
    from sciplot_core.project_lifecycle.errors import EngineError
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession

    archive, original, selection, ids, cli = make_archive(tmp_path, 2, capsys)
    fixed = write_workbook(tmp_path / "corrected.xlsx", 2, corrected=True)
    catalog = cli("project", "sources", archive)
    pristine = archive.read_bytes()
    request = tmp_path / "command.json"
    review_request = {"mode": "review", "shared_source": selection, "source": str(fixed),
                      "expected_project_id": catalog["project_id"], "expected_generation": catalog["generation"],
                      "idempotency_key": "Workbook correction refusal checks"}

    def correction(payload, *, code=0):
        request.write_text(json.dumps(payload))
        return cli("plot", "replace-series-source", archive, "--request", request, "--direct", code=code)

    def revised(name, sheet, address, value):
        out = tmp_path / (name + ".xlsx")
        book = load_workbook(original)
        book[sheet][address] = value
        book.save(out)
        book.close()
        return str(out)

    save = ProjectFileSession.save
    writes = []

    def counted(self, *args, **kwargs):
        writes.append(kwargs.get("expected_generation"))
        return save(self, *args, **kwargs)

    monkeypatch.setattr(ProjectFileSession, "save", counted)
    for filename, sheet, cell, value, guard in [
        ("shape", "Runs", "B8", 34, "project_file_shared_source_relayout"),
        ("units", "Runs", "B2", "MPa", "managed_source_reconfirmation_required"),
        ("gap", "DMA", "B6", 100, "project_file_shared_source_relayout"),
        ("sample", "Repeat", "A2", "different", "managed_source_reconfirmation_required"),
        ("witness", "Witness", "B1", 500, "project_file_shared_source_unchanged"),
    ]:
        failed = correction({**review_request, "source": revised(filename, sheet, cell, value)}, code=1)
        assert failed["reason_code"] == guard
        assert archive.read_bytes() == pristine and not writes

    apply_private = project_file_series.apply_private_source_patch
    seen = []

    def fail_last(owner, before, patch, **kwargs):
        seen.append(before["plot_id"])
        if len(seen) == 5:
            raise EngineError("r02_native_late_failure", "Native review failed on the last member.")
        return apply_private(owner, before, patch, **kwargs)

    with monkeypatch.context() as failure:
        failure.setattr(project_file_series, "apply_private_source_patch", fail_last)
        failed = correction(review_request, code=1)
    assert failed["reason_code"] == "r02_native_late_failure" and len(seen) == 5
    assert archive.read_bytes() == pristine and not writes

    review = correction(review_request)
    cohort = review["apply_request"]
    assert len(review["images"]) == 5 and not writes
    assert correction({**cohort, "mode": "cancel"})["status"] == "cancelled"
    assert archive.read_bytes() == pristine and not writes
    assert correction({**cohort, "mode": "lookup"})["status"] == "missing"

    review = correction(review_request)
    original_candidate = fixed.read_bytes()
    fixed.rename(fixed.with_name("moved.xlsx"))
    assert correction(review["apply_request"], code=1)["reason_code"] == "project_file_shared_source_changed"
    assert archive.read_bytes() == pristine and not writes
    fixed.write_bytes(original_candidate)

    approval = review["apply_request"]
    result = correction(approval)
    assert len(result["modified"]) == 5 and len(writes) == 1
    final = archive.read_bytes()
    known = correction({**deepcopy(approval), "mode": "lookup"})
    assert known["modified"] == result["modified"] and known["generation"] == result["generation"]
    assert final == archive.read_bytes() and len(writes) == 1

    stale = correction(review_request, code=1)
    assert stale["reason_code"] == "project_file_generation_conflict"
