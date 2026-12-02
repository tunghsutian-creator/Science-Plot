from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from sciplot_core.foundation.source_locations import selected_source_resolver
from sciplot_core.project_store import ProjectConflict
from sciplot_core.project_store.runtime import project_candidate_runtime
from sciplot_core.study_model import package_contract as package_owner
from sciplot_core.study_model import run_artifacts as artifacts_owner
from sciplot_core.study_model.package_contract import _source_exists
from sciplot_core.study_model.run_artifacts import _json_contract_matches
from test_study_artifact_locations import seed

from sciplot_core.figure_plan import (
    FigureOutcome,
    FigureTask,
    ResolvedFigurePlan,
    merge_figure_outcomes,
)
from sciplot_core.study_model import (
    build_output_package_contract,
    verify_output_package_contract,
)


def _base_manifest(output_dir: Path) -> dict[str, object]:
    output_dir.mkdir()
    for relative, content in {
        "request_snapshot.json": "{}\n",
        "manifest.json": "{}\n",
        "review.html": "<html></html>\n",
        "revision_brief.md": "# Review\n",
    }.items():
        (output_dir / relative).write_text(content, encoding="utf-8")
    figures = output_dir / "figures"
    figures.mkdir()
    pdf = figures / "figure_a.pdf"
    tiff = figures / "figure_a_300dpi.tiff"
    pdf.write_bytes(b"pdf")
    tiff.write_bytes(b"tiff")
    return {
        "figures": [str(pdf), str(tiff)],
        "qa": {"status": "passed"},
        "result": {},
        "semantic": {"rule_id": "legacy_custom_rule"},
        "request": {"rule_id": "legacy_custom_rule"},
    }


def _artifact_by_id(contract: dict[str, object]) -> dict[str, dict[str, object]]:
    artifacts = contract["artifacts"]
    assert isinstance(artifacts, list)
    return {
        str(item["id"]): item
        for item in artifacts
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }


def _write_contract(path: Path, *, kind: str) -> None:
    path.write_text(
        json.dumps({"kind": kind}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def test_output_package_contract_handles_nullable_manifest_objects(
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "base"
    manifest = _base_manifest(output_dir)
    manifest.update(
        {
            "result": None,
            "raw_archive": None,
            "publication_intent": None,
            "transform_ledger": None,
            "publication_qa": None,
            "qa": None,
        }
    )

    incomplete = build_output_package_contract(output_dir, manifest=manifest)

    assert incomplete["complete"] is False
    assert [(item["id"], item["exists"]) for item in incomplete["artifacts"]] == [
        ("request_snapshot", True),
        ("manifest", True),
        ("review_html", True),
        ("revision_brief", True),
        ("pdf", True),
        ("tiff_300", True),
        ("qa", False),
    ]

    manifest["qa"] = {"status": "passed"}
    complete = build_output_package_contract(output_dir, manifest=manifest)
    verification = verify_output_package_contract(
        complete,
        output_dir=output_dir,
        manifest=manifest,
    )

    assert complete["complete"] is True
    assert verification["passed"] is True
    assert verification["recorded"] == complete
    assert verification["expected"] == complete


def test_output_package_contract_tracks_optional_and_live_artifacts(
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "optional"
    manifest = _base_manifest(output_dir)
    tables = output_dir / "tables"
    tables.mkdir()
    metrics = tables / "analysis_metrics.csv"
    metrics.write_text("metric,value\nx,1\n", encoding="utf-8")
    raw_archive = output_dir / "raw" / "source.csv"
    raw_archive.parent.mkdir()
    raw_archive.write_text("x,y\n1,2\n", encoding="utf-8")
    contract_kinds = {
        "publication_intent.json": "sciplot_publication_intent",
        "transform_ledger.json": "sciplot_transform_ledger",
        "journal_profile.json": "sciplot_publication_profile",
        "publication_qa.json": "sciplot_publication_qa",
    }
    for filename, kind in contract_kinds.items():
        _write_contract(output_dir / filename, kind=kind)
    manifest.update(
        {
            "result": {"analysis_metrics": [{"metric": "x", "value": 1}]},
            "raw_archive": {"path": str(raw_archive)},
            "publication_intent": {"target_status": "confirmed"},
            "transform_ledger": {"status": "runtime_recorded"},
            "publication_qa": {"status": "passed"},
        }
    )

    contract = build_output_package_contract(output_dir, manifest=manifest)
    artifact_ids = [item["id"] for item in contract["artifacts"]]

    assert contract["complete"] is True
    assert artifact_ids == [
        "request_snapshot",
        "manifest",
        "review_html",
        "revision_brief",
        "analysis_metrics",
        "raw_archive",
        "publication_intent",
        "transform_ledger",
        "journal_profile",
        "publication_qa",
        "pdf",
        "tiff_300",
        "qa",
        "transform_lineage_reviewed",
        "publication_intent_valid_contract",
        "transform_ledger_valid_contract",
        "journal_profile_valid_contract",
        "publication_qa_valid_contract",
        "publication_qa_passed",
    ]

    draft_manifest = deepcopy(manifest)
    draft_manifest["publication_intent"] = {"target_status": "draft"}
    draft_manifest["publication_qa"] = None
    draft_contract = build_output_package_contract(
        output_dir,
        manifest=draft_manifest,
    )
    assert draft_contract["complete"] is True
    assert "publication_qa_passed" not in {
        item["id"] for item in draft_contract["artifacts"]
    }

    confirmed_nullable = deepcopy(manifest)
    confirmed_nullable["transform_ledger"] = None
    confirmed_nullable["publication_qa"] = None
    nullable_contract = build_output_package_contract(
        output_dir,
        manifest=confirmed_nullable,
    )
    nullable_artifacts = _artifact_by_id(nullable_contract)
    assert nullable_contract["complete"] is False
    assert nullable_artifacts["transform_lineage_reviewed"]["exists"] is False
    assert nullable_artifacts["publication_qa_passed"]["exists"] is False

    forged = deepcopy(contract)
    forged["artifacts"][0]["path"] = str(output_dir / "forged.json")
    forged_check = verify_output_package_contract(
        forged,
        output_dir=output_dir,
        manifest=manifest,
    )
    assert forged_check["passed"] is False
    assert forged_check["checks"]["live_complete"] is True
    assert forged_check["checks"]["artifact_records_match_live"] is False
    assert forged_check["failed_checks"] == ["artifact_records_match_live"]

    metrics.unlink()
    live_check = verify_output_package_contract(
        contract,
        output_dir=output_dir,
        manifest=manifest,
    )
    assert live_check["passed"] is False
    assert live_check["checks"]["live_complete"] is False
    assert live_check["checks"]["artifact_records_match_live"] is False
    assert (
        _artifact_by_id(live_check["expected"])["analysis_metrics"]["exists"] is False
    )


def test_output_package_contract_preserves_figure_plan_gate_states(
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "plans"
    manifest = _base_manifest(output_dir)
    manifest.update(
        {
            "semantic": {"rule_id": "impact_metric"},
            "request": {"rule_id": "impact_metric"},
        }
    )

    missing = build_output_package_contract(output_dir, manifest=manifest)
    missing_gate = _artifact_by_id(missing)["resolved_figure_plan_complete"]
    assert missing["complete"] is False
    assert missing_gate["exists"] is False
    assert (
        missing_gate["details"]["reason"]
        == "resolved_figure_plan_required_for_supported_rule"
    )

    invalid_manifest = deepcopy(manifest)
    invalid_manifest["resolved_figure_plan"] = {"version": 999}
    invalid = build_output_package_contract(
        output_dir,
        manifest=invalid_manifest,
    )
    invalid_gate = _artifact_by_id(invalid)["resolved_figure_plan_complete"]
    assert invalid["complete"] is False
    assert invalid_gate["exists"] is False
    assert invalid_gate["details"]["reason"].startswith("invalid_resolved_figure_plan:")

    task = FigureTask(
        figure_id="figure_a",
        order=1,
        title="Figure A",
        x_metric="x",
        y_metric="y",
        template="point_line",
        artifact_stem="figure_a",
        document_stem="figure_a",
    )
    planned = ResolvedFigurePlan.planned(
        rule_id="impact_metric",
        selection_policy="test_selection",
        primary_figure_id=task.figure_id,
        tasks=(task,),
    )
    figures = [Path(path) for path in manifest["figures"]]
    vsz = output_dir / "studio" / "figure_a.vsz"
    vsz.parent.mkdir()
    vsz.write_text("# Veusz saved document\n", encoding="utf-8")
    plan = merge_figure_outcomes(
        planned,
        (
            FigureOutcome(
                figure_id=task.figure_id,
                status="ready",
                artifacts=(str(vsz), *(str(path) for path in figures)),
            ),
        ),
    )
    plan_payload = plan.to_payload()
    manifest.update(
        {
            "resolved_figure_plan": plan_payload,
            "result": {
                "resolved_figure_plan": plan_payload,
            },
            "study_model": {
                "run": {
                    "resolved_figure_plan": plan_payload,
                }
            },
        }
    )

    complete = build_output_package_contract(output_dir, manifest=manifest)
    complete_gate = _artifact_by_id(complete)["resolved_figure_plan_complete"]
    assert complete["complete"] is True
    assert complete_gate["exists"] is True
    assert complete_gate["details"]["valid"] is True
    assert complete_gate["details"]["complete"] is True
    assert complete_gate["details"]["plan_id"] == plan.plan_id


def test_package_presence_uses_candidate_view_for_literal_members_and_preserves_directories(tmp_path):
    project, source, store, snapshot, private, *_ = seed(tmp_path)
    output = private / 'package'
    manifest = _base_manifest(output)
    archive = private / 'raw/copy.csv'
    archive.parent.mkdir()
    archive.write_bytes(source.read_bytes())
    manifest['raw_archive'] = {'path': str(project / 'raw/copy.csv')}
    manifest['figures'] = [str(project / Path(path).relative_to(private)) for path in manifest['figures']]
    before = deepcopy(manifest), source.read_bytes(), archive.read_bytes()
    assert not (project / 'package').exists() and not (project / 'raw').exists()
    with project_candidate_runtime(store, private):
        physical = build_output_package_contract(output, manifest=manifest)
        literal = build_output_package_contract(project / 'package', manifest=manifest)
        assert physical['complete'] is True and literal['complete'] is True
        assert [(row['id'], row['exists']) for row in physical['artifacts']] == [
            (row['id'], row['exists']) for row in literal['artifacts']]
        assert _artifact_by_id(physical)['raw_archive']['path'] == manifest['raw_archive']['path']
        assert verify_output_package_contract(physical, output_dir=output, manifest=manifest)['passed'] is True
        directory_manifest = {**manifest, 'raw_archive': {'path': str(project / 'raw')}}
        assert _artifact_by_id(build_output_package_contract(output, manifest=directory_manifest))['raw_archive']['exists'] is True
        assert _json_contract_matches(project / 'raw', 'sciplot_publication_intent') is False
    assert (manifest, source.read_bytes(), archive.read_bytes()) == before and store.snapshot() == snapshot


def test_package_presence_distinguishes_missing_from_source_alias_and_version_refusals(tmp_path):
    project, source, store, snapshot, private, *_ = seed(tmp_path)
    output = private / 'package'
    manifest = _base_manifest(output)
    original = source.read_bytes()
    with project_candidate_runtime(store, private):
        manifest['raw_archive'] = {'path': str(project / 'absent.csv')}
        assert _artifact_by_id(build_output_package_contract(output, manifest=manifest))['raw_archive']['exists'] is False
        alias = private / 'alias.csv'
        alias.symlink_to(private / source.name)
        try:
            manifest['raw_archive'] = {'path': str(project / alias.name)}
            with pytest.raises(ProjectConflict, match='cannot traverse aliases'):
                build_output_package_contract(output, manifest=manifest)
        finally:
            alias.unlink()
        manifest['raw_archive'] = {'path': str(source)}
        (private / source.name).write_bytes(b'changed protected source')
        try:
            with pytest.raises(ProjectConflict, match='exact requested bytes'):
                build_output_package_contract(output, manifest=manifest)
        finally:
            (private / source.name).write_bytes(original)
    assert source.read_bytes() == original and store.snapshot() == snapshot


def test_json_contract_reads_selected_members_and_propagates_each_permission_boundary(tmp_path, monkeypatch):
    project, source, store, snapshot, private, *_ = seed(tmp_path)
    path = private / 'contract.json'
    kind = 'sciplot_publication_intent'
    _write_contract(path, kind=kind)
    with project_candidate_runtime(store, private):
        assert _json_contract_matches(path, kind) and _json_contract_matches(project / path.name, kind)
        assert not _json_contract_matches(private / 'missing.json', kind)
        assert not _json_contract_matches(private, kind)
        for invalid in (b'{', b'\xff', b'{"kind":"other"}'):
            path.write_bytes(invalid)
            assert _json_contract_matches(path, kind) is False
        _write_contract(path, kind=kind)
        resolver = selected_source_resolver()
        assert resolver is not None
        real_path_methods = Path.stat, Path.lstat, Path.read_text
        real_resolve_source = artifacts_owner.resolve_source_path
        assert package_owner.resolve_source_path is real_resolve_source
        for attribute in ('resolve_path', 'stat', 'read_text'):
            refusal = PermissionError('generated ' + attribute + ' refusal')
            original = getattr(resolver if attribute == 'resolve_path' else Path, attribute)

            def deny_selected(actual, *args, _refusal=refusal, _original=original, **kwargs):
                if Path(actual) == path:
                    raise _refusal
                return _original(actual, *args, **kwargs)

            class RefusingSelectedPath(type(path)):
                """Fault only the path returned to the package owner."""

            def invoke_selected(owner, operation, *arguments, _attribute=attribute,
                                _deny=deny_selected, _selected_path=RefusingSelectedPath):
                with monkeypatch.context() as patch:
                    if _attribute == 'resolve_path':
                        patch.setattr(resolver, _attribute, _deny)
                    else:
                        patch.setattr(_selected_path, _attribute, _deny)
                        original_resolve = owner.resolve_source_path

                        def selected_io(actual, *args, **kwargs):
                            selected = original_resolve(actual, *args, **kwargs)
                            return _selected_path(selected) if selected == path else selected

                        # Admit the real source first; only this owner's returned
                        # Path has faulty IO. Global Path methods also serve the
                        # input guard and must remain real through its FD checks.
                        patch.setattr(owner, 'resolve_source_path', selected_io)
                    return operation(*arguments)

            with pytest.raises(PermissionError) as error:
                invoke_selected(artifacts_owner, _json_contract_matches, path, kind)
            assert error.value is refusal
            if attribute == 'read_text':
                assert invoke_selected(package_owner, _source_exists, path) is True
            else:
                with pytest.raises(PermissionError) as error:
                    invoke_selected(package_owner, _source_exists, path)
                assert error.value is refusal
            assert (Path.stat, Path.lstat, Path.read_text) == real_path_methods
            assert artifacts_owner.resolve_source_path is real_resolve_source
            assert package_owner.resolve_source_path is real_resolve_source
    assert source.read_bytes() == (private / source.name).read_bytes() and store.snapshot() == snapshot


def test_package_readiness_requires_files_but_accepts_a_raw_archive_directory(tmp_path):
    output = tmp_path / "package"
    manifest = _base_manifest(output)
    raw = output / "raw"
    raw.mkdir()
    (raw / "measurements.csv").write_text("Time,Stress\n1,2\n")
    manifest["raw_archive"] = {"path": str(raw)}

    complete = build_output_package_contract(output, manifest=manifest)
    assert complete["complete"]
    assert _artifact_by_id(complete)["raw_archive"]["exists"]

    artifacts = {
        "review_html": output / "review.html",
        "pdf": Path(manifest["figures"][0]),
        "tiff_300": Path(manifest["figures"][1]),
    }
    for artifact in artifacts.values():
        artifact.unlink()
        artifact.mkdir()
    checked = verify_output_package_contract(complete, output_dir=output, manifest=manifest)

    assert not checked["passed"]
    assert not checked["expected"]["complete"]
    observed = _artifact_by_id(checked["expected"])
    assert observed["raw_archive"]["exists"]
    assert not any(observed[key]["exists"] for key in artifacts)
