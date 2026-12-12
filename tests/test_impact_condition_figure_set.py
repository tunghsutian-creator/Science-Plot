from dataclasses import replace
import json
from pathlib import Path

import pandas as pd
import pytest

import sciplot_core.semantic_sources.impact_sources as impact_sources
import sciplot_core.studio_core.impact_task_sources as impact_task_sources
from sciplot_core.figure_plan import (
    FigurePlanResolutionError,
    FigureTask,
    ResolvedFigurePlan,
    resolve_figure_plan,
)
from sciplot_core.materials_rules import get_rule, resolve_rule_template
from sciplot_core.readiness import (
    render_request_contract_payload,
    rule_contract_payload,
)
from sciplot_core.semantic import read_impact_condition_payloads
from sciplot_core.studio import (
    IMPACT_POINT_LINE_MARKER_KIND,
    IMPACT_POINT_LINE_RAW_KIND,
    IMPACT_POINT_LINE_SUMMARY_KIND,
    _impact_point_line_series_from_source,
    _read_studio_figure_set,
    prepare_studio_document,
)
from sciplot_core.studio_core.figure_requests import (
    _impact_condition_figure_request,
    _impact_condition_figure_queue,
)
from sciplot_core.studio_render.categorical_plot_spec import _categorical_plot_contract
from sciplot_core.studio_render.domain_defaults import _apply_domain_render_defaults
from sciplot_core.studio_render.categorical_values import _veusz_axis_label
from sciplot_core import workflow
from sciplot_core.workflow import impact_bundle
from sciplot_core.workflow.impact_bundle import (
    _impact_condition_sources,
    _render_canonical_veusz_impact_bundle,
)


def _write_two_condition_impact_source(
    path: Path,
    *,
    samples: tuple[str, str] = ("E0", "E2"),
) -> None:
    with pd.ExcelWriter(path) as writer:
        for condition, offset in (("2mm", 0.0), ("4mm", 10.0)):
            pd.DataFrame(
                [
                    ["Re", "Re"],
                    ["kJ/m²", "kJ/m²"],
                    list(samples),
                    [offset + 1.0, offset + 2.0],
                    [offset + 1.1, offset + 2.1],
                ]
            ).to_excel(writer, sheet_name=condition, header=False, index=False)


def _resolved_two_condition_impact_plan(source: Path) -> ResolvedFigurePlan:
    plan = resolve_figure_plan(
        rule_id="impact_metric",
        template="box_strip",
        study_model={},
        input_path=source,
        request={"rule_id": "impact_metric", "template": "box_strip"},
    )
    assert plan is not None
    assert plan.selection_policy == "all_workbook_conditions"
    return plan


def _impact_processed_root(project_dir: Path) -> Path:
    return project_dir / "studio" / "processed"


def test_impact_workbook_sheets_are_independent_figure_conditions(
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    source = source_dir / "impact.xlsx"
    with pd.ExcelWriter(source) as writer:
        for thickness, samples in (
            ("2mm", ("E0", "E2")),
            ("4mm", ("E0", "E2")),
            ("6mm", ("E3", "E4")),
        ):
            pd.DataFrame(
                [
                    ["Re", "Re"],
                    ["kJ/m²", "kJ/m²"],
                    list(samples),
                    [1.0, 2.0],
                    [1.5, 2.5],
                ]
            ).to_excel(writer, sheet_name=thickness, header=False, index=False)

    payloads = read_impact_condition_payloads(source)
    queue = _impact_condition_figure_queue(
        {"rule_id": "impact_metric", "input": str(source_dir)},
        base_dir=tmp_path,
        project_dir=tmp_path / "project",
    )
    autoplot_sources = _impact_condition_sources(
        source_dir,
        request={"rule_id": "impact_metric"},
        output_dir=tmp_path / "autoplot",
    )

    assert [condition for condition, _payload in payloads] == ["2mm", "4mm", "6mm"]
    assert [item["id"] for item in queue] == ["impact_2mm", "impact_4mm", "impact_6mm"]
    assert [item["sample_order"] for item in queue] == [
        ["E0", "E2"],
        ["E0", "E2"],
        ["E3", "E4"],
    ]
    assert all(Path(item["condition_source"]).is_file() for item in queue)
    assert [item[0] for item in autoplot_sources] == [
        "impact_2mm",
        "impact_4mm",
        "impact_6mm",
    ]
    assert all(item[1].is_file() for item in autoplot_sources)


@pytest.mark.parametrize("source_state", ["missing_plan_hash", "pre_read_drift"])
def test_impact_condition_execution_rejects_unbound_source_before_reader_or_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source_state: str,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    plan = _resolved_two_condition_impact_plan(source)
    if source_state == "missing_plan_hash":
        plan = replace(plan, source_sha256=None)
    else:
        source.write_bytes(source.read_bytes() + b"source-drift")
    reader_calls = 0
    real_reader = impact_sources.read_impact_condition_payloads

    def counted_reader(path: Path) -> object:
        nonlocal reader_calls
        reader_calls += 1
        return real_reader(path)

    monkeypatch.setattr(
        impact_sources,
        "read_impact_condition_payloads",
        counted_reader,
    )
    project_dir = tmp_path / "project"

    with pytest.raises(FigurePlanResolutionError) as exc_info:
        _impact_condition_figure_queue(
            {
                "rule_id": "impact_metric",
                "template": "box_strip",
                "input": str(source),
            },
            base_dir=tmp_path,
            project_dir=project_dir,
            figure_plan=plan,
        )

    assert exc_info.value.reason_code == "impact_condition_source_changed"
    assert reader_calls == 0
    assert not _impact_processed_root(project_dir).exists()


@pytest.mark.parametrize(
    "task_split",
    [
        "empty_conditions",
        "multiple_conditions",
        "sample_order",
        "replicate_counts",
        "y_metric",
    ],
)
def test_impact_condition_execution_rejects_task_payload_split_before_writes(
    tmp_path: Path,
    task_split: str,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    plan = _resolved_two_condition_impact_plan(source)
    task = plan.tasks[0]
    if task_split == "empty_conditions":
        changed_task = replace(task, conditions=(), condition_labels=())
    elif task_split == "multiple_conditions":
        changed_task = replace(
            task,
            conditions=(task.conditions[0], "4mm"),
            condition_labels=(task.condition_labels[0], "4mm"),
        )
    elif task_split == "sample_order":
        changed_task = replace(
            task,
            sample_order=tuple(reversed(task.sample_order)),
            replicate_counts=tuple(reversed(task.replicate_counts)),
        )
    elif task_split == "replicate_counts":
        first_sample, first_count = task.replicate_counts[0]
        changed_task = replace(
            task,
            replicate_counts=(
                (first_sample, first_count + 1),
                *task.replicate_counts[1:],
            ),
        )
    else:
        changed_task = replace(task, y_metric="forged_metric")
    changed_plan = replace(
        plan,
        tasks=(changed_task, *plan.tasks[1:]),
    )
    project_dir = tmp_path / "project"

    with pytest.raises(FigurePlanResolutionError) as exc_info:
        _impact_condition_figure_queue(
            {
                "rule_id": "impact_metric",
                "template": "box_strip",
                "input": str(source),
            },
            base_dir=tmp_path,
            project_dir=project_dir,
            figure_plan=changed_plan,
        )

    assert exc_info.value.reason_code == "impact_condition_source_changed"
    assert not _impact_processed_root(project_dir).exists()


def test_impact_condition_execution_rejects_payload_order_split_before_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    plan = _resolved_two_condition_impact_plan(source)
    real_reader = impact_sources.read_impact_condition_payloads
    reader_calls = 0

    def reversed_reader(path: Path) -> object:
        nonlocal reader_calls
        reader_calls += 1
        return list(reversed(real_reader(path)))

    monkeypatch.setattr(
        impact_sources,
        "read_impact_condition_payloads",
        reversed_reader,
    )
    project_dir = tmp_path / "project"

    with pytest.raises(FigurePlanResolutionError) as exc_info:
        _impact_condition_figure_queue(
            {
                "rule_id": "impact_metric",
                "template": "box_strip",
                "input": str(source),
            },
            base_dir=tmp_path,
            project_dir=project_dir,
            figure_plan=plan,
        )

    assert exc_info.value.reason_code == "impact_condition_source_changed"
    assert reader_calls == 1
    assert not _impact_processed_root(project_dir).exists()


def test_impact_condition_execution_rejects_source_drift_after_single_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    plan = _resolved_two_condition_impact_plan(source)
    real_reader = impact_sources.read_impact_condition_payloads
    reader_calls = 0

    def drifting_reader(path: Path) -> object:
        nonlocal reader_calls
        reader_calls += 1
        payloads = real_reader(path)
        path.write_bytes(path.read_bytes() + b"source-drift")
        return payloads

    monkeypatch.setattr(
        impact_sources,
        "read_impact_condition_payloads",
        drifting_reader,
    )
    project_dir = tmp_path / "project"

    with pytest.raises(FigurePlanResolutionError) as exc_info:
        _impact_condition_figure_queue(
            {
                "rule_id": "impact_metric",
                "template": "box_strip",
                "input": str(source),
            },
            base_dir=tmp_path,
            project_dir=project_dir,
            figure_plan=plan,
        )

    assert exc_info.value.reason_code == "impact_condition_source_changed"
    assert reader_calls == 1
    assert not _impact_processed_root(project_dir).exists()


def test_impact_condition_execution_reads_payloads_once_before_materialization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    plan = _resolved_two_condition_impact_plan(source)
    real_reader = impact_sources.read_impact_condition_payloads
    reader_calls = 0

    def counted_reader(path: Path) -> object:
        nonlocal reader_calls
        reader_calls += 1
        return real_reader(path)

    monkeypatch.setattr(
        impact_sources,
        "read_impact_condition_payloads",
        counted_reader,
    )
    project_dir = tmp_path / "project"

    queue = _impact_condition_figure_queue(
        {
            "rule_id": "impact_metric",
            "template": "box_strip",
            "input": str(source),
        },
        base_dir=tmp_path,
        project_dir=project_dir,
        figure_plan=plan,
    )

    assert reader_calls == 1
    assert [item["condition"] for item in queue] == ["2mm", "4mm"]
    assert all(Path(item["condition_source"]).is_file() for item in queue)


def test_impact_point_line_execution_rejects_source_drift_before_snapshot(
    tmp_path: Path,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    request = {
        "rule_id": "impact_metric",
        "template": "point_line",
        "input": str(source),
    }
    plan = resolve_figure_plan(
        rule_id="impact_metric",
        template="point_line",
        study_model={},
        input_path=source,
        request=request,
    )
    assert plan is not None
    _write_two_condition_impact_source(source, samples=("E0", "E3"))
    project_dir = tmp_path / "project"

    with pytest.raises(FigurePlanResolutionError) as exc_info:
        _impact_condition_figure_queue(
            request,
            base_dir=tmp_path,
            project_dir=project_dir,
            figure_plan=plan,
        )

    assert exc_info.value.reason_code == "impact_condition_source_changed"
    assert not _impact_processed_root(project_dir).exists()


def test_impact_point_line_renders_from_private_verified_snapshot(
    tmp_path: Path,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    request = {
        "rule_id": "impact_metric",
        "template": "point_line",
        "input": str(source),
    }
    plan = resolve_figure_plan(
        rule_id="impact_metric",
        template="point_line",
        study_model={},
        input_path=source,
        request=request,
    )
    assert plan is not None
    queue = _impact_condition_figure_queue(
        request,
        base_dir=tmp_path,
        project_dir=tmp_path / "project",
        figure_plan=plan,
    )
    private_source = Path(queue[0]["condition_source"])
    _write_two_condition_impact_source(source, samples=("E0", "E3"))

    _series, axis_info, _steps = _impact_point_line_series_from_source(
        private_source,
        request={"resolved_figure_plan": plan.to_payload()},
    )

    assert axis_info["category_labels"] == ["E0", "E2"]
    assert private_source.read_bytes() != source.read_bytes()


def test_impact_condition_csv_failure_removes_only_new_private_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    plan = _resolved_two_condition_impact_plan(source)
    project_dir = tmp_path / "project"
    root = _impact_processed_root(project_dir) / "impact_conditions"
    prior = root / f"{plan.plan_id}_{'0' * 32}"
    prior.mkdir(parents=True)
    prior_source = prior / "impact_2mm.csv"
    prior_source.write_bytes(b"prior-authoritative-source")
    real_to_csv = pd.DataFrame.to_csv
    writes = 0

    def fail_second_write(
        frame: pd.DataFrame,
        path: object,
        *args: object,
        **kwargs: object,
    ) -> None:
        nonlocal writes
        writes += 1
        if writes == 2:
            Path(str(path)).write_bytes(b"partial-new-source")
            raise OSError("synthetic second CSV failure")
        real_to_csv(frame, path, *args, **kwargs)

    monkeypatch.setattr(impact_task_sources.pd.DataFrame, "to_csv", fail_second_write)

    with pytest.raises(OSError, match="synthetic second CSV failure"):
        _impact_condition_figure_queue(
            {
                "rule_id": "impact_metric",
                "template": "box_strip",
                "input": str(source),
            },
            base_dir=tmp_path,
            project_dir=project_dir,
            figure_plan=plan,
        )

    assert prior_source.read_bytes() == b"prior-authoritative-source"
    assert list(root.iterdir()) == [prior]


@pytest.mark.focused
@pytest.mark.parametrize("template", ["box_strip", "point_line"])
@pytest.mark.parametrize(
    "symlink_component",
    ["studio", "processed", "impact_conditions"],
)
def test_impact_private_source_rejects_project_path_symlink_before_writes(
    tmp_path: Path,
    template: str,
    symlink_component: str,
) -> None:
    source = tmp_path / "impact.xlsx"
    _write_two_condition_impact_source(source)
    request = {
        "rule_id": "impact_metric",
        "template": template,
        "input": str(source),
    }
    plan = resolve_figure_plan(
        rule_id="impact_metric",
        template=template,
        study_model={},
        input_path=source,
        request=request,
    )
    assert plan is not None
    project_dir = tmp_path / "project"
    external = tmp_path / "external"
    external.mkdir()
    if symlink_component == "studio":
        project_dir.mkdir()
        unsafe = project_dir / "studio"
    elif symlink_component == "processed":
        (project_dir / "studio").mkdir(parents=True)
        unsafe = project_dir / "studio" / "processed"
    else:
        (project_dir / "studio" / "processed").mkdir(parents=True)
        unsafe = project_dir / "studio" / "processed" / "impact_conditions"
    unsafe.symlink_to(external, target_is_directory=True)

    with pytest.raises(FigurePlanResolutionError) as exc_info:
        _impact_condition_figure_queue(
            request,
            base_dir=tmp_path,
            project_dir=project_dir,
            figure_plan=plan,
        )

    assert exc_info.value.reason_code == "impact_condition_source_changed"
    assert unsafe.is_symlink()
    assert list(external.iterdir()) == []


def test_impact_semantics_expose_an_independent_presentation_contract() -> None:
    rule = get_rule("impact_metric")

    assert rule.presentation_data_shape == "categorical_replicates"
    assert rule.template == "box_strip"
    assert rule.presentation_templates == ("bar", "box", "box_strip", "point_line")
    assert [
        resolve_rule_template(rule, item) for item in rule.presentation_templates
    ] == [
        "bar",
        "box",
        "box_strip",
        "point_line",
    ]
    with pytest.raises(ValueError, match="not supported"):
        resolve_rule_template(rule, "curve")


def test_impact_rule_certificate_allows_supported_explicit_presentations() -> None:
    rule = get_rule("impact_metric")
    certificate = rule_contract_payload(rule)
    policy = certificate["render_request_policy"]

    assert policy["template_policy"] == "explicit_supported_template_or_default"
    assert policy["default_template"] == "box_strip"
    assert policy["supported_templates"] == [
        "bar",
        "box",
        "box_strip",
        "point_line",
    ]
    assert (
        render_request_contract_payload(
            rule,
            {"recipe": "auto", "template": "bar"},
        )["effective_template"]
        == "bar"
    )
    with pytest.raises(ValueError, match="not supported"):
        render_request_contract_payload(
            rule,
            {"recipe": "auto", "template": "curve"},
        )


@pytest.mark.parametrize("template", ["bar", "point_line"])
def test_fresh_impact_prepare_commits_editable_canonical_figure_plan(
    tmp_path: Path,
    template: str,
) -> None:
    source = tmp_path / "impact.xlsx"
    with pd.ExcelWriter(source) as writer:
        for sheet_name, offset in (("2mm", 0.0), ("4mm", 10.0)):
            pd.DataFrame(
                [
                    ["Re", "Re"],
                    ["kJ/m²", "kJ/m²"],
                    ["E0", "E2"],
                    [offset + 1.0, offset + 2.0],
                    [offset + 1.1, offset + 2.1],
                ]
            ).to_excel(
                writer,
                sheet_name=sheet_name,
                header=False,
                index=False,
            )

    prepared = prepare_studio_document(
        source,
        output_root=tmp_path / "projects",
        rule_id="impact_metric",
        template=template,
    )
    project_dir = Path(str(prepared["project_dir"]))
    registry = json.loads(
        (project_dir / "studio" / "figure_set.json").read_text(encoding="utf-8")
    )
    resolved_plan = ResolvedFigurePlan.from_payload(registry["resolved_figure_plan"])
    outcomes = registry["resolved_figure_plan"]["outcomes"]

    assert registry["version"] == 2
    assert [entry["resolved_figure_task"] for entry in registry["figures"]] == [
        task.to_payload() for task in resolved_plan.tasks
    ]
    assert outcomes
    assert {outcome["status"] for outcome in outcomes} == {"editable"}
    assert all(
        Path(artifact).is_file() and ".sciplot-figure-set-transaction-" not in artifact
        for outcome in outcomes
        for artifact in outcome["artifacts"]
    )
    if template == "bar":
        # A plain replicate table has one selected task and no workbook
        # condition queue. Its primary must still commit a complete registry.
        from sciplot_core.studio_core.figure_set_state import _studio_figure_set_export_scope
        from sciplot_core.studio_figure_set_contract import is_full_figure_set_export_scope

        table = tmp_path / "impact.csv"
        table.write_text("Re,Re\nkJ/m²,kJ/m²\nE0,E2\n1,2\n1.1,\n1.2,2.2\n")
        single = prepare_studio_document(table, output_root=tmp_path / "single",
            rule_id="impact_metric", template="box_strip")
        single_project = Path(single["project_dir"])
        request = json.loads((single_project / "plot_request.json").read_text())
        plan = ResolvedFigurePlan.from_payload(request["resolved_figure_plan"])
        assert plan.selection_policy == "single_render_request" and len(plan.tasks) == 1
        single_registry = _read_studio_figure_set(single_project, expected_plan=plan, require_ready_artifacts=True)
        assert single_registry is not None and single_registry["version"] == 2
        assert [entry["figure_id"] for entry in single_registry["figures"]] == list(plan.selected_figure_ids)
        assert single_registry["resolved_figure_plan"]["outcomes"][0]["status"] == "editable"
        assert is_full_figure_set_export_scope(_studio_figure_set_export_scope(single_project, request=request))
        before = (single_project / "studio/document.vsz").read_bytes()
        assert prepare_studio_document(single_project)["preserved_existing_document"] is True
        assert (single_project / "studio/document.vsz").read_bytes() == before


@pytest.mark.parametrize("template", ["bar", "box", "box_strip", "point_line"])
def test_impact_figure_request_preserves_supported_presentation_choice(
    template: str,
) -> None:
    figure = {
        "condition_source": "/tmp/impact.csv",
        "default_template": "box_strip",
        "sample_order": ["E0", "E2", "E3", "E4"],
    }

    request = _impact_condition_figure_request(
        {"rule_id": "impact_metric", "template": template},
        figure,
    )

    assert request["template"] == template
    assert request["series_order"] == ["E0", "E2", "E3", "E4"]


@pytest.mark.parametrize("template", ["bar", "box", "box_strip", "point_line"])
def test_impact_bundle_renders_the_same_semantic_source_with_selected_template(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    template: str,
) -> None:
    metric_source = tmp_path / "impact_2mm.csv"
    metric_source.write_text("sample,E0,E2\nvalue,1,2\n", encoding="utf-8")
    rendered_templates: list[str] = []
    worker_report = {"layout_summary": {"document": "worker-old", "outputs": ["worker"], "retained": True}}
    rendered_formats: list[tuple[str, ...]] = []

    monkeypatch.setattr(
        impact_bundle,
        "_impact_condition_sources",
        lambda *_args, **_kwargs: [
            ("impact_2mm", metric_source, {"series_order": ["E0", "E2"]})
        ],
    )

    def fake_render_to_dir(
        _source: Path,
        *,
        template: str,
        output_dir: Path,
        export_formats: tuple[str, ...],
        **_kwargs: object,
    ) -> dict[str, object]:
        rendered_templates.append(template)
        rendered_formats.append(export_formats)
        worker = output_dir / "_veusz"
        worker.mkdir(parents=True, exist_ok=True)
        document = worker / "plot.vsz"
        document.write_bytes(b"editable figure")
        pdf = output_dir / "plot.pdf"
        pdf.write_bytes(b"rendered figure")
        return {
            "template": template,
            "export_formats": list(export_formats),
            "outputs": [str(pdf)],
            "exports": [{"path": str(pdf), "format": "pdf"}],
            "qa_reports": [worker_report],
            "veusz_documents": [str(document)],
            "veusz_specs": [],
            "terminal_render_requests": [],
        }

    monkeypatch.setattr(impact_bundle, "render_to_dir", fake_render_to_dir)

    result = _render_canonical_veusz_impact_bundle(
        tmp_path,
        output_dir=tmp_path / "out",
        options={},
        export_formats=("pdf", "tiff_300"),
        request={"rule_id": "impact_metric", "template": template},
    )

    assert result is not None
    assert result["template"] == template
    assert result["export_formats"] == ["pdf", "tiff_300"]
    assert rendered_templates == [template]
    assert rendered_formats == [("pdf", "tiff_300")]

    if template == "point_line":
        assert result["qa_reports"] == [worker_report]
        return
    assert result["qa_reports"] == [{"layout_summary": {
        "document": str(tmp_path / "out" / "figures" / "_veusz" / "impact_2mm" / "plot.vsz"),
        "outputs": [str(tmp_path / "out" / "figures" / "impact_2mm.pdf")],
        "retained": True,
    }}]
    assert worker_report == {"layout_summary": {
        "document": "worker-old", "outputs": ["worker"], "retained": True,
    }}

def test_impact_point_line_compares_compatible_conditions_and_preserves_raw_points(
    tmp_path: Path,
) -> None:
    source = tmp_path / "impact.xlsx"
    with pd.ExcelWriter(source) as writer:
        for thickness, samples in (
            ("2mm", ("E0", "E2", "E3", "E4")),
            ("4mm", ("E0", "E2", "E3", "E4")),
            ("6mm", ("E3", "E4")),
        ):
            rows: list[list[object]] = [
                ["Re"] * len(samples),
                ["kJ/m²"] * len(samples),
                list(samples),
            ]
            rows.extend(
                [
                    [10.0 + row + column for column in range(len(samples))]
                    for row in range(5)
                ]
            )
            pd.DataFrame(rows).to_excel(
                writer,
                sheet_name=thickness,
                header=False,
                index=False,
            )

    request = {
        "rule_id": "impact_metric",
        "template": "point_line",
        "condition_label_mapping": {
            "2mm": "33% weight reduction",
            "4mm": "50% weight reduction",
        },
    }
    series, axis_info, steps = _impact_point_line_series_from_source(
        source,
        request=request,
    )
    summaries = [
        item
        for item in series
        if item.presentation_kind == IMPACT_POINT_LINE_SUMMARY_KIND
    ]
    markers = [
        item
        for item in series
        if item.presentation_kind == IMPACT_POINT_LINE_MARKER_KIND
    ]
    raw = [
        item for item in series if item.presentation_kind == IMPACT_POINT_LINE_RAW_KIND
    ]

    assert [item.label for item in summaries] == [
        "33% weight reduction",
        "50% weight reduction",
    ]
    assert [item.color for item in summaries] == ["#222222", "#3568C0"]
    assert summaries[0].error_values == pytest.approx((10.0**0.5 / 2.0,) * 4)
    assert summaries[0].x_values == pytest.approx((0.95, 1.95, 2.95, 3.95))
    assert summaries[1].x_values == pytest.approx((1.05, 2.05, 3.05, 4.05))
    assert axis_info["category_labels"] == ["E0", "E2", "E3", "E4"]
    assert axis_info["condition_labels"] == [
        "33% weight reduction",
        "50% weight reduction",
    ]
    assert len(markers) == 8
    assert [item.marker for item in markers[:4]] == [
        "circle",
        "square",
        "diamond",
        "triangle",
    ]
    assert markers[0].x_values == pytest.approx((0.95,))
    assert markers[4].x_values == pytest.approx((1.05,))
    assert all(item.marker_line_color == "#FFFFFF" for item in markers)
    assert all(item.marker_line_width == pytest.approx(0.70) for item in markers)
    assert sum(len(item.y_values) for item in raw) == 40
    assert raw[0].category_position == pytest.approx(0.95)
    assert raw[4].category_position == pytest.approx(1.05)
    assert all(item.marker_size == pytest.approx(1.75) for item in raw)
    assert all(item.marker_alpha == pytest.approx(0.50) for item in raw)
    assert all(
        min(item.x_values) < float(item.category_position) < max(item.x_values)
        for item in raw
    )
    assert all(
        sum(x_value < float(item.category_position) for x_value in item.x_values) == 2
        for item in raw
    )
    categorical = _categorical_plot_contract(
        series,
        template_id="point_line",
        render_options={},
    )
    assert categorical is not None
    assert categorical["error_bar_statistic"] == "sample_sd"
    assert len(categorical["error_bars"]) == 8
    assert categorical["condition_offsets"] == pytest.approx([-0.05, 0.05])
    assert categorical["visual_style"]["raw_point_condition_offset"] is True
    assert categorical["visual_style"]["raw_point_alpha"] == pytest.approx(0.50)
    assert categorical["visual_style"]["raw_marker_scale"] == pytest.approx(0.875)
    render_options = _apply_domain_render_defaults(
        {},
        request=request,
        axis_info=axis_info,
    )
    assert render_options["size"] == "60x55"
    assert steps[0]["parameters"]["selected_conditions"] == ["2mm", "4mm"]
    assert steps[0]["parameters"]["raw_values_preserved"] is True
    assert steps[0]["parameters"]["error_bar_statistic"] == "sample_sd_n_minus_1"
    assert steps[0]["parameters"]["condition_offsets"] == pytest.approx([-0.05, 0.05])


def test_impact_point_line_plan_without_custom_labels_uses_condition_names(
    tmp_path: Path,
) -> None:
    source = tmp_path / "impact.xlsx"
    with pd.ExcelWriter(source) as writer:
        for condition, offset in (("2mm", 0.0), ("4mm", 10.0)):
            pd.DataFrame(
                [
                    ["Re", "Re"],
                    ["kJ/m²", "kJ/m²"],
                    ["E0", "E2"],
                    [1.0 + offset, 2.0 + offset],
                    [1.5 + offset, 2.5 + offset],
                ]
            ).to_excel(writer, sheet_name=condition, header=False, index=False)
    task = FigureTask(
        figure_id="impact_strength_by_sample",
        order=1,
        title="Impact strength by sample",
        x_metric="sample",
        y_metric="impact_strength",
        template="point_line",
        artifact_stem="impact_point_line",
        document_stem="impact_strength_by_sample",
        conditions=("2mm", "4mm"),
        condition_labels=(),
        sample_order=("E0", "E2"),
        replicate_counts=(("E0", 2), ("E2", 2)),
    )
    plan = ResolvedFigurePlan.planned(
        rule_id="impact_metric",
        selection_policy="explicit_condition_order",
        primary_figure_id=task.figure_id,
        tasks=(task,),
    )

    series, _axis_info, _steps = _impact_point_line_series_from_source(
        source,
        request={"resolved_figure_plan": plan.to_payload()},
    )

    assert [
        item.label
        for item in series
        if item.presentation_kind == IMPACT_POINT_LINE_SUMMARY_KIND
    ] == ["2mm", "4mm"]


def test_impact_point_line_uses_one_combined_document(tmp_path: Path) -> None:
    source = tmp_path / "impact.xlsx"
    with pd.ExcelWriter(source) as writer:
        for thickness, offset in (("2mm", 0.0), ("4mm", 10.0)):
            pd.DataFrame(
                [
                    ["Re", "Re"],
                    ["kJ/m²", "kJ/m²"],
                    ["E0", "E2"],
                    [offset + 1.0, offset + 2.0],
                ]
            ).to_excel(writer, sheet_name=thickness, header=False, index=False)

    queue = _impact_condition_figure_queue(
        {
            "rule_id": "impact_metric",
            "template": "point_line",
            "input": str(source),
        },
        base_dir=tmp_path,
        project_dir=tmp_path / "project",
    )

    assert len(queue) == 1
    assert queue[0]["id"] == "impact_strength_by_sample"
    condition_source = Path(queue[0]["condition_source"])
    assert condition_source != source
    assert condition_source.is_relative_to(
        tmp_path / "project" / "studio" / "processed" / "impact_conditions"
    )
    assert condition_source.read_bytes() == source.read_bytes()
    assert queue[0]["resolved_figure_task"]["template"] == "point_line"


@pytest.mark.comprehensive
def test_impact_point_line_terminal_render_keeps_semantic_overlay_context(
    tmp_path: Path,
) -> None:
    source = tmp_path / "impact.xlsx"
    with pd.ExcelWriter(source) as writer:
        for thickness, offset in (("2mm", 0.0), ("4mm", 10.0)):
            rows: list[list[object]] = [
                ["Re"] * 4,
                ["kJ/m²"] * 4,
                ["E0", "E2", "E3", "E4"],
            ]
            rows.extend(
                [[offset + row + column for column in range(4)] for row in range(5)]
            )
            pd.DataFrame(rows).to_excel(
                writer,
                sheet_name=thickness,
                header=False,
                index=False,
            )

    result = _render_canonical_veusz_impact_bundle(
        source,
        output_dir=tmp_path / "out",
        options={"size": "60x55"},
        export_formats=("pdf", "tiff_300"),
        request={
            "rule_id": "impact_metric",
            "template": "point_line",
            "condition_order": ["4mm", "2mm"],
            "condition_label_mapping": {
                "4mm": "4 mm specimen",
                "2mm": "2 mm specimen",
            },
        },
    )

    assert result is not None
    assert result["terminal_render_requests"] == [
        {
            "template": "point_line",
            "render_options": {"size": "60x55"},
            "rule_id": "impact_metric",
            "explicit_render_option_keys": [],
            "condition_order": ["4mm", "2mm"],
            "condition_label_mapping": {
                "4mm": "4 mm specimen",
                "2mm": "2 mm specimen",
            },
        }
    ]
    spec = json.loads(Path(result["veusz_specs"][0]).read_text(encoding="utf-8"))
    categorical = spec["categorical"]
    assert categorical["presentation_kind"] == "point_line_raw_overlay"
    assert categorical["condition_labels"] == [
        "4 mm specimen",
        "2 mm specimen",
    ]
    assert categorical["raw_replicate_count"] == 40
    assert len(categorical["error_bars"]) == 8
    assert categorical["condition_offsets"] == pytest.approx([-0.05, 0.05])
    raw_specs = [
        item
        for item in spec["series"]
        if item["presentation_kind"] == IMPACT_POINT_LINE_RAW_KIND
    ]
    mean_specs = [
        item
        for item in spec["series"]
        if item["presentation_kind"] == IMPACT_POINT_LINE_MARKER_KIND
    ]
    assert all(item["marker_size_pt"] == pytest.approx(1.75) for item in raw_specs)
    assert all(item["marker_alpha"] == pytest.approx(0.50) for item in raw_specs)
    assert all(item["marker_line_color"] == "#FFFFFF" for item in mean_specs)
    assert all(
        item["marker_line_width_pt"] == pytest.approx(0.70) for item in mean_specs
    )
    assert spec["layout_issues"] == []
    assert [step["id"] for step in result["transform_steps"]] == [
        "impact_condition_point_line_overlay"
    ]
    assert result["transform_steps"][0]["parameters"]["selected_conditions"] == [
        "4mm",
        "2mm",
    ]


@pytest.mark.comprehensive
def test_impact_point_line_autoplot_ledger_includes_terminal_selection(
    tmp_path: Path,
) -> None:
    source = tmp_path / "impact.xlsx"
    with pd.ExcelWriter(source) as writer:
        for thickness, samples, offset in (
            ("2mm", ("E0", "E2", "E3", "E4"), 0.0),
            ("4mm", ("E0", "E2", "E3", "E4"), 10.0),
            ("6mm", ("E3", "E4"), 20.0),
        ):
            rows: list[list[object]] = [
                ["Re"] * len(samples),
                ["kJ/m²"] * len(samples),
                list(samples),
            ]
            rows.extend(
                [
                    [offset + row + column for column in range(len(samples))]
                    for row in range(5)
                ]
            )
            pd.DataFrame(rows).to_excel(
                writer,
                sheet_name=thickness,
                header=False,
                index=False,
            )
    output_dir = tmp_path / "run"
    request_path = tmp_path / "plot_request.json"
    request_path.write_text(
        json.dumps(
            {
                "recipe": "auto",
                "rule_id": "impact_metric",
                "template": "point_line",
                "input": str(source),
                "output": str(output_dir),
                "exports": ["pdf", "tiff_300"],
                "condition_order": ["4mm", "2mm"],
                "condition_label_mapping": {
                    "4mm": "4 mm specimen",
                    "2mm": "2 mm specimen",
                },
            }
        ),
        encoding="utf-8",
    )

    manifest = workflow.run_request(request_path)

    ledger = manifest["transform_ledger"]
    by_id = {step["id"]: step for step in ledger["steps"]}
    assert set(by_id) == {
        "semantic_preparation",
        "impact_condition_point_line_overlay",
    }
    terminal = by_id["impact_condition_point_line_overlay"]
    assert terminal["parameters"]["selected_conditions"] == ["4mm", "2mm"]
    assert terminal["parameters"]["raw_replicate_count"] == 40
    assert terminal["parameters"]["condition_selection_policy"] == (
        "explicit_condition_order"
    )
    assert (
        json.loads((output_dir / "transform_ledger.json").read_text(encoding="utf-8"))
        == ledger
    )


@pytest.mark.comprehensive
def test_impact_workflow_uses_its_bound_snapshot_after_render(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sciplot_core.workflow.request_run as request_run_module

    source = tmp_path / "impact.xlsx"
    with pd.ExcelWriter(source) as writer:
        for sheet_name, offset in (("2mm", 0.0), ("4mm", 10.0)):
            pd.DataFrame(
                [
                    ["Re", "Re"],
                    ["kJ/m²", "kJ/m²"],
                    ["E0", "E2"],
                    [offset + 1.0, offset + 2.0],
                    [offset + 1.1, offset + 2.1],
                ]
            ).to_excel(writer, sheet_name=sheet_name, header=False, index=False)
    output_dir = tmp_path / "run"
    request_path = tmp_path / "plot_request.json"
    request_path.write_text(
        json.dumps(
            {
                "recipe": "auto",
                "rule_id": "impact_metric",
                "template": "point_line",
                "input": str(source),
                "output": str(output_dir),
                "exports": ["pdf", "tiff_300"],
            }
        ),
        encoding="utf-8",
    )
    original_render = request_run_module.execute_request_render

    def render_then_mutate(*args: object, **kwargs: object):
        rendered = original_render(*args, **kwargs)
        source.write_bytes(source.read_bytes() + b"\nsource-drift")
        return rendered

    monkeypatch.setattr(
        request_run_module,
        "execute_request_render",
        render_then_mutate,
    )

    manifest = workflow.run_request(request_path)

    assert ResolvedFigurePlan.from_payload(manifest["resolved_figure_plan"]).complete
    assert source.read_bytes().endswith(b"\nsource-drift")
    assert (output_dir / "manifest.json").is_file()


def test_impact_point_line_ignores_stale_default_figure_set(
    tmp_path: Path,
) -> None:
    (tmp_path / "studio").mkdir()
    (tmp_path / "plot_request.json").write_text(
        '{"rule_id":"impact_metric","template":"point_line"}',
        encoding="utf-8",
    )
    (tmp_path / "studio" / "figure_set.json").write_text(
        '{"kind":"sciplot_studio_figure_set","primary_figure_id":"impact_2mm",'
        '"figures":[{"figure_id":"impact_2mm"}]}',
        encoding="utf-8",
    )

    assert _read_studio_figure_set(tmp_path) is None


def test_veusz_axis_label_closes_unit_superscript_before_parenthesis() -> None:
    assert _veusz_axis_label("Wavenumber (cm$^{-1}$)") == "Wavenumber (cm⁻¹)"
    assert (
        _veusz_axis_label("Scattering vector (nm$^{-1}$)") == "Scattering vector (nm⁻¹)"
    )
