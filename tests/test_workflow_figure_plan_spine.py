from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

import sciplot_core.workflow.auto_split as auto_split
import sciplot_core.workflow.rheology_bundle as rheology_bundle
import sciplot_core.workflow.rheology_task_plan as rheology_task_plan
import sciplot_core.workflow.rheology_task_sources as rheology_task_sources
import sciplot_core.workflow.request_rendering as request_rendering
import sciplot_core.workflow.request_run as request_run
from sciplot_core.figure_plan.frequency_resolution import resolve_frequency_plan
from sciplot_core.figure_plan.plan import resolved_figure_plan_from_payload
from sciplot_core.terminal_request import project_terminal_render_request


def _frequency_source(path: Path) -> None:
    pd.DataFrame(
        [
            ["Angular Frequency", "Storage Modulus"],
            ["Sample A", "Sample A"],
            ["rad/s", "Pa"],
            [1.0, 100.0],
            [10.0, 120.0],
        ]
    ).to_excel(path, header=False, index=False)


def _multi_metric_frequency_source(path: Path) -> None:
    pd.DataFrame(
        [
            ["Angular Frequency", "Storage Modulus", "Loss Modulus"],
            ["Sample A", "Sample A", "Sample A"],
            ["rad/s", "Pa", "Pa"],
            [1.0, 100.0, 80.0],
            [10.0, 120.0, 90.0],
        ]
    ).to_excel(path, header=False, index=False)


@pytest.mark.parametrize("explicit", [False, True])
def test_frequency_workflow_uses_production_metric_axes_without_private_defaults(tmp_path, explicit):
    from sciplot_core.materials_rules import get_rule, semantic_payload_from_rule

    source = tmp_path / "frequency.xlsx"
    pd.DataFrame([
        ["Angular Frequency", "Storage Modulus", "Loss Modulus", "Loss Factor", "Complex Viscosity"],
        ["Sample A"] * 5,
        ["rad/s", "Pa", "Pa", "1", "mPa·s"],
        [0.1, 100.0, 80.0, 0.8, 128000.0],
        [100.0, 120.0, 90.0, 0.75, 15000.0],
    ]).to_excel(source, header=False, index=False)
    plan = resolve_frequency_plan(study_model={}, input_path=source, request={})
    assert plan is not None
    options = semantic_payload_from_rule(get_rule("rheology_frequency_sweep"), confidence=100.0)["render_options"]
    overrides = {"yscale": "log", "y_ticks": [0.1, 1.0, 10.0], "y_max": 200000.0,
                 "legend_position": "lower_left"} if explicit else {}
    options.update(overrides)
    request = {"rule_id": "rheology_frequency_sweep", "template": "point_line",
               "render_options": options, "explicit_render_option_keys": list(overrides),
               "resolved_figure_plan": plan.to_payload()}
    rendered = {}

    def renderer(path, **kwargs):
        context = kwargs["request_context"]
        metric = context["y_metric"]
        rendered[metric] = kwargs["options"]
        assert context["explicit_render_option_keys"] == list(overrides)
        assert context["resolved_figure_task"]["y_metric"] == metric
        target = kwargs["output_dir"] / "plot.pdf"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"renderer seam")
        return {"exports": [{"path": str(target), "format": "pdf"}],
                "outputs": [str(target)], "qa_reports": [], "veusz_documents": [],
                "veusz_specs": [], "terminal_render_requests": [project_terminal_render_request(
                    template=kwargs["template"], render_options=kwargs["options"], request_context=context)]}

    result = rheology_bundle._render_veusz_sweep_bundle(
        source, output_dir=tmp_path / "out", options=options, export_formats=("pdf",),
        request=request, _resolved_figure_plan=plan, _renderer=renderer,
    )
    assert result is not None
    assert set(rendered) == {"storage_modulus", "loss_modulus", "loss_factor", "complex_viscosity"}
    for metric, values in rendered.items():
        assert values["size"] == "60x55"
        assert values["xscale"] == "log"
        if explicit:
            for key, value in overrides.items():
                assert values[key] == value
        else:
            assert "y_max" not in values
            assert "y_ticks" not in values
            assert values["legend_position"] == "auto"
            assert values["yscale"] == ("linear" if metric == "loss_factor" else "log")
    assert rendered["loss_factor"]["y_tick_format"] == ("%Ve" if explicit else "Auto")
    assert rendered["complex_viscosity"]["y_label_override"] == "|\\eta^{*}| (mPa·s)"


@pytest.mark.parametrize("rollback_fails", [False, True])
def test_frequency_publish_preserves_dangling_figures_link_on_rename_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rollback_fails: bool,
) -> None:
    source = tmp_path / "frequency.xlsx"
    _frequency_source(source)
    output = tmp_path / "out"
    output.mkdir()
    figures = output / "figures"
    link = Path("../removed_output")
    figures.symlink_to(link, target_is_directory=True)
    original_replace = Path.replace

    def replace(path, target):
        if target == figures:
            if path.name == "figures":
                raise OSError("install rename failed")
            if path.name == "previous_figures" and rollback_fails:
                raise OSError("rollback rename failed")
        return original_replace(path, target)

    monkeypatch.setattr(type(figures), "replace", replace)

    def renderer(_path, *, output_dir, **_kwargs):
        output_dir.mkdir(parents=True)
        target = output_dir / "plot.pdf"
        target.write_bytes(b"new generation")
        return {"exports": [{"path": str(target), "format": "pdf"}]}

    with pytest.raises(
        OSError, match="rollback rename failed" if rollback_fails else "install rename failed",
    ):
        rheology_bundle._render_veusz_sweep_bundle(
            source,
            output_dir=output,
            options={},
            export_formats=("pdf",),
            request={"rule_id": "rheology_frequency_sweep", "template": "point_line"},
            _renderer=renderer,
        )

    stages = list(output.glob(".sciplot-rheology-sweep-stage-*"))
    if rollback_fails:
        assert not figures.is_symlink()
        (stage,) = stages
        restored = stage / "previous_figures"
    else:
        assert not stages
        restored = figures
    assert restored.is_symlink() and restored.readlink() == link


def test_frequency_render_spine_reuses_one_typed_plan_and_parses_once_on_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "frequency.xlsx"
    _frequency_source(source)
    plan = resolve_frequency_plan(
        study_model={},
        input_path=source,
        request={},
    )
    assert plan is not None
    payload = plan.to_payload()
    request = {
        "rule_id": "rheology_frequency_sweep",
        "template": "point_line",
        "resolved_figure_plan": payload,
    }

    original_bundle = rheology_bundle._render_veusz_sweep_bundle
    original_source_builder = rheology_task_sources.build_rheology_task_sources
    original_selector = rheology_task_plan.selected_frequency_metric_keys
    spine_plans: list[object] = []
    terminal_tasks: list[dict[str, Any]] = []

    def selector_spy(
        available_metrics: list[str],
        *,
        request: dict[str, Any],
        _resolved_figure_plan: object = None,
    ) -> list[str]:
        assert _resolved_figure_plan is spine_plans[-1]
        return original_selector(
            available_metrics,
            request=request,
            _resolved_figure_plan=_resolved_figure_plan,
        )

    def source_builder_spy(source_path: Path, **kwargs: Any) -> Any:
        assert kwargs["_resolved_figure_plan"] is spine_plans[-1]
        return original_source_builder(source_path, **kwargs)

    def renderer_spy(source_path: Path, **kwargs: Any) -> dict[str, Any]:
        context = kwargs["request_context"]
        current_plan = spine_plans[-1]
        assert context["resolved_figure_task"] == current_plan.tasks[0].to_payload()
        terminal_tasks.append(context["resolved_figure_task"])
        render_dir = Path(kwargs["output_dir"])
        render_dir.mkdir(parents=True, exist_ok=True)
        exported = render_dir / f"{source_path.stem}.pdf"
        exported.write_bytes(b"typed figure plan spine")
        return {
            "exports": [{"path": str(exported), "format": "pdf"}],
            "outputs": [str(exported)],
            "qa_reports": [],
            "veusz_documents": [],
            "veusz_specs": [],
            "terminal_render_requests": [
                project_terminal_render_request(
                    template=kwargs["template"],
                    render_options=kwargs["options"],
                    request_context=context,
                )
            ],
        }

    def bundle_spy(input_path: Path, **kwargs: Any) -> dict[str, Any] | None:
        spine_plans.append(kwargs["_resolved_figure_plan"])
        return original_bundle(
            input_path,
            **kwargs,
            _source_builder=source_builder_spy,
            _renderer=renderer_spy,
        )

    monkeypatch.setattr(
        rheology_task_sources,
        "selected_frequency_metric_keys",
        selector_spy,
    )
    monkeypatch.setattr(auto_split, "_render_veusz_sweep_bundle", bundle_spy)

    parser_owners = (
        auto_split,
        rheology_bundle,
        rheology_task_sources,
        rheology_task_plan,
    )

    def reject_reparse(_value: object) -> None:
        raise AssertionError("typed Workflow plan was reparsed from request payload")

    for owner in parser_owners:
        monkeypatch.setattr(owner, "resolved_figure_plan_from_payload", reject_reparse)

    typed = auto_split._render_with_auto_split(
        source,
        template="point_line",
        output_dir=tmp_path / "typed",
        options={},
        export_formats=("pdf",),
        request=request,
        _resolved_figure_plan=plan,
    )

    assert spine_plans == [plan]
    assert spine_plans[0] is plan
    assert typed["multi_metric_bundle"]["figure_ids"] == list(
        plan.selected_figure_ids
    )

    parse_calls: list[object] = []

    def parse_once(value: object) -> Any:
        parse_calls.append(value)
        return resolved_figure_plan_from_payload(value)

    for owner in parser_owners:
        monkeypatch.setattr(owner, "resolved_figure_plan_from_payload", parse_once)

    fallback = auto_split._render_with_auto_split(
        source,
        template="point_line",
        output_dir=tmp_path / "fallback",
        options={},
        export_formats=("pdf",),
        request=request,
    )

    assert parse_calls == [payload]
    assert spine_plans[1] == plan
    assert fallback["multi_metric_bundle"]["figure_ids"] == list(
        plan.selected_figure_ids
    )
    assert terminal_tasks == [plan.tasks[0].to_payload()] * 2


def test_request_run_reuses_one_typed_plan_for_ordered_multi_task_render(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "frequency.xlsx"
    _multi_metric_frequency_source(source)
    plan = resolve_frequency_plan(
        study_model={},
        input_path=source,
        request={},
    )
    assert plan is not None
    assert [task.y_metric for task in plan.tasks] == [
        "storage_modulus",
        "loss_modulus",
        "complex_viscosity",
    ]

    output_dir = tmp_path / "output"
    request_path = tmp_path / "plot_request.json"
    request_path.write_text(
        json.dumps(
            {
                "recipe": "auto",
                "input": str(source),
                "output": str(output_dir),
                "rule_id": plan.rule_id,
                "template": "point_line",
                "exports": ["pdf"],
            }
        ),
        encoding="utf-8",
    )

    original_bundle = rheology_bundle._render_veusz_sweep_bundle
    original_source_builder = rheology_task_sources.build_rheology_task_sources
    original_selector = rheology_task_plan.selected_frequency_metric_keys
    resolver_plans: list[object] = []
    request_render_plans: list[object] = []
    bundle_plans: list[object] = []
    source_builder_plans: list[object] = []
    selector_plans: list[object] = []
    terminal_tasks: list[dict[str, Any]] = []
    published_results: list[dict[str, Any]] = []

    def resolve_source_spy(**_kwargs: Any) -> tuple[None, object]:
        resolver_plans.append(plan)
        return None, plan

    def prepare_spy(source_path: Path, **_kwargs: Any) -> dict[str, Any]:
        return {
            "source": str(source_path),
            "processed_source": None,
            "processed": False,
            "source_attestation": None,
            "transform_steps": [],
        }

    def execute_render_spy(**kwargs: Any) -> Any:
        request_render_plans.append(kwargs["_resolved_figure_plan"])
        return request_rendering.execute_request_render(**kwargs)

    def selector_spy(
        available_metrics: list[str],
        *,
        request: dict[str, Any],
        _resolved_figure_plan: object = None,
    ) -> list[str]:
        selector_plans.append(_resolved_figure_plan)
        return original_selector(
            available_metrics,
            request=request,
            _resolved_figure_plan=_resolved_figure_plan,
        )

    def source_builder_spy(source_path: Path, **kwargs: Any) -> Any:
        source_builder_plans.append(kwargs["_resolved_figure_plan"])
        return original_source_builder(source_path, **kwargs)

    def renderer_spy(source_path: Path, **kwargs: Any) -> dict[str, Any]:
        context = kwargs["request_context"]
        terminal_tasks.append(context["resolved_figure_task"])
        render_dir = Path(kwargs["output_dir"])
        render_dir.mkdir(parents=True, exist_ok=True)
        exported = render_dir / f"{source_path.stem}.pdf"
        exported.write_bytes(b"top-level typed figure plan spine")
        return {
            "exports": [{"path": str(exported), "format": "pdf"}],
            "outputs": [str(exported)],
            "qa_reports": [],
            "veusz_documents": [],
            "veusz_specs": [],
            "terminal_render_requests": [
                project_terminal_render_request(
                    template=kwargs["template"],
                    render_options=kwargs["options"],
                    request_context=context,
                )
            ],
        }

    def bundle_spy(input_path: Path, **kwargs: Any) -> dict[str, Any] | None:
        bundle_plans.append(kwargs["_resolved_figure_plan"])
        return original_bundle(
            input_path,
            **kwargs,
            _source_builder=source_builder_spy,
            _renderer=renderer_spy,
        )

    def publish_spy(**kwargs: Any) -> dict[str, Any]:
        rendered = kwargs["rendered"]
        assert rendered.selected_figure_plan is plan
        published_results.append(rendered.result)
        return {"result": rendered.result}

    def reject_reparse(_value: object) -> None:
        raise AssertionError("typed Workflow plan was reparsed from request payload")

    monkeypatch.setattr(
        request_run,
        "resolve_workflow_scientific_source",
        resolve_source_spy,
    )
    monkeypatch.setattr(request_run, "execute_request_render", execute_render_spy)
    monkeypatch.setattr(request_run, "publish_request_result", publish_spy)
    monkeypatch.setattr(request_rendering, "prepare_semantic_source", prepare_spy)
    monkeypatch.setattr(
        request_rendering,
        "compute_analysis_metrics",
        lambda **_kwargs: [],
    )
    monkeypatch.setattr(
        request_rendering,
        "_write_auto_report",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        rheology_task_sources,
        "selected_frequency_metric_keys",
        selector_spy,
    )
    monkeypatch.setattr(auto_split, "_render_veusz_sweep_bundle", bundle_spy)
    for owner in (
        request_rendering,
        auto_split,
        rheology_bundle,
        rheology_task_sources,
        rheology_task_plan,
    ):
        monkeypatch.setattr(owner, "resolved_figure_plan_from_payload", reject_reparse)

    manifest = request_run.run_request(request_path)

    assert resolver_plans == [plan]
    assert request_render_plans == [plan]
    assert request_render_plans[0] is plan
    assert bundle_plans == [plan]
    assert bundle_plans[0] is plan
    assert source_builder_plans == [plan]
    assert source_builder_plans[0] is plan
    assert selector_plans == [plan]
    assert selector_plans[0] is plan
    assert terminal_tasks == [task.to_payload() for task in plan.tasks]
    assert published_results == [manifest["result"]]
    assert manifest["result"]["multi_metric_bundle"] == {
        "kind": "rheology_sweep_metric_bundle",
        "metric_ids": ["freq_storage_modulus", "freq_loss_modulus", "freq_complex_viscosity"],
        "figure_ids": list(plan.selected_figure_ids),
    }
