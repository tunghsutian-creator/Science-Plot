"""Presentation never mutates raw identities, condition membership, or statistics."""
from copy import deepcopy
import pytest
from sciplot_core.plot_engine.categorical_intent import categorical_change, categorical_edit_targets
from sciplot_core.project_lifecycle.errors import EngineError


def _bars():
    groups = [{"dataset_id": f"data:{i}", "condition": condition, "sample": sample, "n": 3,
               "mean": 7.0, "sample_sd": 2.0} for i, (sample, condition) in
              enumerate((("A", "wet"), ("A", "dry"), ("B", "wet"), ("B", "dry")))]
    doc = {"scientific": {"provenance": {"managed": {"rule_id": "categorical_replicates"},
                                        "replicate_evidence": {"groups": groups}}}}
    layers = [{"dataset_id": g["dataset_id"], "label": g["condition"], "legend": {"visible": i < 2, "label": g["condition"]},
               "marks": [{"style": {"fill_color": "#123456"}}, {"style": {}}]}
              for i, g in enumerate(groups)]
    view = {"layers": layers, "axes": [{"tick_labels": ["Alpha", "Beta"]}]}
    return doc, {"id": "figure:main", "views": [view], "guides": [{"visible": True, "location": "top-left", "columns": 1}]}


def test_condition_styles_and_aliases_apply_to_every_member_with_exact_science():
    doc, spec = _bars()
    science = deepcopy(doc)
    before, after = categorical_change(doc, spec, "figure:main", {"category_aliases": {"A": "Control"},
          "series_styles": {"condition:wet": {"color": "#102030", "label": "Wet state"}}, "legend": {"columns": 2}})
    assert doc == science
    assert before["category_aliases"] == {"A": "Alpha", "B": "Beta"}
    assert after == categorical_edit_targets(doc, spec)["figure:main"]["current"]
    assert [layer["marks"][0]["style"]["fill_color"] for layer in spec["views"][0]["layers"]] == ["#102030", "#123456"] * 2
    assert [layer["legend"]["label"] for layer in spec["views"][0]["layers"]] == ["Wet state","dry"] * 2


@pytest.mark.parametrize("delta", [
    {"series_styles": {"condition:wet": {"marker": "triangle"}}},
    {"category_aliases": {"Alpha": "Edited"}},
    {"category_aliases": {"A": "Beta"}},
    {"series_styles": {"condition:wet": {"label": "dry"}}},
])
def test_reject_unsupported_or_ambiguous_display_binding(delta):
    doc, spec = _bars()
    with pytest.raises(EngineError):
        categorical_change(doc, spec, spec["id"], delta)


@pytest.mark.comprehensive
def test_large_workbook_externalized_evidence_survives_single_review(tmp_path, capfd):
    import json
    from openpyxl import Workbook
    from sciplot_core.cli import main
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_engine.content_store import REFERENCE_KIND
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    def cli(*args):
        exit_code = main([*map(str, args), "--json"])
        body = json.loads(capfd.readouterr().out)
        assert exit_code == 0, body
        return body

    def wire(value):
        path = tmp_path / "request.json"
        path.write_text(json.dumps(value))
        return path

    archive = tmp_path / "large.sciplot"
    source = tmp_path / "physical.xlsx"
    workbook = Workbook()
    ws = workbook.active
    ws.append(["Sample", "Condition", "Strength (MPa)"])
    for sample in ["Control", "New"]:
        for condition in ["Dry", "Wet"]:
            for i in range(450):
                ws.append([sample, condition, 10 + i / 150])
    workbook.save(source)
    create = {"version": 1, "action": "create", "source": str(source), "project_file": str(archive),
              "categorical": {"source_sha256": file_sha256(source), "mode": "mean_sample_sd_n",
                  "sample_column": 0, "condition_column": 1, "value_columns": [{"column_index": 2}],
                  "table_selection": {"sheet": ws.title, "header_rows": [0], "data_start_row": 1,
                                      "data_end_row": ws.max_row}}}
    initial = cli("task", "start", "--request", wire(create), "--task-dir", tmp_path/"create", "--full")["result"]
    source.unlink()
    with project_file_figure(archive, initial["plot_id"]) as (_, _, doc):
        assert doc["scientific"]["provenance"]["replicate_evidence"]["kind"] == REFERENCE_KIND
    request = {"mode": "plan", "plot_id": initial["plot_id"], "base_revision": 0,
               "expected_project_id": initial["project_id"], "expected_revision": initial["revision_token"],
               "idempotency_key": "large categorical", "property": "categorical.display", "target_id": "figure:main",
               "value": {"category_aliases": {"Control": "Reference"}, "series_styles": {"condition:Dry": {"color": "#117733"}}}}
    original = archive.read_bytes()
    planned = cli("plot", "intent", archive, "--request", wire(request), "--direct")
    assert archive.read_bytes() == original
    saved = cli("plot", "intent", archive, "--request", wire(planned["apply_request"]), "--direct")
    assert saved["revision"] == 1
    with project_file_figure(archive, initial["plot_id"]) as (_, _, doc):
        assert doc["scientific_hash"] == initial["scientific_hash"]
