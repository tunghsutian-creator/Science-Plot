"""Two distinct measured categorical workflows change only together after native review."""
import copy
import hashlib
import json

import pytest
from test_mcp_stdio import Client, _call, _parameters


@pytest.mark.comprehensive
def test_portable_mixed_categorical_cohort_is_one_replayable_commit(tmp_path, capfd, monkeypatch):
    from openpyxl import Workbook
    from sciplot_core.cli import main
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession

    def cli(*args, ok=True):
        result = main([*map(str, args), "--json"])
        body = json.loads(capfd.readouterr().out)
        assert (result == 0) == ok, json.dumps(body)
        return body

    def write(obj):
        path = tmp_path / "operation.json"
        path.write_text(json.dumps(obj))
        return path

    archive = tmp_path / "Categorical.sciplot"
    path = tmp_path / "Original workbook.xlsx"
    wb = Workbook()
    point = wb.active
    point.title = "Readings"
    bar = wb.create_sheet("Replicates")
    for sheet, count in [(point, 1), (bar, 400)]:
        sheet.append(["Sample", "Condition", "Strength (MPa)"])
        for i, category in enumerate(("P", "Q")):
            for j, cond in enumerate(("Dry", "Wet")):
                for n in range(count):
                    sheet.append([category, cond, (i + 1) * 2.5 - j + n])
    wb.save(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    saved = []
    for sheet, mode in [(point, "given_values"), (bar, "mean_sample_sd_n")]:
        dest = {"project_file": str(archive)} if not saved else {
            "append_to": str(archive), "expected_generation": saved[-1]["generation"]}
        wire = {"version": 1, "action": "create", "source": str(path), **dest,
                "categorical": {"source_sha256": sha, "mode": mode, "sample_column": 0, "condition_column": 1,
                    "value_columns": [{"column_index": 2}], "category_order": ["P", "Q"],
                    "condition_order": ["Dry", "Wet"], "table_selection": {"sheet": sheet.title,
                        "header_rows": [0], "data_start_row": 1, "data_end_row": sheet.max_row}}}
        saved.append(cli("task", "start", "--request", write(wire), "--task-dir", tmp_path / sheet.title,
                         "--full")["result"])
    from sciplot_core.plot_engine.content_store import REFERENCE_KIND
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
    with project_file_figure(archive, saved[-1]["plot_id"], logical=True) as (_, _, document):
        assert document["scientific"]["provenance"]["replicate_evidence"]["kind"] == REFERENCE_KIND
    path.unlink()
    archive = archive.rename(tmp_path / "Moved project.sciplot")
    initial = archive.read_bytes()
    def cohort(op, **kwargs):
        return cli("project", "style-cohort", archive, "--request", write(op), **kwargs)

    request = {"mode": "plan", "expected_project_id": saved[-1]["project_id"],
               "expected_generation": saved[-1]["generation"], "idempotency_key": "same paper two figures",
               "targets": [{"revision_token": row["revision_token"], "edits": [
                   {"property": "categorical.display", "target_id": "figure:main",
                    "value": {"category_aliases": {"P": alias}}}]} for row, alias in zip(
                        saved, ["Measured control", "Replicated control"], strict=True)]}
    unchanged = copy.deepcopy(request)
    for item in unchanged["targets"]:
        item["edits"][0]["value"] = {"category_aliases": {"P": "P"}}
    assert cohort(unchanged)["status"] == "no_change"
    assert archive.read_bytes() == initial
    invalid = copy.deepcopy(request)
    invalid["targets"][1]["edits"][0]["value"] = {"category_aliases": {"not-a-category": "Wrong"}}
    cohort(invalid, ok=False)
    assert archive.read_bytes() == initial
    stale = dict(request, expected_generation="0"*len(request["expected_generation"]))
    assert cohort(stale, ok=False)["reason_code"] == "project_file_generation_conflict"
    assert archive.read_bytes() == initial
    # The replicated control has separate sample colors. Its sample and
    # condition are both in the key, which cannot exceed the fixed frame.
    refused = cohort(request, ok=False)
    assert refused["reason_code"] == "figure_layout_legend_no_space"
    issue, = refused["repair"]["issues"]
    assert issue["entry_count"] == 4 and issue["required_size_mm"][0] > issue["available_size_mm"][0]
    assert archive.read_bytes() == initial
    request["targets"][1]["edits"][0]["value"] = {"category_aliases": {"P": "R ctrl"}}
    approval = cohort(request)["apply_request"]
    assert len(approval["review"]) == 2
    cohort({"mode": "cancel", "approval": approval})
    assert archive.read_bytes() == initial
    cancelled = cohort(approval, ok=False)
    assert cancelled["reason_code"] == "project_file_style_cohort_review_unavailable"
    # A fresh Official Daily process starts the approval; the CLI then inspects
    # and commits that exact retained evidence from another session.
    import anyio
    async def fresh_daily_plan():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            return await _call(client, "sciplot_project_file_style_cohort",
                               {"target": str(archive), "request": request})
    approval = anyio.run(fresh_daily_plan)["apply_request"]
    for review in approval["review"]:
        view = cohort({"mode": "preview", "approval": approval, "plot_id": review["plot_id"]})
        assert view["preview"]["sha256"] == review["after"]["png_sha256"]
        assert view["before_preview"]["sha256"] != view["preview"]["sha256"]
    assert archive.read_bytes() == initial
    saves = []
    original_save = ProjectFileSession.save
    def observe(session, **kwargs):
        saves.append(kwargs["expected_generation"])
        return original_save(session, **kwargs)
    monkeypatch.setattr(ProjectFileSession, "save", observe)
    result = cohort(approval)
    assert saves == [result["generation"]]
    updated = archive.read_bytes()
    assert updated != initial
    assert cohort({"mode": "lookup", "approval": approval})["status"] == "already_saved"
    assert cohort(approval)["status"] == "already_saved"
    assert archive.read_bytes() == updated and len(saves) == 1
    for item, seed in zip(result["targets"], saved, strict=True):
        assert item["new_revision"]["revision"] == 1
        assert item["new_revision"]["scientific_hash"] == seed["revision_token"]["scientific_hash"]
        assert cli("plot", "open", archive, "--figure", seed["plot_id"], "--direct")["revision_token"] == item["new_revision"]
