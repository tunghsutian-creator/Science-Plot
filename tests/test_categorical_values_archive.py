"""Public categorical original values share the editable archive and native pipeline."""
import csv
import json
from pathlib import Path

import pytest

from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from test_task_ordinary_categorical_native import _binding, _cli, _document, _request


def _rows(path, plot):
    with project_file_figure(path, plot) as (_, owner, doc), repository_scope(owner), owner.backend_scope(), owner.query_scope(owner.attachment.root):
        root = owner.attachment.root
        return (resolve_provenance_value(root, doc, "categorical_value_evidence"),
                resolve_provenance_value(root, doc, "datasets"), figure_spec(doc))


@pytest.mark.comprehensive
def test_given_archive_cli_mcp_and_legacy_agree_on_exact_original_values(tmp_path):
    import anyio
    from mcp import Client
    from test_mcp_stdio import _parameters
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_backends.figure_marks import mark_path
    from sciplot_core.plot_backends.native_primitives import dataset_name
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    root = tmp_path.resolve()
    source = root / "original.csv"
    source.write_text("Sample,Condition,Strength (MPa)\n1,wet,19.000000000000004\n01,dry,5\n01,wet,10\n1,dry,9\n")
    sha = file_sha256(source)
    binding = _binding(source, category_order=["01", "1"], condition_order=["dry", "wet"],
        category_aliases={"01": "Reference", "1": "Modified"},
        series_styles=[{"label":"dry","marker_fill_mode":"open","color":"#215977"}], legend_position="upper_left", legend_columns=2)
    legacy_request = _request(root, source, binding, out=str(root / "legacy"))
    legacy = _cli("task", "start", "--request", legacy_request, "--task-dir", root / "legacy-task")
    legacy_vsz, _, legacy_spec = _document(legacy)
    target = root / "given.sciplot"
    request = _request(root, source, binding, project_file=str(target))
    cli_result = _cli("task", "start", "--request", request, "--task-dir", root / "cli-task")["result"]
    assert cli_result["status"] == "saved"

    path = root / "mcp.sciplot"
    wire = {**json.loads(request.read_text()), "project_file": str(path)}
    async def run():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            reply = await client.call_tool("sciplot_task_start", {"request": wire, "task_dir": str(root/"mcp-task")})
            assert not reply.is_error, reply.content
            return reply.structured_content["result"]
    mcp_result = anyio.run(run)
    assert mcp_result["status"] == "saved" and mcp_result["scientific_hash"] == cli_result["scientific_hash"]
    poll = _request(root, source, binding, append_to=str(path), expected_generation=mcp_result["generation"])
    appended = _cli("task", "start", "--request", poll, "--task-dir", root/"append-task")["result"]
    assert appended["plot_id"] != mcp_result["plot_id"]
    assert appended["scientific_hash"] == mcp_result["scientific_hash"]
    source.rename(source.with_suffix(".moved"))
    moved = target.rename(root / "moved.sciplot")
    plot_id = cli_result["plot_id"]
    evidence, datasets, spec = _rows(moved, plot_id)
    assert evidence["sha256"] == sha
    assert spec["views"][0]["axes"][0]["tick_labels"] == ["Reference", "Modified"]
    assert [[(c["sample"], c["condition"], c["row_index"], c["column_index"]) for c in member["observations"]]
            for member in evidence["members"]] == [[("01","dry",2,2),("1","dry",4,2)], [("01","wet",3,2),("1","wet",1,2)]]
    assert all(member["unit"] == "MPa" and "n" not in member for member in evidence["members"])
    token = root / "revision.json"
    token.write_text(json.dumps(cli_result["revision_token"]))
    native = _cli("plot", "export", moved, "--plot-id", plot_id, "--revision", 0, "--revision-token", token,
                  "--editable-vsz", "--output-dir", root / "saved-native", "--direct")
    with loaded_native_document(Path(native["exports"][0]["path"])) as current, loaded_native_document(legacy_vsz) as old:
        native_markers = [current.resolveSettingPath(None, mark_path("view:main", f"layer:group:{i}", f"point:{i}") + "/marker").get()
                          for i in range(2)]
        from sciplot_core.plot_backends.figure_marks import graph_path
        from sciplot_core.plot_backends.native_primitives import native_name
        point = mark_path("view:main", "layer:group:0", "point:0")
        key = graph_path("view:main") + "/" + native_name("legend-symbol", "guide:legend:0")
        for widget in (point, key):
            assert current.resolveSettingPath(None, widget + "/MarkerLine/color").get().lower() == "#215977"
            assert current.resolveSettingPath(None, widget + "/MarkerFill/color").get().lower() == "#ffffff"
        assert native_markers == [item["marker"] for item in legacy_spec["series"]] == ["circle", "square"]
        for indexed, prev in zip(datasets.values(), legacy_spec["series"], strict=True):
            actual = [float(v).hex() for v in current.data[dataset_name(indexed["id"], "y")].data]
            legacy_values = [float(v).hex() for v in old.data[prev["y_name"]].data]
            assert actual == legacy_values == [float(v).hex() for v in indexed["columns"]["y"]["values"]]


    old_hash = file_sha256(moved)
    blocked = _cli("task", "edit-context", moved, "--operation", "set_category_display_labels", success=False)
    assert blocked["status"] == "failed" and file_sha256(moved) == old_hash
    request = root / "axis-intent.json"
    request.write_text(json.dumps({"mode": "plan", "plot_id": plot_id, "base_revision": 0,
        "idempotency_key": "axis-title", "property": "axis.label", "target_id": "axis:y", "value": "Strength / MPa"}))
    plan = _cli("plot", "intent", moved, "--request", request, "--direct")
    assert not plan["saved"] and file_sha256(moved) == old_hash
    request.write_text(json.dumps(plan["apply_request"]))
    saved = _cli("plot", "intent", moved, "--request", request, "--direct")
    assert saved["saved"] and saved["revision"] == 1 and saved["scientific_hash"] == cli_result["scientific_hash"]
    assert _rows(moved, plot_id)[:2] == (evidence, datasets)

@pytest.mark.comprehensive
def test_given_archive_only_breaks_explicit_physical_missing_cells(tmp_path):
    import math
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_backends.native_primitives import dataset_name
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    root = tmp_path.resolve()
    source = root / "gaps.csv"
    source.write_text("Sample,Condition,Strength (MPa)\n01,wet,1.25\n1,wet,\n2,wet,8.5\n")
    target = root / "gaps.sciplot"
    req = _request(root, source, _binding(source), project_file=str(target))
    blocked = _cli("task", "start", "--request", req, "--task-dir", root/"no-policy", success=False)
    assert blocked["status"] == "needs_input" and blocked["question"]["reason_code"] == "incomplete_categorical_given_values"
    assert not target.exists()
    question = blocked["question"]
    response = root / "continue.json"
    response.write_text(json.dumps({**question["response_template"], "missing_values": "exclude"}))
    saved = _cli("task", "resume", root/"no-policy", "--response", response)["result"]
    source.unlink()
    evidence, datasets, _ = _rows(target, saved["plot_id"])
    assert datasets["given:0"]["columns"]["y"]["values"] == [1.25,None,8.5]
    assert [cell["value"] for cell in evidence["members"][0]["observations"]] == [1.25,None,8.5]
    token = root / "token.json"
    token.write_text(json.dumps(saved["revision_token"]))
    native = _cli("plot", "export", target, "--plot-id", saved["plot_id"], "--revision", 0, "--revision-token", token,
                  "--editable-vsz", "--output-dir", root / "gap-native", "--direct")
    with loaded_native_document(Path(native["exports"][0]["path"])) as opened:
        data = opened.data[dataset_name("given:0", "y")].data
        assert data[0] == 1.25 and math.isnan(data[1]) and data[2] == 8.5
    ops = [{"op":"create_page","name":"Original conditions","rows":1,"columns":1,"width_mm":120,"height_mm":96},
           {"op":"add_figure","id":"given","plot_id":saved["plot_id"],"row":0,"column":0}]
    _cli("compose","archive-apply",target,"--page","main","--operations",json.dumps(ops))
    before = file_sha256(target)
    exported = _cli("compose","archive-export-source-data",target,"--page","main","--expected-revision",0,"--out",root/"draft")
    with Path(exported["source_data"]).open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [(row["sample"],row["row_0"],row["raw_value"]) for row in rows] == [("01","1","1.25"),("1","2",""),("2","3","8.5")]
    assert "line remains broken" in rows[1]["notes"]
    assert file_sha256(target) == before


@pytest.mark.focused
def test_given_values_archive_plans_once_from_the_managed_original_binding(tmp_path, monkeypatch):
    from sciplot_core import task_categorical_archive, task_categorical_creation
    from sciplot_core.foundation.source_tree import source_tree_sha256

    source = tmp_path / "styled.csv"
    source.write_text("Sample,Condition,Strength (MPa)\nA,wet,5\nB,wet,7\nA,dry,1\nB,dry,2\n")
    binding = _binding(source, series_styles=[{"label": "dry", "marker": "triangle", "color": "#215977"}])
    state = {"task_dir": str(tmp_path / "task"), "source_sha256": source_tree_sha256(source),
             "request": {"source": str(source), "project_file": str(tmp_path / "new.sciplot"),
                         "categorical": binding}}
    original = task_categorical_archive.resolve_values
    calls = []

    def resolve(source_ref, reference):
        calls.append((source_ref["sha256"], reference["missing_values"]))
        return original(source_ref, reference)

    def legacy(*args, **kwargs):
        pytest.fail("A complete single-file categorical request must not project a legacy preview.")

    monkeypatch.setattr(task_categorical_archive, "resolve_values", resolve)
    monkeypatch.setattr(task_categorical_creation, "build_categorical_preview", legacy)
    monkeypatch.setattr(task_categorical_creation, "categorical_table_facts", legacy)
    request = task_categorical_creation.plan_categorical_task(state)
    assert calls == [(binding["source_sha256"], "none_present")]
    assert "categorical_plan" not in state
    [style] = request["data_binding"]["provenance"]["categorical_values"]["categorical"]["series_styles"]
    assert style["label"] == "dry" and style["series_id"] == request["data_binding"]["slots"]["layer:group:1"]["sample"]
    wet, dry = request["template_definition"]["figure_spec"]["views"][0]["layers"]
    assert wet["marks"][1]["style"].get("marker") is None
    assert dry["marks"][1]["style"] == {"marker": "triangle", "marker_color": "#215977"}
