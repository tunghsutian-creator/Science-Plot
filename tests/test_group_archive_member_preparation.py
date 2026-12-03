"""Native prep uses the existing recipes and no per-item archive writer."""

from copy import deepcopy
from pathlib import Path

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_tree import source_tree_sha256
from sciplot_core.task_archive_member import prepare_group_item
from sciplot_core.task_contract import validate_task_request
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_semantic_creation import normalize_sources
from test_reviewed_paper_intake_native import guide_items, measured_fixture


@pytest.mark.parametrize("samples", (2, 8))
def test_six_original_families_prepare_exact_selected_science_without_child_writes(tmp_path, samples):
    measured = measured_fixture(tmp_path, samples)
    target = tmp_path / "not yet saved.sciplot"
    ready = {}
    original_versions = {p: file_sha256(p) for p in measured["originals"]}
    for item in guide_items(measured, {"project_file": str(target)}):
        identifier, request = item["id"], deepcopy(item["request"])
        select_stack = identifier == "spectrum"
        if identifier in {"balance", "spectrum"}:
            request.pop("choose_columns", None)
        request = validate_task_request(request)
        if select_stack:
            request["choose_columns"] = True
        child = tmp_path / identifier
        state = {"request": request, "task_dir": str(child), "status": "running", "phase": "planning"}
        if "sources" in request:
            state["source_hashes"] = normalize_sources(request)
        else:
            source = Path(request["source"])
            state.update(source_hashes={str(source): file_sha256(source)}, source_sha256=source_tree_sha256(source))
        result = prepare_group_item(state)
        if result["status"] == "needs_input":
            q = result["question"]
            response = {"confirm_plan": True, "expected_question_id": q["question_id"], "choices": {}}
            if identifier == "balance":
                assert q["field"] == "exact_coordinate_columns"
                assert q["plan"]["decisions"][0]["options"] == ["column:1", "column:2"]
                response["choices"] = {"y_column": "column:1"}
                with pytest.raises(TaskControlError) as stale:
                    prepare_group_item(state, {**response, "expected_question_id": "0" * 64})
                assert stale.value.reason_code == "stale_task_question"
            elif identifier == "spectrum":
                assert q["field"] == "stacked_ftir_blocks"
                blocks = q["plan"]["decisions"][0]["options"]
                with pytest.raises(TaskControlError) as unsupported:
                    prepare_group_item(state, {**response, "choices": {"blocks": [blocks[0], blocks[0]]}})
                assert unsupported.value.reason_code == "invalid_task_response"
                response["choices"] = {"blocks": [blocks[0], blocks[-1]]}
            else:
                assert identifier == "modulus"
                assert q["evidence"]["kind"] == "sciplot_dma_archive_source_review"
            result = prepare_group_item(state, response)
        assert result["status"] == "ready"
        assert not target.exists() and not child.exists()
        ready[identifier] = result
    recipes = {value["evidence"]["rule_id"] for value in ready.values()}
    assert recipes == {"ordinary_xy", "dsc_curve", "ftir_spectrum", "dma_temperature_sweep",
                       "categorical_replicates", "bound_heatmap"}
    selected = ready["spectrum"]["evidence"]["source_review"]["selected"]
    assert len(selected) == 2
    assert len(ready["spectrum"]["request"]["data_binding"]["slots"]) == 2
    selected_balance = ready["balance"]["request"]["data_binding"]["transforms"][0]
    assert selected_balance["kind"] == "select"
    assert selected_balance["parameters"]["columns"] == ["column:0", "column:1"]
    s, = ready["strength"]["evidence"]["sources"]
    h, = ready["field"]["evidence"]["sources"]
    assert (s["path"], s["sha256"]) == (h["path"], h["sha256"])
    assert s["table_selection"]["sheet"] != h["table_selection"]["sheet"]
    assert {p: file_sha256(p) for p in original_versions} == original_versions
