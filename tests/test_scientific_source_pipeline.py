from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

import sciplot_core.figure_plan.source_binding as source_binding_hashes
from sciplot_core import workflow
from sciplot_core._paths import resolve_fixture_path
from sciplot_core.figure_plan import CartesianMetricBinding, FigurePlanResolutionError
from sciplot_core.materials_rules import get_rule
from sciplot_core.readiness.rule_contract import rule_contract_hashes
from sciplot_core.semantic import prepare_semantic_source
from sciplot_core.semantic_sources.rheology_sweep_domain import (
    ResolvedRheologySweepDomain,
)
from sciplot_core.semantic_sources.scientific_source import (
    ResolvedScientificSource,
    ScientificSourceResolutionError,
    resolve_scientific_source,
)
from sciplot_core.studio import prepare_studio_document
from sciplot_core.studio_core.publish_sources import (
    StudioRunSources,
    verify_studio_run_source_binding,
)
from sciplot_core.study_model import (
    STUDY_MODEL_KIND,
    STUDY_MODEL_VERSION,
    experiment_recommendation_payload,
)
from sciplot_core.workflow import request_rendering
from sciplot_core.workflow.scientific_source_resolution import (
    bind_workflow_semantic_render_options,
)
from sciplot_core.workflow.request_rendering import RequestRenderResult
from sciplot_core.workflow.route_intent import resolve_workflow_route_intent
from sciplot_core.workflow.source_binding import (
    verify_workflow_figure_plan_source_binding,
)


def _write_source(path: Path) -> None:
    path.write_text(
        "Time,Shear Stress\ns,Pa\nsample A,sample A\n0.13,10\n0.29,8\n0.47,6\n",
        encoding="utf-8",
    )


def test_workflow_rule_render_contract_overrides_only_nonexplicit_defaults() -> None:
    request = {
        "render_options": {
            "size": "60x55",
            "style_preset": "nature",
            "y_label_override": "User label",
        },
        "explicit_render_option_keys": [],
    }
    semantic = {
        "render_options": {
            "size": "120x55",
            "yscale": "log",
            "line_alpha": 0.8,
            "legend_edge_padding_mm": 1.0,
        },
        "template": "curve",
        "axis_plan": {
            "x": {"display_label": "Source x"},
            "y": {"display_label": "Source y"},
        },
    }
    plan = SimpleNamespace(selection_policy="registered_single_curve")

    inherited = bind_workflow_semantic_render_options(
        request=request,
        semantic=semantic,
        figure_plan=plan,
    )
    assert inherited["render_options"] == {
        "size": "120x55",
        "style_preset": "nature",
        "yscale": "log",
        "x_label_override": "Source x",
        "y_label_override": "Source y",
    }

    explicit_request = {
        **request,
        "explicit_render_option_keys": ["size", "y_label_override"],
    }
    explicit = bind_workflow_semantic_render_options(
        request=explicit_request,
        semantic=semantic,
        figure_plan=plan,
    )
    assert explicit["render_options"]["size"] == "60x55"
    assert explicit["render_options"]["y_label_override"] == "User label"
    assert explicit["render_options"]["x_label_override"] == "Source x"


def test_workflow_replay_drops_old_hard_style_options_but_keeps_editable_intent() -> None:
    bound = bind_workflow_semantic_render_options(
        request={"render_options": {"font_size_pt": 7.0, "line_width_pt": 1.2, "y_label_override": "Saved label"},
                 "explicit_render_option_keys": ["font_size_pt", "y_label_override"]},
        semantic={"template": "point_line", "render_options": {"yscale": "log", "y_label_override": "Rule default"}},
        figure_plan=None,
    )
    assert bound["render_options"] == {"yscale": "log", "y_label_override": "Saved label"}
    assert bound["explicit_render_option_keys"] == ["y_label_override"]


def test_workflow_single_curve_labels_come_from_the_resolved_source() -> None:
    transform = SimpleNamespace(
        contract=SimpleNamespace(
            output={
                "x_label": "Wavenumber",
                "x_unit": "cm^-1",
                "y_label": "Transmittance",
                "y_unit": "%",
            }
        )
    )
    resolved_source = SimpleNamespace(transform=transform)

    bound = bind_workflow_semantic_render_options(
        request={"render_options": {}, "explicit_render_option_keys": []},
        semantic={
            "template": "stacked_curve",
            "axis_plan": {
                "x": {"display_label": "Static x"},
                "y": {"display_label": "Spectral response"},
            },
        },
        figure_plan=SimpleNamespace(selection_policy="registered_single_curve"),
        resolved_scientific_source=resolved_source,
    )

    assert bound["render_options"]["x_label_override"] == "Wavenumber (cm⁻¹)"
    assert bound["render_options"]["y_label_override"] == "Transmittance (%)"


def test_legacy_workflow_preserves_explicit_provenance_before_family_defaults_merge() -> None:
    from sciplot_core.studio_core.figure_requests import _rheology_frequency_figure_request

    for options, expected_scale in (({}, "linear"), ({"yscale": "log"}, "log")):
        bound = bind_workflow_semantic_render_options(
            request={"rule_id": "rheology_frequency_sweep", "render_options": options},
            semantic={"template": "point_line", "render_options": {
                "yscale": "log", "xscale": "log", "y_tick_format": "%Ve"}},
            figure_plan=None,
        )
        assert bound["explicit_render_option_keys"] == sorted(options)
        metric = _rheology_frequency_figure_request(bound, {
            "x_metric": "angular_frequency", "y_metric": "loss_factor", "default_template": "point_line"})
        assert metric["render_options"]["yscale"] == expected_scale


def test_workflow_render_contract_ignores_non_object_option_payloads() -> None:
    bound = bind_workflow_semantic_render_options(
        request={"render_options": ["size", "60x55"]},
        semantic={
            "template": "curve",
            "render_options": "not-an-object",
            "axis_plan": {
                "x": ["display_label", "Not an axis object"],
                "y": "not-an-axis-object",
            },
        },
        figure_plan=SimpleNamespace(selection_policy="registered_single_curve"),
    )

    assert bound["render_options"] == {}


def test_semantic_render_ignores_non_object_rule_and_replicate_payloads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.csv"
    source.write_text("x,y\n0,1\n", encoding="utf-8")
    request: dict[str, object] = {}
    captured: dict[str, object] = {}

    def fake_prepare(_source: Path, **kwargs: object) -> dict[str, object]:
        captured["replicate_mode"] = kwargs["replicate_mode"]
        return {
            "source": source,
            "processed": False,
            "processed_source": None,
            "transform_steps": [],
        }

    def fake_render(_source: Path, **kwargs: object) -> dict[str, object]:
        captured["options"] = kwargs["options"]
        return {"kind": "render_sentinel"}

    monkeypatch.setattr(request_rendering, "prepare_semantic_source", fake_prepare)
    monkeypatch.setattr(request_rendering, "_render_with_auto_split", fake_render)
    monkeypatch.setattr(
        request_rendering,
        "compute_analysis_metrics",
        lambda **_kwargs: {},
    )
    monkeypatch.setattr(request_rendering, "_write_auto_report", lambda *_a, **_k: None)

    request_rendering.execute_request_render(
        request=request,
        route_intent=resolve_workflow_route_intent(request),
        semantic={
            "semantic_family": "test_family",
            "template": "curve",
            "render_options": "not-an-object",
        },
        study_model={"replicate_policy": ["mode", "individual"]},
        input_path=source,
        output_dir=tmp_path / "output",
        base_dir=tmp_path,
        transform_steps=[],
    )

    assert captured == {"replicate_mode": None, "options": {}}


def _frequency_study_model() -> dict[str, object]:
    recommendation = experiment_recommendation_payload(
        rule_id="rheology_frequency_sweep"
    )
    return {
        "kind": STUDY_MODEL_KIND,
        "version": STUDY_MODEL_VERSION,
        "figure_queue": [
            {**figure, "order": order, "status": "planned"}
            for order, figure in enumerate(
                recommendation["figure_queue"],
                start=1,
            )
        ],
    }


def _write_frequency_source(path: Path) -> None:
    path.write_text(
        "Angular Frequency,Storage Modulus,Loss Modulus\n"
        "rad/s,Pa,Pa\n"
        "1,100,80\n"
        "10,90,70\n",
        encoding="utf-8",
    )


def _paired_source_binding_snapshot(
    tmp_path: Path,
    *,
    rule_id: str = "tga_curve",
) -> tuple[Path, Path, ResolvedScientificSource]:
    rule = get_rule(rule_id)
    fixture = resolve_fixture_path(str(rule.fixture_path or ""))
    live_source = tmp_path / fixture.name
    archive_source = tmp_path / "archive" / fixture.name
    archive_source.parent.mkdir()
    live_source.write_bytes(fixture.read_bytes())
    archive_source.write_bytes(fixture.read_bytes())
    resolved = resolve_scientific_source(
        live_source,
        rule_id=rule.rule_id,
        request={},
        template=rule.template,
    )
    assert resolved is not None
    assert resolved.figure_plan is not None
    return live_source, archive_source, resolved


def _spy_source_tree_hashes(
    monkeypatch: pytest.MonkeyPatch,
) -> list[Path]:
    calls: list[Path] = []
    original = source_binding_hashes.source_tree_sha256

    def counted(source: Path | None) -> str | None:
        assert source is not None
        calls.append(source.expanduser().resolve())
        return original(source)

    monkeypatch.setattr(source_binding_hashes, "source_tree_sha256", counted)
    return calls


@pytest.mark.parametrize("rule_id", ("tga_curve", "dsc_curve"))
def test_workflow_source_binding_hashes_only_archive_for_paired_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rule_id: str,
) -> None:
    live_source, archive_source, resolved = _paired_source_binding_snapshot(
        tmp_path,
        rule_id=rule_id,
    )
    hash_calls = _spy_source_tree_hashes(monkeypatch)

    verify_workflow_figure_plan_source_binding(
        resolved.figure_plan,
        input_path=live_source,
        raw_archive={"path": str(archive_source)},
        resolved_scientific_source=resolved,
    )

    assert hash_calls == [archive_source.resolve()]


def test_studio_dsc_source_binding_uses_the_shared_source_tree_hash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_source, archive_source, resolved = _paired_source_binding_snapshot(
        tmp_path,
        rule_id="dsc_curve",
    )
    assert resolved.figure_plan is not None
    sources = StudioRunSources(
        input_path=live_source,
        raw_archive={"path": str(archive_source)},
        existing_transform_ledger=None,
        snapshot_sources=[],
        snapshot_source=None,
        processed_source=None,
        semantic={},
        metric_source=None,
        analysis_metrics=[],
    )
    hash_calls = _spy_source_tree_hashes(monkeypatch)

    verify_studio_run_source_binding(resolved.figure_plan, sources)

    assert hash_calls == [live_source.resolve(), archive_source.resolve()]


def test_workflow_source_binding_without_snapshot_hashes_live_and_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_source, archive_source, resolved = _paired_source_binding_snapshot(tmp_path)
    hash_calls = _spy_source_tree_hashes(monkeypatch)

    verify_workflow_figure_plan_source_binding(
        resolved.figure_plan,
        input_path=live_source,
        raw_archive={"path": str(archive_source)},
    )

    assert hash_calls == [live_source.resolve(), archive_source.resolve()]


def test_workflow_source_binding_rejects_drifted_archive_for_paired_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_source, archive_source, resolved = _paired_source_binding_snapshot(tmp_path)
    archive_source.write_text("archive drift\n", encoding="utf-8")
    hash_calls = _spy_source_tree_hashes(monkeypatch)

    with pytest.raises(RuntimeError, match="Workflow source changed"):
        verify_workflow_figure_plan_source_binding(
            resolved.figure_plan,
            input_path=live_source,
            raw_archive={"path": str(archive_source)},
            resolved_scientific_source=resolved,
        )

    assert hash_calls == [archive_source.resolve()]


def test_scientific_source_resolution_uses_the_rule_adapter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sciplot_core.semantic_sources.scientific_source as source_resolution

    rule = get_rule("rheology_stress_relaxation")
    missing_source = tmp_path / "source-does-not-need-to-exist.csv"
    assert (
        source_resolution.resolve_scientific_source(
            missing_source,
            rule_id=None,
            request={},
            template=rule.template,
        )
        is None
    )
    assert (
        source_resolution.resolve_scientific_source(
            missing_source,
            rule_id="not_a_registered_rule",
            request={},
            template=rule.template,
        )
        is None
    )
    monkeypatch.setattr(
        source_resolution,
        "get_rule",
        lambda _rule_id: replace(rule, fixture_status="pending"),
    )
    assert (
        source_resolution.resolve_scientific_source(
            missing_source,
            rule_id=rule.rule_id,
            request={},
            template=rule.template,
        )
        is None
    )
    monkeypatch.setattr(
        source_resolution,
        "get_rule",
        lambda _rule_id: replace(
            rule,
            scientific_source_adapter=None,
            figure_plan_adapter=None,
        ),
    )
    assert (
        source_resolution.resolve_scientific_source(
            missing_source,
            rule_id=rule.rule_id,
            request={},
            template=rule.template,
        )
        is None
    )


def test_scientific_source_adapter_is_internal_execution_metadata() -> None:
    original = get_rule("rheology_temperature_sweep")
    rerouted = replace(original, scientific_source_adapter=None)

    assert rerouted.to_payload() == original.to_payload()
    assert rule_contract_hashes(rerouted) == rule_contract_hashes(original)


def test_stress_source_binds_one_transform_to_one_source_hashed_plan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "relaxation.csv"
    _write_source(source)
    rule = get_rule("rheology_stress_relaxation")
    import sciplot_core.semantic_sources.stress_relaxation_transform as transform

    original = transform.resolve_stress_relaxation_transform
    calls: list[Path] = []
    snapshots: list[object] = []

    def counted(source_path: Path, *, series_order: object = None):
        calls.append(source_path.expanduser().resolve())
        snapshot = original(source_path, series_order=series_order)
        snapshots.append(snapshot)
        return snapshot

    monkeypatch.setattr(transform, "resolve_stress_relaxation_transform", counted)

    resolved = resolve_scientific_source(
        source,
        rule_id=rule.rule_id,
        request={},
        template=rule.template,
    )

    assert resolved is not None
    assert resolved.transform is snapshots[0]
    assert calls == [source.resolve()]
    assert resolved.source_sha256 is not None
    plan = resolved.figure_plan
    assert plan is not None
    assert plan.source_sha256 == resolved.source_sha256
    assert plan.selection_policy == "registered_single_curve"
    assert len(plan.tasks) == 1
    task = plan.tasks[0]
    output = resolved.transform.contract.output
    binding = CartesianMetricBinding(
        x_metric=str(output["x_metric"]),
        y_metric=str(output["y_metric"]),
    )
    sample_order = tuple(series.sample for series in resolved.transform.series)
    expected_stem = "rheology_stress_relaxation_normalized_stress_vs_time"
    assert binding == CartesianMetricBinding(
        x_metric="time",
        y_metric="normalized_stress",
    )
    assert task.metric_binding == binding
    assert task.sample_order == sample_order
    assert task.artifact_stem == expected_stem
    assert task.document_stem == expected_stem
    assert plan.primary_figure_id == expected_stem


def test_scientific_source_adapters_keep_stable_error_reasons(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sciplot_core.figure_plan.dma_temperature_resolution as dma_resolution
    import sciplot_core.semantic_sources.stress_relaxation_transform as stress

    stress_source = tmp_path / "stress.csv"
    stress_source.write_text("source", encoding="utf-8")
    monkeypatch.setattr(
        stress,
        "resolve_stress_relaxation_transform",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("anchor missing")),
    )
    with pytest.raises(ScientificSourceResolutionError) as stress_error:
        resolve_scientific_source(
            stress_source,
            rule_id="rheology_stress_relaxation",
            request={},
            template="curve",
        )
    assert isinstance(stress_error.value, ValueError)
    assert stress_error.value.reason_code == "stress_relaxation_transform_invalid"
    assert str(stress_error.value) == "anchor missing"

    monkeypatch.setattr(
        dma_resolution,
        "resolve_dma_temperature_source",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            FigurePlanResolutionError(
                "dma_temperature_source_contract_invalid",
                "bad DMA source",
            )
        ),
    )
    with pytest.raises(ScientificSourceResolutionError) as dma_error:
        resolve_scientific_source(
            tmp_path / "dma.csv",
            rule_id="dma_temperature_sweep",
            request={},
            template="point_line",
        )
    assert isinstance(dma_error.value, ValueError)
    assert dma_error.value.reason_code == "dma_temperature_source_contract_invalid"
    assert str(dma_error.value) == "bad DMA source"


def test_studio_and_workflow_each_resolve_one_scientific_source_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "relaxation.csv"
    _write_source(source)
    import sciplot_core.semantic_sources.prepare_rheology as preparation
    import sciplot_core.semantic_sources.stress_relaxation_transform as transform

    original = transform.resolve_stress_relaxation_transform
    calls: list[Path] = []
    contracts: list[dict[str, object]] = []

    def counted(source_path: Path, *, series_order: object = None):
        calls.append(source_path.expanduser().resolve())
        snapshot = original(source_path, series_order=series_order)
        contracts.append(snapshot.contract.to_payload())
        return snapshot

    monkeypatch.setattr(transform, "resolve_stress_relaxation_transform", counted)
    monkeypatch.setattr(
        preparation,
        "resolve_stress_relaxation_transform",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("semantic preparation reparsed the source")
        ),
    )

    project_dir = tmp_path / "studio_project"
    project_dir.mkdir()
    studio_request = project_dir / "plot_request.json"
    studio_request.write_text(
        json.dumps(
            {
                "input": str(source),
                "rule_id": "rheology_stress_relaxation",
                "template": "curve",
                "explicit_template_selection": True,
                "explicit_render_option_keys": [],
            }
        ),
        encoding="utf-8",
    )

    prepared = prepare_studio_document(studio_request)

    assert Path(prepared["document"]).is_file()
    assert calls == [source.resolve()]
    persisted_request = json.loads(studio_request.read_text(encoding="utf-8"))
    studio_contract = next(
        step["parameters"]["scientific_transform"]
        for step in persisted_request["transform_ledger"]["steps"]
        if "scientific_transform" in step.get("parameters", {})
    )
    assert studio_contract == contracts[0]

    workflow_request = tmp_path / "workflow_request.json"
    workflow_request.write_text(
        json.dumps(
            {
                "recipe": "auto",
                "input": str(source),
                "output": str(tmp_path / "workflow_output"),
                "rule_id": "rheology_stress_relaxation",
                "exports": ["pdf", "tiff_300"],
            }
        ),
        encoding="utf-8",
    )

    manifest = workflow.run_request(workflow_request)

    assert calls == [source.resolve(), source.resolve()]
    runtime_contract = next(
        step["parameters"]["scientific_transform"]
        for step in manifest["transform_ledger"]["steps"]
        if "scientific_transform" in step.get("parameters", {})
    )
    assert runtime_contract == studio_contract
    assert runtime_contract == contracts[1]
    assert manifest["result"]["veusz_documents"]
    assert manifest["result"]["outputs"]


def test_rheology_temperature_snapshot_drives_plan_and_prepare_without_reparse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rule = get_rule("rheology_temperature_sweep")
    source = resolve_fixture_path(str(rule.fixture_path or ""))
    import sciplot_core.semantic as semantic_module
    import sciplot_core.semantic_sources.prepare_rheology as preparation
    import sciplot_core.semantic_sources.rheology_sweep_domain as domain_module

    original_reader = domain_module._read_rheology_temperature_comparison_samples
    reader_calls: list[Path] = []

    def counted_reader(source_path: Path):
        reader_calls.append(source_path.expanduser().resolve())
        return original_reader(source_path)

    monkeypatch.setattr(
        domain_module,
        "_read_rheology_temperature_comparison_samples",
        counted_reader,
    )
    resolved = resolve_scientific_source(
        source,
        rule_id=rule.rule_id,
        request={"replicate_mode": "mean"},
        template=rule.template,
    )
    assert resolved is not None
    assert resolved.figure_plan is not None
    assert resolved.transform is None
    domain = resolved.require_domain(ResolvedRheologySweepDomain)
    assert reader_calls == [source.resolve()]

    def no_reparse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("semantic preparation reparsed the temperature source")

    monkeypatch.setattr(
        preparation,
        "_read_rheology_temperature_comparison_samples",
        no_reparse,
    )
    monkeypatch.setattr(
        preparation,
        "read_rheology_sweep_samples",
        no_reparse,
    )
    monkeypatch.setattr(
        preparation,
        "_coalesce_replicate_sweep_samples",
        no_reparse,
    )
    monkeypatch.setattr(preparation, "_ordered_sweep_samples", no_reparse)
    monkeypatch.setattr(
        semantic_module,
        "source_tree_sha256",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("semantic preparation rehashed the resolved source")
        ),
    )

    prepared = prepare_semantic_source(
        source,
        output_dir=tmp_path / "prepared_temperature",
        semantic={"semantic_family": rule.rule_id, "rule_id": rule.rule_id},
        replicate_mode="mean",
        resolved_scientific_source=resolved,
    )

    expected_order = domain.facts.sample_order
    assert reader_calls == [source.resolve()]
    assert all(
        task.sample_order == expected_order for task in resolved.figure_plan.tasks
    )
    parameters = prepared["transform_steps"][0]["parameters"]
    assert tuple(parameters["output_sample_labels"]) == expected_order
    attestation = prepared["source_attestation"]
    assert attestation.source_tree_sha256_before == resolved.source_sha256
    assert attestation.source_tree_sha256_after == resolved.source_sha256


def test_rheology_temperature_scientific_source_rejects_byte_drift_during_parse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sciplot_core.semantic_sources.rheology_sweep_domain as domain_module

    source = tmp_path / "temperature.tsv"
    source.write_text(
        "Temperature\tStorage Modulus\tTan Delta\nC\tPa\t\n"
        "40\t1200\t0.25\n30\t1150\t0.27\n",
        encoding="utf-8",
    )
    original_reader = domain_module._read_rheology_temperature_comparison_samples

    def mutate_after_read(source_path: Path):
        samples = original_reader(source_path)
        with source_path.open("ab") as raw_file:
            raw_file.write(b"\n")
        return samples

    monkeypatch.setattr(
        domain_module, "_read_rheology_temperature_comparison_samples", mutate_after_read
    )

    with pytest.raises(ScientificSourceResolutionError) as exc_info:
        resolve_scientific_source(
            source, rule_id="rheology_temperature_sweep", request={}, template="point_line"
        )

    assert exc_info.value.reason_code == "temperature_source_changed_during_resolution"


def test_rheology_frequency_snapshot_drives_plan_and_prepare_without_reparse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "frequency"
    source.mkdir()
    raw = source / "sample_a.csv"
    _write_frequency_source(raw)
    (source / "derived.xlsx").write_bytes(b"not a parser-selected source")
    rule = get_rule("rheology_frequency_sweep")
    import sciplot_core.semantic_sources.prepare_rheology as preparation
    import sciplot_core.semantic_sources.rheology_sweep_domain as domain_module

    original_reader = domain_module._read_rheology_frequency_comparison_samples
    reader_calls: list[Path] = []

    def counted_reader(source_path: Path):
        reader_calls.append(source_path.expanduser().resolve())
        return original_reader(source_path)

    monkeypatch.setattr(
        domain_module,
        "_read_rheology_frequency_comparison_samples",
        counted_reader,
    )
    resolved = resolve_scientific_source(
        source,
        rule_id=rule.rule_id,
        request={},
        template=rule.template,
        study_model=_frequency_study_model(),
    )

    assert resolved is not None
    assert resolved.figure_plan is not None
    domain = resolved.require_domain(domain_module.ResolvedRheologySweepDomain)
    assert reader_calls == [source.resolve()]
    assert domain.selected_sources == (raw.resolve(),)
    assert all(
        task.sample_order == domain.facts.sample_order
        for task in resolved.figure_plan.tasks
    )

    def no_reparse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("semantic preparation reparsed the frequency source")

    monkeypatch.setattr(
        preparation,
        "_read_rheology_frequency_comparison_samples",
        no_reparse,
    )
    monkeypatch.setattr(
        preparation,
        "read_rheology_sweep_samples",
        no_reparse,
    )
    monkeypatch.setattr(
        preparation,
        "_coalesce_replicate_sweep_samples",
        no_reparse,
    )
    monkeypatch.setattr(preparation, "_ordered_sweep_samples", no_reparse)

    prepared = prepare_semantic_source(
        source,
        output_dir=tmp_path / "prepared_frequency",
        semantic={
            "semantic_family": rule.semantic_family,
            "rule_id": rule.rule_id,
        },
        resolved_scientific_source=resolved,
    )

    assert reader_calls == [source.resolve()]
    parameters = prepared["transform_steps"][0]["parameters"]
    assert tuple(parameters["output_sample_labels"]) == domain.facts.sample_order
    processed = Path(str(prepared["processed_source"]))
    workbook = load_workbook(processed, read_only=True)
    headers = tuple(cell.value for cell in next(workbook.active.iter_rows()))
    workbook.close()
    assert "Complex Modulus" in headers


def test_scientific_direct_route_uses_semantic_materialization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    render_request = {
        "template": "curve",
        "rule_id": "rheology_stress_relaxation",
    }
    source = tmp_path / "relaxation.csv"
    _write_source(source)
    resolved = resolve_scientific_source(
        source,
        rule_id="rheology_stress_relaxation",
        request=render_request,
        template="curve",
    )
    assert resolved is not None
    route = resolve_workflow_route_intent(render_request)
    sentinel = RequestRenderResult(
        route_intent=route,
        final_recipe=render_request.get("recipe"),
        result={"kind": "semantic_sentinel"},
        plotted_data_source=source,
    )
    received: list[tuple[object, object]] = []

    def fake_semantic(**kwargs: object) -> RequestRenderResult:
        received.append(
            (
                kwargs["resolved_scientific_source"],
                kwargs["selected_figure_plan"],
            )
        )
        return sentinel

    monkeypatch.setattr(
        request_rendering,
        "_render_semantic_plan_request",
        fake_semantic,
    )
    monkeypatch.setattr(
        request_rendering,
        "run_recipe",
        lambda *_args, **_kwargs: pytest.fail(
            "scientific request bypassed semantic materialization"
        ),
    )

    rendered = request_rendering.execute_request_render(
        request=render_request,
        route_intent=route,
        semantic={
            "rule_id": "rheology_stress_relaxation",
            "semantic_family": "rheology_stress_relaxation",
            "template": "curve",
        },
        study_model={},
        input_path=source,
        output_dir=tmp_path / "output",
        base_dir=tmp_path,
        transform_steps=[],
        resolved_scientific_source=resolved,
        _resolved_figure_plan=resolved.figure_plan,
    )

    assert rendered is sentinel
    assert len(received) == 1
    assert received[0][0] is resolved
    assert received[0][1] is resolved.figure_plan


def test_scientific_named_recipe_with_plan_fails_before_materialization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "relaxation.csv"
    _write_source(source)
    request = {
        "recipe": "stress_relaxation",
        "rule_id": "rheology_stress_relaxation",
    }
    resolved = resolve_scientific_source(
        source,
        rule_id="rheology_stress_relaxation",
        request=request,
        template="curve",
    )
    assert resolved is not None
    assert resolved.figure_plan is not None
    route = resolve_workflow_route_intent(request)
    unexpected_calls: list[str] = []

    def unexpected(route_name: str) -> None:
        unexpected_calls.append(route_name)
        pytest.fail(f"unsupported named FigurePlan reached {route_name}")

    monkeypatch.setattr(
        request_rendering,
        "_render_semantic_plan_request",
        lambda **_kwargs: unexpected("semantic preparation"),
    )
    monkeypatch.setattr(
        request_rendering,
        "_render_legacy_recipe_request",
        lambda **_kwargs: unexpected("legacy recipe execution"),
    )
    transform_steps: list[dict[str, object]] = []
    output_dir = tmp_path / "must_not_exist"

    with pytest.raises(
        ValueError,
        match="workflow_recipe_figure_plan_unsupported",
    ):
        request_rendering.execute_request_render(
            request=request,
            route_intent=route,
            semantic={
                "rule_id": "rheology_stress_relaxation",
                "semantic_family": "rheology_stress_relaxation",
                "template": "curve",
            },
            study_model={},
            input_path=source,
            output_dir=output_dir,
            base_dir=tmp_path,
            transform_steps=transform_steps,
            resolved_scientific_source=resolved,
            _resolved_figure_plan=resolved.figure_plan,
        )

    assert unexpected_calls == []
    assert transform_steps == []
    assert not output_dir.exists()


def _measured_strain_source(path, *, strain_unit="%", sign=1, values=None, response=None):
    import csv

    from sciplot_core.semantic_contract_probe import _stress_interval_rows

    observations = [0, 0.25, 0.6, 0.9, 1, 1, 1, 1, 1] if values is None else values
    factor = sign * (0.01 if strain_unit == "fraction" else 1)
    source_rows = _stress_interval_rows(strain=[value * factor for value in observations],
                                       response=response if response is not None else [1000, 800, 600, 400, 100, 80, 60, 40, 25])
    source_rows[6][3] = f"[{strain_unit}]"
    with path.open("w", newline="") as handle:
        csv.writer(handle).writerows(source_rows)
    return path


def _first_target(*, unit="%", target=1, interval=1):
    return {"mode": "first_reaches_strain", "target": target, "unit": unit, "interval": interval}


def test_explicit_stress_uses_measured_target_row_in_original_declared_units(tmp_path):
    from sciplot_core.semantic_sources.stress_relaxation_transform import resolve_stress_relaxation_transform

    percent = _measured_strain_source(tmp_path / "percent.csv")
    fraction = _measured_strain_source(tmp_path / "fraction.csv", strain_unit="fraction", sign=-1)
    before = [path.read_bytes() for path in (percent, fraction)]
    measured = resolve_stress_relaxation_transform(percent, xscale="linear", normalization=_first_target(unit="fraction", target=.01))
    signed = resolve_stress_relaxation_transform(fraction, xscale="linear", normalization=_first_target(target=-1))
    default = resolve_stress_relaxation_transform(percent, xscale="linear")
    s, negative, old = measured.series[0], signed.series[0], default.series[0]
    assert [path.read_bytes() for path in (percent, fraction)] == before
    assert s.points == negative.points == ((5, 1), (6, .8), (7, .6), (8, .4), (9, .25))
    assert old.points[:2] == ((1, 1), (2, .8)) and old.diagnostics["normalization_baseline_value"] == 1000
    for item, strain, unit in ((s, 1, "%"), (negative, -0.01, "fraction")):
        evidence = item.relaxation_measurement
        assert evidence.origin_s == 5 and evidence.time_reference == "first_measured_strain_target"
        assert evidence.anchor_index == 0 and evidence.display_indices == (0, 1, 2, 3, 4)
        points = evidence.points
        assert [point.row_index for point in points] == [11, 12, 13, 14, 15]
        assert [point.adjacent_to_previous for point in points] == [False, True, True, True, True]
        assert points[0].source_stress == 100 and points[0].source_strain == strain
        assert item.diagnostics["source_control_unit"] == unit
        assert item.diagnostics["source_x_column_index"] == 2 and item.diagnostics["source_y_column_index"] == 4
    anchor = measured.contract.to_payload()["anchor"]["selections"][0]
    assert anchor["source_row_index"] == 11 and anchor["response_value"] == 100
    assert anchor["selector"] == "first_measured_strain_target_response"


def test_stress_explicit_target_refuses_unobserved_anchor_and_marks_post_anchor_gaps(tmp_path):
    from sciplot_core.semantic_sources.stress_relaxation_transform import resolve_stress_relaxation_transform

    source = _measured_strain_source(tmp_path / "synthetic.csv")
    cases = [
        (source, _first_target(interval=2), "declared interval"),
        (source, _first_target(target=2), "not reached"),
        (_measured_strain_source(tmp_path / "started-over.csv", values=[1.2] * 9), _first_target(), "starts beyond"),
        (_measured_strain_source(tmp_path / "missing-stress.csv",
                                 response=[1000, 800, 600, 400, None, 80, 60, 40, 25]), _first_target(), "matching stress"),
        (_measured_strain_source(tmp_path / "zero-stress.csv",
                                 response=[1000, 800, 600, 400, 0, 80, 60, 40, 25]), _first_target(), "stress is zero"),
    ]
    for original, protocol, reason in cases:
        with pytest.raises(ValueError, match=reason):
            resolve_stress_relaxation_transform(original, xscale="linear", normalization=protocol)
    post_start = _measured_strain_source(tmp_path / "later-gap.csv",
                                         response=[1000, 800, 600, 400, 100, 80, None, 40, 25])
    series = resolve_stress_relaxation_transform(post_start, xscale="linear", normalization=_first_target()).series[0]
    assert [(point.row_index, point.adjacent_to_previous) for point in series.relaxation_measurement.points] == [
        (11, False), (12, True), (14, False), (15, True)]


def test_paired_stress_pre_display_measurement_keeps_exact_zero_and_pair_selection(tmp_path):
    from sciplot_core.semantic_sources.stress_relaxation_transform import resolve_stress_relaxation_transform

    source = tmp_path / "paired.csv"
    source.write_text("Alpha|t_s,Alpha|sigma_over_sigma0,Beta|t_s,Beta|sigma_over_sigma0\n"
                      "0,1,0,1\n1,.51,1,.31\n2,.4,2,.2\n3,.3,3,.15\n4,.2,,\n")
    logarithmic = resolve_stress_relaxation_transform(source, xscale="log", sample_indices=[1, 0])
    linear = resolve_stress_relaxation_transform(source, xscale="linear", sample_indices=[1, 0])
    assert [s.sample for s in logarithmic.series] == ["Beta", "Alpha"]
    for log, lin in zip(logarithmic.series, linear.series, strict=True):
        actual, unprojected = log.relaxation_measurement, lin.relaxation_measurement
        assert actual.points == unprojected.points and actual.time_reference == "supplied_clock_zero"
        assert actual.origin_s == 0 and actual.anchor_index is None
        assert actual.points[0].row_index == 1 and actual.points[0].time_s == 0
        assert actual.display_indices == tuple(range(1, len(unprojected.points)))
        assert log.points == lin.points[1:] and len(lin.points) == len(unprojected.points)
    with pytest.raises(ValueError, match="cannot take a new strain baseline"):
        resolve_stress_relaxation_transform(source, xscale="linear", normalization=_first_target())


@pytest.mark.comprehensive
def test_explicit_stress_public_task_freezes_measured_anchor_and_native_pdf(tmp_path, capfd):
    import csv
    from hashlib import sha256
    import pymupdf

    from sciplot_core.cli import main

    source = _measured_strain_source(tmp_path / "instrument.csv")
    before = sha256(source.read_bytes()).hexdigest()
    protocol = _first_target()
    request = tmp_path / "command.json"
    request.write_text(json.dumps({"version": 1, "action": "create", "source": str(source),
                                   "rule_id": "rheology_stress_relaxation", "xscale": "linear",
                                   "normalization": protocol, "out": str(tmp_path / "published")}))
    status = main(["task", "start", "--request", str(request), "--task-dir", str(tmp_path / "task"), "--json"])
    receipt = capfd.readouterr()
    assert status == 0, receipt.out + receipt.err
    result = json.loads(receipt.out)
    assert result["status"] == "complete"
    assert sha256(source.read_bytes()).hexdigest() == before
    raw_plan = json.loads((tmp_path / "task" / "plan.json").read_text())
    assert raw_plan["source_options"]["normalization"] == protocol
    published = result["next_step"]["publication"]
    pdf = next(item for item in published["figures"][0]["exports"] if item["format"] == "pdf")
    with pymupdf.open(pdf["path"]) as document:
        page = document[0]
        assert len(page.get_drawings()) >= 8 and "Time (s)" in page.get_text() and not page.get_images()
    projected = Path(published["manifest"]).parent / "studio" / "processed" / "instrument_stress_relaxation_curve.csv"
    with projected.open() as handle:
        values = list(csv.reader(handle))
    assert tuple(map(float, values[3][:2])) == (5.0, 1.0)
    assert tuple(map(float, values[-1][:2])) == (9.0, .25)
