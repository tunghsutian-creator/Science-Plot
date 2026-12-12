"""Thin argument conversion into existing domain owners; no CLI choreography."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from platformdirs import user_cache_path

from sciplot_core.mcp_server.errors import AdapterError


def _preview_output(arguments: dict[str, Any]) -> Path:
    explicit = arguments.get("output_dir")
    if explicit:
        return Path(explicit)
    parent = user_cache_path("SciPlot") / "previews"
    parent.mkdir(parents=True, exist_ok=True)
    return parent / uuid4().hex


def invoke_owner(name: str, arguments: dict[str, Any], *, daily: bool = False) -> dict[str, Any]:
    if name in {"sciplot_intake_prepare", "sciplot_intake_create", "sciplot_intake_table"}:
        from sciplot_core.intake.session_adapter import create_session, prepare_session, preview_session_table

        if name == "sciplot_intake_prepare":
            return prepare_session(Path(arguments["source"]), output_root=Path(arguments["output_root"]),
                                   rule_id=arguments.get("rule_id"))
        if name == "sciplot_intake_table":
            return preview_session_table(Path(arguments["session"]), group_index=arguments["group_index"],
                                         file_index=arguments["file_index"], sheet=arguments.get("sheet"))
        return create_session(Path(arguments["session"]))
    if name in {"sciplot_compose", "sciplot_compose_capabilities"}:
        from sciplot_core.panel_assembly.service import compose, composition_capabilities

        return composition_capabilities() if name == "sciplot_compose_capabilities" else compose(arguments["request"])
    semantic_methods = {
        "sciplot_project_open": "project.open", "sciplot_plot_describe": "plot.describe",
        "sciplot_project_file_append": "project.file-append",
        "sciplot_project_file_add_series": "project.file-add-series",
        "sciplot_project_file_replace_series_source": "project.file-replace-series-source",
        "sciplot_plot_create": "plot.create", "sciplot_plot_patch": "plot.patch",
        "sciplot_plot_intent": "plot.intent",
        "sciplot_plot_resume": "plot.resume",
        "sciplot_plot_deliver": "plot.deliver",
        "sciplot_plot_render": "plot.render", "sciplot_plot_export": "plot.export",
        "sciplot_plot_rollback": "plot.rollback", "sciplot_plot_decide": "plot.decide",
    }
    if name in semantic_methods:
        from sciplot_core.plot_protocol.client import call

        return call(semantic_methods[name], arguments)
    if name in {"sciplot_project_legacy_redraw", "sciplot_project_legacy_convert"}:
        legacy_target, output = Path(arguments["target"]), Path(arguments["output_dir"])
        figure_id = arguments.get("figure_id")
        if name == "sciplot_project_legacy_redraw":
            from sciplot_core.studio_core.legacy_saved_plot import redraw_legacy_plot

            return redraw_legacy_plot(legacy_target, output=output, formats=arguments.get("formats", ["pdf"]),
                                      figure_id=figure_id)
        from sciplot_core.studio_core.legacy_conversion import convert_legacy_plot

        moved = arguments.get("moved_output")
        return convert_legacy_plot(legacy_target, output=output, figure_id=figure_id,
                                   x_unit=arguments.get("x_unit"), y_unit=arguments.get("y_unit"),
                                   **({"moved_output": Path(moved)} if moved is not None else {}))
    if name == "sciplot_project_save_as":
        from sciplot_core.project_lifecycle.save_as import save_managed_as

        return save_managed_as(Path(arguments["plot"]), Path(arguments["output_dir"]),
                               plot_id=arguments["plot_id"], revision=arguments["revision"])
    if name == "sciplot_project_file_catalog":
        from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog

        return project_file_catalog(Path(arguments["target"]), arguments.get("request"))
    if name == "sciplot_project_file_source_capture":
        from sciplot_core.project_lifecycle.project_file_source_capture import project_file_source_capture

        return project_file_source_capture(Path(arguments["target"]), arguments["request"])
    if name == "sciplot_project_file_style_cohort":
        from sciplot_core.project_lifecycle.project_file_style_cohort import project_file_style_cohort

        return project_file_style_cohort(Path(arguments["target"]), arguments["request"])
    if name == "sciplot_project_file_sources":
        from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources

        return inspect_project_file_sources(Path(arguments["target"]), arguments["query"])
    if name in {"sciplot_project_file_transfer_review", "sciplot_project_file_transfer_inspect",
                "sciplot_project_file_transfer_approve", "sciplot_project_file_transfer_cancel"}:
        from sciplot_core.project_lifecycle import project_file_transfer

        root = Path(arguments["review_dir"])
        recipient = Path(arguments["recipient"]) if "recipient" in arguments else None
        if name == "sciplot_project_file_transfer_review":
            return project_file_transfer.review(arguments["request"], root)
        if name == "sciplot_project_file_transfer_inspect":
            return project_file_transfer.inspect(root, recipient=recipient)
        if name == "sciplot_project_file_transfer_approve":
            return project_file_transfer.approve(root, arguments["review_id"], recipient=recipient)
        return project_file_transfer.cancel(root, arguments["review_id"])
    if name == "sciplot_project_file_editable_handoff":
        from sciplot_core.project_lifecycle.project_file_handoff_scope import handoff_scope

        return handoff_scope(Path(arguments["target"]), arguments["request"])
    if name == "sciplot_project_file_save_as":
        from sciplot_core.project_lifecycle.project_file_save_as import save_project_file_as

        return save_project_file_as(Path(arguments["target"]), Path(arguments["output_file"]),
                                    expected_project_id=arguments["expected_project_id"],
                                    expected_generation=arguments["expected_generation"],
                                    selection=arguments.get("selection"), approve_plan=arguments.get("approve_plan"))
    if name == "sciplot_task_capabilities":
        capability_name = arguments.get("name")
        if arguments.get("section") == "request" and capability_name and capability_name.startswith("tool."):
            from sciplot_core.mcp_server.daily_schema_projection import named_tool_contract

            return named_tool_contract(capability_name, expected_contract_sha256=arguments.get("expected_contract_sha256"),
                                       full=arguments.get("full", False))
        from sciplot_core.task_capabilities import task_capabilities

        return task_capabilities(**arguments)
    if name == "sciplot_task_edit":
        from sciplot_core.task_common_edits import edit_task

        converted = dict(arguments)
        converted["target"] = Path(converted["target"])
        if converted.get("task_dir"):
            converted["task_dir"] = Path(converted["task_dir"])
        return edit_task(**converted)
    if name == "sciplot_task_continue":
        from sciplot_core.task_saved_work import continue_saved_work

        roots, source = arguments.get("search_roots"), arguments.get("source")
        task_root, target = arguments.get("tasks_root"), arguments.get("target")
        return continue_saved_work(Path(source) if source else None, search_roots=[Path(item) for item in roots] if roots else None,
                                   tasks_root=Path(task_root) if task_root else None, target=Path(target) if target else None,
                                   figure_id=arguments.get("figure_id"), saved_witness=arguments.get("saved_witness"))
    if name in {"sciplot_paper_approve", "sciplot_paper_cancel"}:
        from sciplot_core.task_papers import approve_paper, cancel_paper

        paper = Path(arguments["paper"])
        if name == "sciplot_paper_cancel":
            return cancel_paper(paper, arguments["review_id"])
        source = arguments.get("project_file")
        return approve_paper(paper, arguments["review_id"], project_file=Path(source) if source else None)
    if name in {"sciplot_paper_capabilities", "sciplot_paper_start", "sciplot_paper_inspect", "sciplot_paper_resume"}:
        from sciplot_core.task_papers import paper_capabilities, start_paper, inspect_paper, resume_paper

        if name == "sciplot_paper_capabilities":
            project = arguments.get("project")
            return paper_capabilities(project=Path(project) if project else None, figure_id=arguments.get("figure_id"))
        if name == "sciplot_paper_start":
            directory = None if daily and "paper_dir" not in arguments else Path(arguments["paper_dir"])
            return start_paper(arguments["request"], paper_dir=directory)
        paper = Path(arguments["paper"])
        if name == "sciplot_paper_inspect":
            source = arguments.get("project_file")
            return inspect_paper(paper, project_file=Path(source) if source else None)
        return resume_paper(paper)
    if name == "sciplot_task_table_region":
        from sciplot_core.task_table_region import inspect_table_region

        return inspect_table_region(Path(arguments["task"]), arguments["query"])
    if name in {"sciplot_comparison_start", "sciplot_comparison_inspect", "sciplot_comparison_resume", "sciplot_comparison_select"}:
        from sciplot_core.task_comparisons import (
            inspect_comparison,
            resume_comparison,
            select_comparison,
            start_comparison,
        )

        if name == "sciplot_comparison_start":
            return start_comparison(arguments["request"], comparison_dir=Path(arguments["comparison_dir"]), _public_mutation=True)
        comparison = Path(arguments["comparison"])
        if name == "sciplot_comparison_select":
            return select_comparison(comparison, arguments["selection"])
        return inspect_comparison(comparison) if name == "sciplot_comparison_inspect" else resume_comparison(comparison)
    if name in {"sciplot_group_start", "sciplot_group_inspect", "sciplot_group_resume"}:
        from sciplot_core.task_groups import inspect_group, resume_group, start_group

        if name == "sciplot_group_start":
            return start_group(arguments["request"], group_dir=Path(arguments["group_dir"]), _explicit_create_scope=daily)
        group = Path(arguments["group"])
        if name == "sciplot_group_inspect":
            recipient = Path(arguments["recipient"]) if "recipient" in arguments else None
            return inspect_group(group, recipient=recipient)
        return resume_group(group, arguments.get("responses"), review=arguments.get("review"), _explicit_create_scope=daily)
    if name == "sciplot_capabilities":
        from sciplot_core.studio_core.annotation_schema import (
            annotation_operation_capabilities,
        )
        from sciplot_core.studio_core.project_capabilities import (
            project_control_capabilities,
        )

        return {
            **project_control_capabilities(),
            "transport": "mcp_stdio",
            "annotation_operations": annotation_operation_capabilities(),
            "resource_lifetime": "Immutable session snapshots; requery after restart or eviction.",
        }
    if name == "sciplot_task_find":
        from sciplot_core.task_discovery import find_tasks

        tasks_root = arguments.get("tasks_root")
        if arguments.get("search_roots"):
            from sciplot_core.task_saved_work import find_saved_work

            return find_saved_work(Path(arguments["source"]), search_roots=[Path(item) for item in arguments["search_roots"]],
                                   tasks_root=Path(tasks_root) if tasks_root else None, limit=arguments.get("limit", 20))
        return find_tasks(Path(arguments["source"]), tasks_root=Path(tasks_root) if tasks_root else None,
                          limit=arguments.get("limit", 20))
    if name in {"sciplot_task_start", "sciplot_task_inspect", "sciplot_task_resume"}:
        from sciplot_core.task_control import inspect_task, resume_task, start_task

        if name == "sciplot_task_start":
            request, task_dir = arguments["request"], arguments.get("task_dir")
            if daily:
                from sciplot_core.task_output_choice import require_explicit_creation_destination

                require_explicit_creation_destination(request)
            return start_task(request, task_dir=Path(task_dir) if task_dir else None, _public_mutation=True)
        task = Path(arguments["task"])
        if name == "sciplot_task_inspect":
            return inspect_task(task)
        return resume_task(task, arguments["response"], _public_mutation=True, _explicit_create_scope=daily)
    if name in {"sciplot_project_bundle_export", "sciplot_project_bundle_import"}:
        from sciplot_core.project_lifecycle.relocation import export_project_bundle, import_project_bundle

        destination = Path(arguments["output_dir"])
        if name == "sciplot_project_bundle_export":
            moved = arguments.get("moved_output")
            return export_project_bundle(Path(arguments["project"]), destination, single_file=arguments.get("single_file", False),
                                         expected_generation=arguments.get("expected_generation"),
                                         **({"moved_output": Path(moved)} if moved is not None else {}))
        return import_project_bundle(Path(arguments["bundle"]), destination)
    project = Path(arguments["project"])
    figure_id = arguments.get("figure_id")
    if name in {"sciplot_pdf_review_create", "sciplot_pdf_review_read"}:
        from sciplot_core.visual_review.pdf_review_binding import create_pdf_review, read_pdf_review

        if name == "sciplot_pdf_review_create":
            return create_pdf_review(project, review_dir=Path(arguments["output_dir"]), figure_id=figure_id)
        return read_pdf_review(project, review_id=arguments["review_id"])
    if name == "sciplot_project_inspect":
        from sciplot_core.studio_core.project_query import inspect_project

        return inspect_project(project, figure_id=figure_id, object_path=arguments.get("object_path"))
    if name == "sciplot_preview":
        from sciplot_core.studio_core.document_edit import preview_project_document

        return preview_project_document(project, figure_id=figure_id, output_dir=_preview_output(arguments))
    if name == "sciplot_annotation_inspect":
        from sciplot_core.studio_core.annotation_operations import (
            inspect_annotation_state,
        )

        return inspect_annotation_state(project, figure_id=figure_id)
    if name == "sciplot_sample_style_capture":
        from sciplot_core.project_lifecycle.paths import is_standalone_project

        if "archive" in arguments:
            from sciplot_core.project_lifecycle.project_file_style_recipe import capture_archive_style_request

            if set(arguments) != {"project", "archive"}:
                raise AdapterError("style_recipe_invalid_request", "An archive recipe does not use directory capture fields.")
            return capture_archive_style_request(project, arguments["archive"])
        if is_standalone_project(project):
            raise AdapterError("style_recipe_invalid_request", "Supply the exact project and donor revision in archive.")
        from sciplot_core.studio_core.sample_style_presets import capture_sample_style_preset

        return capture_sample_style_preset(project, figure_id=figure_id,
            samples=arguments.get("samples"), output_dir=_preview_output(arguments))
    if name == "sciplot_edit_preview":
        from sciplot_core.studio_core.annotation_operations import (
            preview_document_operations,
        )

        from sciplot_core.project_lifecycle.legacy_public_policy import require_public_editable

        require_public_editable(project, figure_id=figure_id)
        return preview_document_operations(project, arguments["operations"],
            output_dir=_preview_output(arguments), figure_id=figure_id,
            expected_document_sha256=arguments["expected_document_sha256"])
    if name == "sciplot_edit_apply":
        from sciplot_core.studio_core.document_edit import apply_document_edit
        from sciplot_core.foundation.canonical_paths import canonical_path

        path = canonical_path(Path(arguments["review_path"]))
        if path.stat().st_size > 16 * 1024 * 1024:
            raise AdapterError("invalid_preview", "The saved review is unexpectedly large.")
        review = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(review, dict):
            raise AdapterError("invalid_preview", "The saved edit review must be an object.")
        from sciplot_core.project_lifecycle.legacy_public_policy import require_public_editable

        require_public_editable(project, figure_id=review.get("figure_id"), prior_review=review)
        return apply_document_edit(project, review)
    if name == "sciplot_peaks":
        from sciplot_core.studio_core.peak_analysis import inspect_peak_candidates

        return inspect_peak_candidates(project, figure_id=figure_id,
            object_path=arguments["object_path"], window=arguments["window"],
            polarity=arguments["polarity"],
            expected_document_sha256=arguments["expected_document_sha256"])
    if name == "sciplot_export":
        from sciplot_core.studio_core.project_creation import export_project

        from sciplot_core.project_lifecycle.legacy_public_policy import require_public_editable

        require_public_editable(project)
        return export_project(project)
    if name == "sciplot_operation":
        from sciplot_core.studio_core.document_edit_commit import read_edit_operation
        from sciplot_core.project_lifecycle.figure_observation import resolve_project_path

        return read_edit_operation(resolve_project_path(project), arguments["operation_id"])
    raise AdapterError("unknown_tool", "Use a tool returned by tools/list.")
