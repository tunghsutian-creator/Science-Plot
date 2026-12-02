"""Explicit display text is caller-owned and cannot mutate scientific arrays."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from sciplot_core.cli.parsers import build_parser
from sciplot_core import cli
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.rheology_tts_spec import compile_tts_spec
from sciplot_core.rheology_tts_style import prepare_tts_presentation
from sciplot_core.workflow.rheology_tts_contract import rheology_capabilities
from sciplot_core.workflow.rheology_tts_style_update import (
    _assert_same_science, _encoding_values, _presentation_plan, apply_suite_style,
)


def _plan():
    return prepare_tts_presentation({"version": 1, "figure_layout": "separate_polymer_modulus",
        "source_binding": {"sources": []}, "transform_ledger": {"actual_mean_C": 219.83},
        "figures": [{"id": "Caller_Supplied", "panels": [{"id": "graph1", "title": "Original data",
            "x_label": "ω", "y_label": "G′", "legend": "lower_right", "series": [
                {"label": "219.8 °C", "role": "measured_curve", "x": [10, 1, .1], "y": [93.1, 64.2, 5.01]},
                {"label": "209.9 °C", "role": "measured_curve", "x": [10, 1, .1], "y": [81.3, 55.6, 4.02]},
            ]}]}]})


def _write(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_prepared_display_labels_and_legend_move_keep_science_and_ids_exact(tmp_path):
    old = _plan()
    supplied = deepcopy(old)
    panel = supplied["figures"][0]["panels"][0]
    panel["series"][0]["label"], panel["series"][1]["label"] = "220 °C", "210 °C"
    panel["legend"] = "upper_left"
    path = _write(tmp_path / "explicit_labels.json", supplied)
    candidate, binding = _presentation_plan(old, path, authoritative_paths=())
    assert candidate == supplied and old == _plan()
    assert binding == {"path": str(path), "sha256": file_sha256(path)}
    before, after = [compile_tts_spec(plan)["figures"][0] for plan in (old, candidate)]
    _assert_same_science(before, after)
    assert _encoding_values(before) != _encoding_values(after)
    assert [s["name"] for s in before["panels"][0]["series"]] == [s["name"] for s in after["panels"][0]["series"]]
    assert [s["legend_key"] for s in after["panels"][0]["series"]] == ["220 °C", "210 °C"]
    assert candidate["transform_ledger"]["actual_mean_C"] == 219.83


@pytest.mark.parametrize("change", ["value", "axis", "source", "transform", "title", "role", "position", "hidden", "identity"])
def test_display_plan_rejects_any_unrelated_change_before_native_work(tmp_path, change):
    old = _plan()
    modified = deepcopy(old)
    panel = modified["figures"][0]["panels"][0]
    if change == "value":
        panel["series"][0]["y"][0] += 1
    elif change == "axis":
        panel["x_min"] = 0
    elif change == "source":
        modified["source_binding"]["sources"] = [{"path": "different", "sha256": "changed"}]
    elif change == "transform":
        modified["transform_ledger"]["actual_mean_C"] = 220
    elif change == "title":
        panel["title"] = "New interpretation"
    elif change == "role":
        panel["series"][0]["role"] = "master_points"
    elif change == "position":
        panel["legend"] = "arbitrary"
    elif change == "hidden":
        panel["legend"] = False
    else:
        panel["series"][0]["series_id"] = "changed"
    with pytest.raises(ValueError):
        _presentation_plan(old, _write(tmp_path / "plan.json", modified), authoritative_paths=())


def test_compiled_science_guard_ignores_only_display_text_and_legend_position():
    old = compile_tts_spec(_plan())["figures"][0]
    new = deepcopy(old)
    new["panels"][0]["series"][0]["legend_key"] = "220 °C"
    _assert_same_science(old, new)
    new["panels"][0]["series"][0]["name"] = "renamed_native_widget"
    with pytest.raises(ValueError):
        _assert_same_science(old, new)


def _sealed_style_preview(tmp_path, monkeypatch, *, with_plan=True):
    from sciplot_core.workflow import rheology_tts_style_update as update
    from sciplot_core.workflow.rheology_tts_tables import write_json
    from test_native_suite_project_commands import bound

    # Fake only native rendering. Plan validation, frozen candidate import,
    # dependency admission and publication all use the real application/store.
    fixture = bound.__wrapped__(tmp_path, monkeypatch)
    workspace, delivery, _source, documents, *_ = fixture
    manifest = json.loads((workspace / "suite.json").read_bytes())
    manifest["figure_layout"] = "separate_polymer_modulus"
    write_json(workspace / "suite.json", manifest)
    write_json(delivery / "data/delivery_manifest.json", manifest)
    for root in (workspace, delivery / "data"):
        write_json(root / "figure_plan.json", _plan())
    external = _write(tmp_path / "provided.json", _plan()) if with_plan else None

    def prepare(_workspace, directory, *, presentation_plan=None):
        candidate_plan, binding = _presentation_plan(_plan(), presentation_plan, authoritative_paths=())
        plan = directory / "figure_plan.json"
        write_json(plan, candidate_plan)
        figures = []
        for receipt in manifest["native_result"]["figures"]:
            spec = directory / (receipt["id"] + ".spec.json")
            spec.write_bytes(Path(receipt["spec_path"]).read_bytes())
            figures.append({"id": receipt["id"], "spec_path": str(spec), "spec_sha256": file_sha256(spec)})
        candidate = directory / "A.vsz"
        candidate.write_bytes(Path(documents[0]["path"]).read_bytes() + b":display-only")
        exported = fixture[6](candidate, directory / "exports" / "A", {"id": "A"})
        return {"kind": "sciplot_rheology_style_preview", "version": 1, "status": "preview_ready",
            "contract_sha256": "f" * 64, "sources": manifest["sources"], "figures": figures,
            "presentation_plan": binding, "plan": str(plan), "candidate_files": {str(plan): file_sha256(plan)},
            "candidates": [{"id": "A", "edit": {"changes": [{"field": "legend"}]}, "export": exported}]}

    monkeypatch.setattr(update, "_prepare_style_preview", prepare)
    preview = update.preview_suite_style(workspace, presentation_plan=external)
    return fixture, manifest, preview, external


def test_plan_dependency_change_blocks_apply_before_publication(tmp_path, monkeypatch):
    from sciplot_core.workflow.rheology_tts_style_storage import snapshot

    fixture, _manifest, preview, external = _sealed_style_preview(tmp_path, monkeypatch)
    workspace, delivery, _source, documents, *_ = fixture
    protected = snapshot([workspace / "suite.json", delivery / "data/delivery_manifest.json",
                          *(Path(item["path"]) for item in documents),
                          *(Path(name) for item in documents for name in item["exports"])])
    external.write_text("changed after preview")
    with pytest.raises(ValueError, match="Stale external presentation plan"):
        apply_suite_style(workspace, Path(preview["preview"]))
    assert snapshot([Path(name) for name in protected]) == protected
    assert not (Path(preview["preview"]).parent / "backup").exists()


def test_sealed_style_review_versions_actual_changes_without_temporary_candidate_paths(tmp_path, monkeypatch):
    import stat
    from sciplot_core.project_store import FileProjectStore

    fixture, _manifest, preview, _external = _sealed_style_preview(tmp_path, monkeypatch)
    workspace, delivery, *_ = fixture
    store = FileProjectStore(workspace, locations={"delivery": delivery})
    record, = store.commands()
    path = Path(preview["preview"])
    review = json.loads(path.read_bytes())
    assert review["kind"] == "sciplot_rheology_style_preview" and review["version"] == 2
    assert review["candidates"] == [{"id": "A", "edit": {"changes": [{"field": "legend"}]}}]
    assert all(record["draft"]["writes"][name]["sha256"] == digest
               for name, digest in review["candidate_files"].items())
    assert record["read_set"] == record["metadata"]["read_set"]
    assert "baseline" not in review and "plan" not in review
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert not (workspace / "style_previews").exists()


@pytest.mark.parametrize("target", ["candidate_bytes", "review_bytes", "whole_draft"])
def test_corrupted_core_style_evidence_is_refused_before_repair_or_publication(tmp_path, monkeypatch, target):
    from sciplot_core.project_store import FileProjectStore, ProjectConflict
    from sciplot_core.project_store.io import StoreIO
    from sciplot_core.workflow.rheology_tts_style_storage import snapshot

    fixture, _manifest, preview, _external = _sealed_style_preview(tmp_path, monkeypatch)
    workspace, delivery, source, documents, *_ = fixture
    store = FileProjectStore(workspace, locations={"delivery": delivery})
    record, = store.commands()
    group, suffix = ("writes", ".pdf") if target == "candidate_bytes" else ("artifacts", "preview.json")
    entry = next(value for name, value in record["draft"][group].items() if name.endswith(suffix))
    protected = snapshot([source, workspace / "suite.json", workspace / "figure_plan.json",
        delivery / "data/delivery_manifest.json", delivery / "data/figure_plan.json",
        *(Path(document["path"]) for document in documents),
        *(Path(path) for document in documents for path in document["exports"])])
    head = (workspace / ".sciplot_store/head.json").read_bytes()
    faults, repairs = [], []
    read, get = StoreIO.read, StoreIO.get

    def corrupt_read(io, name):
        value = read(io, name)
        if io.root == workspace and name.startswith("drafts/") and name.endswith(".json"):
            faults.append(name)
            value = deepcopy(value)
            value["result"]["numerical_refit"] = True
        return value

    def corrupt_bytes(io, supplied):
        data = get(io, supplied)
        if io.root == workspace and supplied == entry:
            faults.append(supplied["sha256"])
            return data + b":changed after review"
        return data

    def forbidden_repair(_store):
        repairs.append("repair")
        pytest.fail("Corrupt style evidence must be refused before project repair")

    with monkeypatch.context() as fault:
        fault.setattr(StoreIO, "read" if target == "whole_draft" else "get",
                      corrupt_read if target == "whole_draft" else corrupt_bytes)
        fault.setattr(FileProjectStore, "recover", forbidden_repair)
        with pytest.raises(ProjectConflict, match="sealed command candidate changed|sealed candidate view has conflicting bytes"):
            apply_suite_style(workspace, Path(preview["preview"]))
    assert faults and not repairs
    assert (workspace / ".sciplot_store/head.json").read_bytes() == head
    assert snapshot([Path(path) for path in protected]) == protected
    assert store.query(record["command_id"])["phase"] == "needs_review"
    assert fixture[5] == ["export"]
    assert not (Path(preview["preview"]).parent / "applied.json").exists()


def test_optional_report_loss_retains_only_the_accepted_decision_without_native_retry(tmp_path, monkeypatch):
    from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation
    from sciplot_core.project_store import FileProjectStore, ProjectConflict
    from sciplot_core.workflow.rheology_tts_style_storage import snapshot
    from sciplot_core.workflow.rheology_tts_style_update import preview_suite_style

    fixture, _manifest, _first, _external = _sealed_style_preview(tmp_path, monkeypatch)
    workspace, delivery, source, documents, *_ = fixture
    store = FileProjectStore(workspace, locations={"delivery": delivery})
    current = store.snapshot()
    supply = ProjectCommand.create("save", "supplied-report", project_id=current["project_id"],
        expected_generation=current["generation"], read_set={"analysis.json": None}, write_set=["analysis.json"],
        request={"caller_evidence": "analysis.json"})
    ProjectCommands(store).execute(supply, lambda: ProjectMutation({"analysis.json": b"caller report"}, {}))
    second = preview_suite_style(workspace)
    record = ProjectCommands(store).query_decision(second["decision_id"])
    report = workspace / "analysis.json"
    assert record["read_set"]["analysis.json"] == file_sha256(report)
    protected = snapshot([source, workspace / "suite.json", delivery / "data/delivery_manifest.json",
        *(Path(document["path"]) for document in documents),
        *(Path(path) for document in documents for path in document["exports"])])
    head = (workspace / ".sciplot_store/head.json").read_bytes()
    report.unlink()
    calls = list(fixture[5])
    for _attempt in range(2):
        with pytest.raises(ProjectConflict, match="whole-set membership changed"):
            apply_suite_style(workspace, Path(second["preview"]))
        refused = store.query(record["command_id"])
        assert refused["phase"] == "accepted" and refused["accepted"] is True
        assert refused["decision_id"] == record["decision_id"] and "committed_generation" not in refused
        assert (workspace / ".sciplot_store/head.json").read_bytes() == head
        assert snapshot([Path(path) for path in protected]) == protected
        assert fixture[5] == calls


def test_public_cli_and_capabilities_advertise_and_forward_explicit_plan(tmp_path, monkeypatch):
    from sciplot_core.cli.dispatch.rheology import dispatch_rheology
    from sciplot_core.workflow import rheology_tts_style_update as update

    workspace, plan = tmp_path / "suite", tmp_path / "labels.json"
    args = build_parser().parse_args(["rheology", "style-preview", str(workspace),
                                           "--presentation-plan", str(plan), "--json"])
    seen = []
    monkeypatch.setattr(update, "preview_suite_style", lambda w, **kw: seen.append((w, kw)) or {"status": "no_change"})
    assert dispatch_rheology(args) == 0
    assert seen == [(workspace, {"presentation_plan": plan})]
    capability = rheology_capabilities()
    assert "--presentation-plan" in capability["actions"]["style_preview"]
    assert capability["presentation_update"]["allowed_changes"] == ["series.label", "panel.legend"]
    assert "never rounds" in capability["presentation_update"]["temperature_labels"]
