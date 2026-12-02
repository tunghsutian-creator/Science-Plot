"""A literal sample subset selects physical observations, not display aliases."""

import json

import pytest

from sciplot_core.categorical_disclosure import categorical_replicate_evidence
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_tree import source_tree_sha256
from sciplot_core.plot_engine.categorical_replicates import resolve_replicates
from sciplot_core.studio_render.categorical_bound_series import read_bound_replicates
from test_task_ordinary_categorical_native import _cli


def _source(root, omitted="Omit, ,not an observed value"):
    path = root / "repeats.csv"
    path.write_text(
        "Sample,Condition,Strength (MPa),Ignore\n"
        "0,Wet,1.0000000000000002,Private\n"
        "00,Dry,0,Private\n"
        f"{omitted},Private\n"
        "0,Dry,4,Private\n"
        "00,Wet,7,Private\n"
        "0,Wet,,Private\n"
        "0,Dry,8,Private\n"
        "00,Wet,8,Private\n"
        "00,Dry,0.5,Private\n"
        "0,Wet,1.0000000000000004,Private\n",
        encoding="utf-8",
    )
    binding = {"source_sha256": file_sha256(path), "mode": "mean_sample_sd_n",
               "sample_column": 0, "condition_column": 1, "value_columns": [{"column_index": 2}],
               "include_categories": ["00", "0"], "category_order": ["00", "0"], "condition_order": ["Wet", "Dry"],
               "category_aliases": {"00": "Reference"},
               "table_selection": {"sheet": None, "header_rows": [0], "data_start_row": 1, "data_end_row": 11}}
    return path, binding


@pytest.mark.focused
def test_one_index_projects_selected_group_values_disclosure_and_raw_cells(tmp_path):
    path, binding = _source(tmp_path)
    prepared = read_bound_replicates(path, binding, missing_values="exclude")
    _, series, info = prepared
    rows = info["replicate_group_rows"]
    assert list(rows) == [("00", "Wet"), ("00", "Dry"), ("0", "Wet"), ("0", "Dry")]
    assert [item.y_values for item in series] == [(7., 8.), (0., .5), (1.0000000000000002, 1.0000000000000004), (4., 8.)]
    assert info["category_labels"] == ["Reference", "0"]
    assert rows["0", "Wet"].excluded == (6,)
    assert [row for row, _ in rows["0", "Wet"].observations] == [1, 10]

    counts = categorical_replicate_evidence(path, binding, prepared=prepared)
    wire = {"path": str(path), "source_id": "raw", "sha256": binding["source_sha256"], "table_selection": binding["table_selection"]}
    _, witness, _ = resolve_replicates(wire, {"categorical": binding, "missing_values": "exclude"}, prepared=prepared)
    assert counts["source_sha256"] == source_tree_sha256(path)
    assert witness["sha256"] == file_sha256(path)
    assert [(row["sample"], row["condition"], row["valid_n"], row["missing_cells"]) for row in counts["groups"]] == [
        ("00", "Wet", 2, []), ("00", "Dry", 2, []), ("0", "Wet", 2, [[6, 2]]), ("0", "Dry", 2, [])]
    [group] = [row for row in witness["groups"] if (row["sample"], row["condition"]) == ("0", "Wet")]
    assert [record["row_index"] for record in group["observations"]] == [1, 10]
    assert [record["value"].hex() for record in group["observations"]] == [
        float("1.0000000000000002").hex(), float("1.0000000000000004").hex()]
    assert group["excluded"] == [{"row_index": 6, "column_index": 2}]


@pytest.mark.comprehensive
def test_public_omitted_sample_does_not_block_native_but_absent_or_selected_identity_does(tmp_path):
    def create(name, omitted):
        root = tmp_path / name
        root.mkdir()
        path, binding = _source(root, omitted)
        archive = root / "plot.sciplot"
        request = root / "request.json"
        request.write_text(json.dumps({"version": 1, "action": "create", "source": str(path),
                                      "categorical": binding, "missing_values": "exclude", "project_file": str(archive)}))
        result = _cli("task", "start", "--request", request, "--task-dir", root / "task")
        assert file_sha256(path) == binding["source_sha256"]
        return archive, result

    good, result = create("excluded", "Omit, ,not an observed value")
    assert result["status"] == "complete" and good.is_file(), result
    receipt = result["result"]
    token = tmp_path / "token.json"
    token.write_text(json.dumps(receipt["revision_token"]))
    output = _cli("plot", "export", good, "--plot-id", receipt["plot_id"], "--revision", 0,
                  "--revision-token", token, "--tiff", "--output-dir", tmp_path / "native", "--direct")
    assert {item["format"] for item in output["exports"]} == {"pdf", "tiff_300"}
    import pymupdf
    from PIL import Image

    for item in output["exports"]:
        if item["format"] == "pdf":
            with pymupdf.open(item["path"]) as pdf:
                assert "Reference" in pdf[0].get_text()
                assert pdf[0].get_drawings() and not pdf[0].get_images()
        else:
            with Image.open(item["path"]) as image:
                assert image.info["dpi"] == (300, 300)
    for name, row in [("missing_sample", ",Dry,1"), ("selected_missing_condition", "00,,1")]:
        refused, result = create(name, row)
        assert result["status"] == "needs_input" and not refused.exists(), result
        assert result["question"]["reason_code"] == "incomplete_categorical_identity"


@pytest.mark.focused
def test_legacy_planner_reuses_its_admitted_rows_for_count_disclosure(tmp_path, monkeypatch):
    from sciplot_core import categorical_disclosure as disclosure_owner
    from sciplot_core.categorical_plan import build_categorical_preview

    source, binding = _source(tmp_path)
    monkeypatch.setattr(disclosure_owner, "read_bound_replicates",
                        lambda *_a, **_kw: pytest.fail("Count disclosure reread an already admitted source."))
    plan = build_categorical_preview(source, request={"categorical_binding": binding, "missing_values": "exclude"})
    groups = plan["source_options"]["replicate_summary_disclosure"]["groups"]
    assert [(g["sample"], g["condition"], g["valid_n"], g["missing_cells"]) for g in groups] == [
        ("00", "Wet", 2, []), ("00", "Dry", 2, []), ("0", "Wet", 2, [[6, 2]]), ("0", "Dry", 2, [])]
