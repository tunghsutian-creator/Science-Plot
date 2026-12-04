"""Exact ordinary XY shared-axis labels through the existing native owner."""
import csv
import json
from pathlib import Path

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.source_inspection.semantic_evidence import inspect_semantic_tables


def _original(path, count, *, gap_row=None, spacer=False, alternative=None):
    labels = ["E4", *(f"C{i:02d}" for i in range(1, count))]
    values = [[20 + 10 * i, *(round(19.41 + (i - 2) * .51 + j * .23, 4) for j in range(count))]
              for i in range(6)]
    if gap_row is not None:
        values[gap_row][-1] = None
    if alternative == "interior text":
        values[2][-1] = "Calibration"
    if alternative == "empty response":
        for row in values:
            row[-1] = None
    if alternative == "second x":
        # Two distinct literal measured Xs and a usable single response, no
        # artificial text or unsupported unit to explain a refusal.
        rows = [["Temperature", "Temperature", "Crystallinity"], ["C", "C", "%"],
                *[[row[0], row[0] + 10, row[1]] for row in values]]
    else:
        units = ["C", *["%"] * count]
        if alternative == "unit conflict":
            units[-1] = "MPa"
        stripe = ["Run", *labels]
        if alternative == "repeated note":
            stripe = ["Calibration", *["Standards"] * count]
        rows = [["Temperature", *[f"Crystallinity {label}" for label in labels]], units, stripe, *values]
        if spacer or alternative == "nonempty spacer":
            for row in rows:
                row.insert(2, None)
            if alternative == "nonempty spacer":
                rows[4][2] = "uncorrelated private note"
    if path.suffix == ".xlsx":
        from openpyxl import Workbook

        book = Workbook()
        sheet = book.active
        sheet.title = "Measured"
        for row in rows:
            sheet.append(row)
        unrelated = book.create_sheet("Reference")
        for row in (["Time", "Temperature"], ["s", "C"], [0, 7], [1, 9]):
            unrelated.append(row)
        book.save(path)
        book.close()
    else:
        with path.open("w", newline="") as target:
            csv.writer(target).writerows(rows)
    return labels, values


@pytest.mark.comprehensive
@pytest.mark.parametrize("extension,count,gap_row,spacer", [
    ("csv", 2, 2, False), ("xlsx", 8, None, False), ("csv", 2, 0, True), ("xlsx", 2, 0, False),
])
def test_shared_response_intake_one_offline_archive_and_exact_selected_rows(tmp_path, capfd, extension, count, gap_row, spacer):
    from sciplot_core.cli import main

    def run(*args, expected=0):
        status = main([*map(str, args), "--json"])
        captured = capfd.readouterr()
        assert status == expected, captured.out + captured.err
        return json.loads(captured.out)

    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    raw = tmp_path / f"instrument.{extension}"
    labels, values = _original(raw, count, gap_row=gap_row, spacer=spacer)
    expected_responses = [index + int(spacer and index >= 2) for index in range(1, count + 1)]
    original_sha = file_sha256(raw)
    path = tmp_path / "current.sciplot"
    intent = {"rule_id": "ordinary_xy", "x": {"quantity": "temperature", "unit": "°C"},
              "y": {"quantity": "crystallinity", "unit": "%"}}
    if extension == "xlsx":
        intent["selection"] = {"worksheets": [{"source_id": "source:0", "sheet": "Measured"}]}
    group, request, approval = (tmp_path / name for name in ("intake", "request.json", "approve.json"))
    request.write_text(json.dumps({"version": 1, "title": "Measured source review",
        "archive_review": {"project_file": str(path), "pages": [{"id": "main", "name": "Main", "rows": 1,
            "columns": 1, "width_mm": 240, "height_mm": 115, "panels": [{"item_id": "curve", "row": 0, "column": 0}]}]},
        "items": [{"id": "curve", "label": "Measured", "request": {
            "version": 1, "action": "create", "sources": [str(raw)], "intent": intent}}]}))
    preview = run("task", "group", "start", "--request", request, "--group-dir", group)
    assert preview["status"] == "needs_review" and not path.exists()
    [held] = preview["items"]
    assert "task_dir" not in held
    observed = held["evidence"]["selected_physical_curves"]
    assert [item["sample"] for item in observed] == labels
    assert all(item["source_sha256"] == original_sha and item["x"]["column_index"] == 0
               and item["x"]["source_unit"] == "C" and item["x"]["finite_observation_count"] == 6
               and item["table_selection"]["data_start_row"] == 3 for item in observed)
    assert [item["y"]["column_index"] for item in observed] == expected_responses
    assert [item["y"]["finite_observation_count"] for item in observed] == [6]*(count - 1) + [5 if gap_row is not None else 6]
    inspected = run("task", "group", "inspect", group)
    assert inspected["review_id"] == preview["review_id"] and file_sha256(raw) == original_sha
    assert inspected["items"] == preview["items"]
    approval.write_text(json.dumps({"review_id": preview["review_id"], "action": "approve"}))
    saved = run("task", "group", "resume", group, "--review", approval)
    [created] = saved["result"]["figures"]
    project_id = saved["result"]["project_id"]
    assert saved["status"] == "complete" and file_sha256(raw) == original_sha
    with project_file_figure(path, created["plot_id"], logical=True) as (_, _, envelope):
        document = envelope["document"] if "document" in envelope else envelope
        science = document["scientific"]
        assert len(science["data_sources"]) == 1
        assert {mapping["sample"] for mapping in science["mappings"].values()} == set(labels)
        assert "Run" not in {mapping["sample"] for mapping in science["mappings"].values()}
    frozen = file_sha256(path)
    raw.unlink()
    replay = run("task", "group", "resume", group, "--review", approval)
    assert replay["result"] == saved["result"] and file_sha256(path) == frozen
    moved = path.rename(tmp_path / "moved.sciplot")
    token = tmp_path / "expected.json"
    token.write_text(json.dumps(created["revision_token"]))
    export = run("plot", "export", moved, "--direct", "--plot-id", created["plot_id"], "--project-id",
                 project_id, "--revision", created["revision"], "--revision-token", token,
                 "--source-data", "--output-dir", tmp_path / "only selected")
    files = {record["format"]: Path(record["path"]) for record in export["exports"]}
    with open(files["source_data"], newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 12 * count
    assert {r["pdf_sha256"] for r in rows} == {file_sha256(files["pdf"])}
    assert {r["source_sha256"] for r in rows} == {original_sha}
    assert {r["sheet"] for r in rows} == {"Measured" if extension == "xlsx" else ""}
    assert {r["column_0"] for r in rows if r["quantity"] == "x"} == {"0"}
    assert {int(r["column_0"]) for r in rows if r["quantity"] == "y"} == set(expected_responses)
    assert {r["sample"] for r in rows} == set(labels)
    for row in rows:
        index, column = int(row["row_0"]), int(row["column_0"])
        value = values[index - 3][column]
        assert row["raw_value"] == "" if value is None else float(row["raw_value"]) == value
        assert row["raw_value"] == row["mapped_value"]
    if gap_row is not None:
        omitted = [r for r in rows if r["sample"] == labels[-1] and int(r["row_0"]) == gap_row + 3]
        assert len(omitted) == 2 and all(not r["plotted_value"] for r in omitted)
    assert file_sha256(moved) == frozen and not raw.exists()


@pytest.mark.parametrize("alternative,reason", [
    ("repeated note", None),
    ("interior text", "managed_source_nonnumeric"),
    ("unit conflict", "transform_unit_incompatible"),
    ("second x", "semantic_coordinate_mapping_required"),
    ("empty response", "semantic_shared_response_empty"),
])
def test_no_false_shared_source_or_archive(tmp_path, capfd, alternative, reason):
    from sciplot_core.cli import main

    raw = tmp_path / "instrument.csv"
    _original(raw, 2, alternative=alternative)
    if alternative in {"repeated note", "second x"}:
        evidence = inspect_semantic_tables(raw, rule_id="ordinary_xy")["candidates"][0]
        assert "shared_response_stripe" not in evidence and "sample_row" not in evidence["table_selection"]
    digest = file_sha256(raw)
    project = tmp_path / "not-authorized.sciplot"
    main(["task", "create", str(raw), "--rule", "ordinary_xy", "--x", "temperature", "--y", "crystallinity",
          "--y-unit", "%", "--project-file", str(project), "--task-dir", str(tmp_path/"task"), "--json"])
    reply = json.loads(capfd.readouterr().out)
    # Some ambiguous headers give an explicit existing current question
    # instead of a rejected block; neither condition may create a project.
    assert reply["status"] in {"blocked", "needs_input"}
    if reason is not None and reply["status"] != "needs_input":
        assert reply.get("reason_code", reply.get("blocker", {}).get("reason_code")) == reason
    assert not project.exists() and file_sha256(raw) == digest


def test_nonempty_spacer_cannot_silently_merge_original_blocks(tmp_path, capfd):
    from sciplot_core.cli import main

    raw = tmp_path / "original.csv"
    _original(raw, 2, alternative="nonempty spacer")
    original = file_sha256(raw)
    target = tmp_path / "must-not-save.sciplot"
    main(["task", "create", str(raw), "--rule", "ordinary_xy", "--x", "temperature",
          "--y", "crystallinity", "--project-file", str(target), "--task-dir", str(tmp_path/"task"), "--json"])
    reply = json.loads(capfd.readouterr().out)
    assert reply["status"] in {"failed", "blocked"}
    assert reply.get("reason_code", reply.get("blocker", {}).get("reason_code")) == "semantic_shared_axis_spacer_not_empty"
    assert file_sha256(raw) == original and not target.exists()
