"""The public prepared save path leaves an editable file, not a native delivery folder."""

from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest

from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_commands import PreparedSource, ProjectCommand, ProjectCommands, ProjectMutation
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import create_project_file
from sciplot_core.project_lifecycle.project_file_curve_trace import read_curve_trace
from sciplot_core.project_lifecycle.project_file_save_as import save_project_file_as
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_summary
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.rheology_tts_spec import prepare_and_compile_tts_spec
from sciplot_core.workflow.rheology_tts_project import save_prepared_project
from test_prepared_tts_managed_sources import _case
from test_project_file_append import _save_axis_revision


def test_prepared_save_portable_sources_and_independent_revision(tmp_path):
    old = tmp_path / "original"
    _, plan, _ = _case(old)
    archive = old / "editable.sciplot"
    request_path = tmp_path / "request.json"
    request = {"version": 1, "project_file": str(archive), "prepared_plan": plan["path"],
               "prepared_plan_sha256": plan["sha256"], "figure_ids": ["Fixed210", "Master"], "idempotency_key": "two-figures"}
    request_path.write_text(json.dumps(request))
    saved = save_prepared_project(request_path)
    assert saved["status"] == "saved"
    ids = {f["figure_id"]: f["plot_id"] for f in saved["figures"]}
    assert set(ids) == {"Fixed210", "Master"} and len(set(ids.values())) == 2
    before = archive.read_bytes()
    moved = archive.rename(tmp_path / "renamed.sciplot")
    shutil.rmtree(old)
    request_path.write_text(json.dumps({**request, "project_file": str(moved)}))
    assert save_prepared_project(request_path)["status"] == "already_saved"
    assert moved.read_bytes() == before and set(tmp_path.iterdir()) == {moved, request_path}
    plans = {"Fixed210": ([10, 1], [18, 9], None), "Master": ([25, 2.5], [30, 18], 2.5)}
    for name, (x, y, factor) in plans.items():
        with project_file_figure(moved, ids[name]) as (session, owner, document):
            layer = next(iter(document["scientific"]["mappings"]))
            traced = read_curve_trace(session, owner, document, {"target": layer, "point_start": 0, "point_end": 2})
            assert document["revision"] == 0
            assert traced["prepared_tts"].get("aT") == factor
            assert [p["mapped"] for p in traced["points"]] == [{"x": a, "y": b} for a, b in zip(x, y, strict=True)]
    master = next(f for f in saved["figures"] if f["plot_id"] == ids["Master"])
    _save_axis_revision(moved, ids["Master"], "Reduced angular frequency after edit")
    with project_file_figure(moved, ids["Master"]) as (_, _, current):
        assert current["revision"] == 1
        assert current["scientific_hash"] == master["scientific_hash"]
        assert current["presentation_hash"] != master["presentation_hash"]
    with project_file_figure(moved, ids["Fixed210"]) as (_, _, current):
        assert current["revision"] == 0


def test_prepared_save_refuses_changed_plan_before_publication(tmp_path):
    _, plan, _ = _case(tmp_path / "original")
    archive = tmp_path / "never.sciplot"
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps({"version": 1, "project_file": str(archive), "prepared_plan": plan["path"],
        "prepared_plan_sha256": sha256(b"different plan").hexdigest(),
        "figure_ids": ["Fixed210", "Master"], "idempotency_key": "wrong-plan"}))
    with pytest.raises(EngineError) as refused:
        save_prepared_project(request_path)
    assert refused.value.reason_code == "managed_source_changed"
    assert not archive.exists()


def _prepared_native_archive(folder, *, changed):
    plan, plan_source, originals = _case(folder)
    workspace, delivery = folder / "workspace", folder / "delivery"
    workspace.mkdir()
    delivery.mkdir()
    store = FileProjectStore(workspace, locations={"delivery": delivery})
    baseline = store.snapshot(import_legacy=True)
    sources = [PreparedSource(f"{index:032x}", row["path"], row["sha256"], Path(row["path"]).read_bytes(),
                              (row["source_id"],), 0o600)
               for index, row in enumerate([plan_source, *originals], 1)]
    writes, documents, receipts = {}, [], []
    _, compiled = prepare_and_compile_tts_spec(plan)
    for figure in compiled["figures"]:
        name = figure["id"]
        initial = f"{name}: creation document".encode()
        current = initial + b": native edit" if changed and name == "Master" else initial
        spec = json.dumps({"figure": figure}).encode()
        writes[f"@delivery/editable/{name}.vsz"] = current
        writes[f"initial_render/{name}.spec.json"] = spec
        documents.append({"id": name, "path": str(delivery / "editable" / f"{name}.vsz"),
                          "sha256": sha256(current).hexdigest()})
        receipts.append({"id": name, "document_sha256": sha256(initial).hexdigest(),
                         "spec_sha256": sha256(spec).hexdigest()})
    writes["suite.json"] = json.dumps({"kind": "sciplot_rheology_tts_suite", "version": 1,
        "workspace": str(workspace), "delivery": str(delivery), "sources": originals,
        "prepared_input": plan_source, "documents": documents, "native_result": {"figures": receipts}}).encode()
    mutation = ProjectMutation(writes, {}, prepared_sources=sources)
    command = ProjectCommand.create("attachment_import", "seal-native-suite", project_id=baseline["project_id"],
        expected_generation=baseline["generation"], read_set=dict.fromkeys(writes), write_set=sorted(writes),
        request={"prepared_digest": mutation.prepared_digest})
    saved = ProjectCommands(store).publish_prepared(command, mutation)
    archive = folder / "original.sciplot"
    receipt = create_project_file(archive, store, expected_generation=saved["generation"])
    return archive, receipt, plan_source["sha256"]


@pytest.mark.parametrize("changed", [False, True])
def test_first_open_advertises_only_sealed_candidates_and_save_checks_native_edit(tmp_path, monkeypatch, changed):
    from sciplot_core import rheology_tts_render

    def forbidden(*args, **kwargs):
        pytest.fail("Opening or continuing a prepared archive must not render native files.")

    monkeypatch.setattr(rheology_tts_render, "render_tts_figures", forbidden)
    originals = tmp_path / "originals"
    archive, receipt, plan_sha = _prepared_native_archive(originals, changed=changed)
    moved = archive.rename(tmp_path / "moved.sciplot")
    before = moved.read_bytes()
    shutil.rmtree(originals)
    service = PlotService()
    try:
        discovery = service.open(moved)
    finally:
        service.close()
    assert discovery == {
        "kind": "sciplot_project_file_prepared_migration", "version": 1, "read_only": True,
        "project_file": str(moved), "project_id": receipt.project_id, "generation": receipt.generation,
        "prepared_plan_sha256": plan_sha, "eligibility": "not_checked",
        "figures": [{"figure_id": "Fixed210"}, {"figure_id": "Master"}],
        "next_step": {"command": "sciplot rheology save-project --request REQUEST.json --json",
            "required": ["project_file", "figure_ids"],
            "request": {"version": 1, "source_project": str(moved), "source_project_id": receipt.project_id,
                        "source_generation": receipt.generation, "prepared_plan_sha256": plan_sha,
                        "idempotency_key": f"prepared-native-suite:{receipt.generation}"}},
    }
    assert set(tmp_path.iterdir()) == {moved}
    assert moved.read_bytes() == before
    destination = tmp_path / "editable.sciplot"
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps({**discovery["next_step"]["request"],
        "project_file": str(destination), "figure_ids": ["Master"]}))
    if changed:
        with pytest.raises(EngineError) as refused:
            save_prepared_project(request_path)
        assert refused.value.reason_code == "prepared_tts_archive_style_not_supported" and not destination.exists()
    else:
        result = save_prepared_project(request_path)
        assert result["project_id"] != receipt.project_id and result["figures"][0]["figure_id"] == "Master"
        assert project_file_summary(destination, "Master")["revision"] == 0
    assert moved.read_bytes() == before


def test_prepared_save_as_preserves_figure_names_but_not_plot_handles_or_history(tmp_path):
    _, plan, _ = _case(tmp_path / "original")
    source, target = tmp_path / "source.sciplot", tmp_path / "fork.sciplot"
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps({"version": 1, "project_file": str(source), "prepared_plan": plan["path"],
        "prepared_plan_sha256": plan["sha256"], "figure_ids": ["Fixed210", "Master"], "idempotency_key": "named"}))
    saved = save_prepared_project(request_path)
    master = next(f for f in saved["figures"] if f["figure_id"] == "Master")
    _save_axis_revision(source, master["plot_id"], "New source frequency label")
    current = project_file_summary(source, "Master")
    before = source.read_bytes()
    copied = save_project_file_as(source, target, expected_project_id=current["project_id"],
                                  expected_generation=current["generation"])
    assert copied["project_id"] != current["project_id"] and not copied["history_copied"]
    assert {f["figure_id"] for f in copied["figures"]} == {"Fixed210", "Master"}
    for figure in copied["figures"]:
        orig = project_file_summary(source, figure["figure_id"])
        fork = project_file_summary(target, figure["figure_id"])
        assert fork["plot_id"] == figure["plot_id"] != orig["plot_id"]
        assert fork["revision"] == 0 and fork["scientific_hash"] == orig["scientific_hash"]
        assert fork["presentation_hash"] == orig["presentation_hash"]
        with pytest.raises(EngineError, match="no saved figure"):
            project_file_summary(target, orig["plot_id"])
    copied_master = project_file_summary(target, "Master")
    _save_axis_revision(target, copied_master["plot_id"], "Fork only frequency label")
    assert project_file_summary(target, "Master")["revision"] == 1
    assert project_file_summary(source, "Master") == current and source.read_bytes() == before


@pytest.mark.parametrize("axis,label", [
    ("y", "Loss modulus (Pa)"),
    ("x", "Angular frequency (rad/s)"),
    ("x", "My horizontal variable (rad/s)"),
])
def test_prepared_save_rejects_wrong_or_unidentified_scientific_axis(tmp_path, axis, label):
    plan, source, _ = _case(tmp_path / "original")
    plan["figures"][1]["panels"][0][axis + "_label"] = label
    path = Path(source["path"])
    path.write_text(json.dumps(plan))
    archive = tmp_path / "never.sciplot"
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps({"version": 1, "project_file": str(archive), "prepared_plan": str(path),
        "prepared_plan_sha256": sha256(path.read_bytes()).hexdigest(),
        "figure_ids": ["Fixed210", "Master"], "idempotency_key": "wrong-axis"}))
    with pytest.raises(EngineError) as refused:
        save_prepared_project(request_path)
    assert refused.value.reason_code == "prepared_tts_trace_unsupported"
    assert refused.value.repair["axis"] == axis and not archive.exists()
