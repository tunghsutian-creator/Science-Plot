"""Expose saved-project services without importing a GUI or model provider."""

from __future__ import annotations

import json
from typing import Any

from sciplot_core.cli.value_io import _print_json
from sciplot_core.studio_core.control_results import compact_result
from sciplot_core.studio_core.document_edit import (
    apply_document_edit,
    preview_document_edit,
    preview_project_document,
)
from sciplot_core.studio_core.document_edit_commit import read_edit_operation
from sciplot_core.project_lifecycle.figure_observation import resolve_project_path
from sciplot_core.studio_core.project_query import inspect_project


from sciplot_core.studio_core.project_capabilities import project_control_capabilities


def dispatch_project_control(args: Any) -> int:
    action = args.project_action
    if action in {"transfer-review", "transfer-inspect", "transfer-approve", "transfer-cancel"}:
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.project_lifecycle import project_file_transfer

        if action == "transfer-review":
            result = project_file_transfer.review(_object(args.request), args.review_dir)
        elif action == "transfer-inspect":
            result = project_file_transfer.inspect(args.review_dir, recipient=args.recipient)
        elif action == "transfer-approve":
            result = project_file_transfer.approve(args.review_dir, args.review_id, recipient=args.recipient)
        else:
            result = project_file_transfer.cancel(args.review_dir, args.review_id)
        _print_json(result)
        return 1 if result.get("status") in {"failed", "blocked", "error"} else 0
    if action == "batch-data":
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.project_lifecycle.batch_data import run_batch_data

        _print_json(run_batch_data(args.target, _object(args.request)))
        return 0
    if action == "create":
        from sciplot_core.cli.dispatch.project_create import dispatch_project_create

        return dispatch_project_create(args)
    if action == "publication-style":
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.panel_assembly.publication_style import publication_style

        _print_json(publication_style(args.target, _object(args.request)))
        return 0
    if action == "sources":
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources

        _print_json(inspect_project_file_sources(args.target, _object(args.query) if args.query is not None else {}))
        return 0
    if action == "catalog":
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog

        _print_json(project_file_catalog(args.target, _object(args.request) if args.request is not None else None))
        return 0
    if action == "source-capture":
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.project_lifecycle.project_file_source_capture import project_file_source_capture

        _print_json(project_file_source_capture(args.target, _object(args.request)))
        return 0
    if action == "style-cohort":
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.project_lifecycle.project_file_style_cohort import project_file_style_cohort

        _print_json(project_file_style_cohort(args.target, _object(args.request)))
        return 0
    if action == "editable-handoff":
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.project_lifecycle.project_file_handoff_scope import handoff_scope

        _print_json(handoff_scope(args.target, _object(args.request)))
        return 0
    if action == "save-as-file":
        from sciplot_core.cli.dispatch.tasks import _object
        from sciplot_core.project_lifecycle.project_file_save_as import save_project_file_as

        _print_json(save_project_file_as(args.target, args.out, expected_project_id=args.project_id,
                                         expected_generation=args.expected_generation,
                                         selection=_object(args.selection) if args.selection is not None else None,
                                         approve_plan=args.approve_plan))
        return 0
    if action in {"pdf-review-create", "pdf-review-read"}:
        from sciplot_core.cli.dispatch.pdf_review import dispatch_pdf_review

        return dispatch_pdf_review(args)
    if action in {"bundle-export", "bundle-import"}:
        from sciplot_core.project_lifecycle.relocation import export_project_bundle, import_project_bundle

        result = (export_project_bundle(args.target, args.out, single_file=args.single_file,
                                        expected_generation=args.expected_generation, **({"moved_output": args.moved_output} if args.moved_output is not None else {}))
                  if action == "bundle-export" else import_project_bundle(args.target, args.out))
        _print_json(result)
        return 0
    if action == "legacy-convert":
        from sciplot_core.studio_core.legacy_conversion import convert_legacy_plot

        result = convert_legacy_plot(args.target, output=args.out, figure_id=args.figure,
                                     x_unit=args.x_unit, y_unit=args.y_unit, **({"moved_output": args.moved_output} if args.moved_output is not None else {}))
        _print_json(result)
        return 0 if result["status"] in {"converted", "exported", "already_saved"} else 1
    if action == "legacy-redraw":
        from sciplot_core.studio_core.legacy_saved_plot import redraw_legacy_plot

        _print_json(redraw_legacy_plot(args.target, output=args.out, formats=args.formats.split(","), figure_id=args.figure))
        return 0
    if action == "capabilities":
        payload = project_control_capabilities()
    elif action == "save-as":
        from sciplot_core.project_lifecycle.save_as import save_managed_as

        payload = save_managed_as(args.target, args.out, plot_id=args.plot_id, revision=args.revision)
    elif action == "style-capture":
        payload = _capture_style(args)
    elif action == "annotations":
        from sciplot_core.studio_core.annotation_operations import inspect_annotation_state

        payload = inspect_annotation_state(args.target, figure_id=args.figure)
    elif action == "operations-preview":
        from sciplot_core.project_lifecycle.legacy_public_policy import require_public_editable

        require_public_editable(args.target, figure_id=args.figure)
        from sciplot_core.studio_core.annotation_operations import preview_document_operations

        operations = json.loads(args.operations.read_text(encoding="utf-8"))
        payload = preview_document_operations(
            args.target, operations, output_dir=args.out, figure_id=args.figure,
            expected_document_sha256=args.expected_document,
        )
    elif action == "peaks":
        from sciplot_core.studio_core.peak_analysis import inspect_peak_candidates

        payload = inspect_peak_candidates(
            args.target, figure_id=args.figure, object_path=args.object,
            window=json.loads(args.window.read_text(encoding="utf-8")),
            polarity=args.polarity, expected_document_sha256=args.expected_document,
        )
    elif action == "inspect":
        payload = inspect_project(args.target, figure_id=args.figure, object_path=args.object)
    elif action == "preview":
        payload = preview_project_document(
            args.target, output_dir=args.out, figure_id=args.figure
        )
    elif action == "edit-preview":
        from sciplot_core.project_lifecycle.legacy_public_policy import require_public_editable

        require_public_editable(args.target, figure_id=args.figure)
        changes = json.loads(args.changes.read_text(encoding="utf-8"))
        if not isinstance(changes, list) or not all(
            isinstance(item, dict) for item in changes
        ):
            raise ValueError(
                "Changes must be a JSON list of native setting operations."
            )
        payload = preview_document_edit(
            args.target,
            changes,
            output_dir=args.out,
            figure_id=args.figure,
            expected_document_sha256=args.expected_document,
        )
    elif action == "edit-apply":
        review = json.loads(args.preview.read_text(encoding="utf-8"))
        if not isinstance(review, dict):
            raise ValueError("An edit preview must be a JSON object.")
        from sciplot_core.project_lifecycle.legacy_public_policy import require_public_editable

        require_public_editable(args.target, figure_id=review.get("figure_id"), prior_review=review)
        payload = apply_document_edit(args.target, review)
    else:
        payload = read_edit_operation(
            resolve_project_path(args.target), args.operation_id
        )
    _print_json(payload if getattr(args, "full", False) else compact_result(payload))
    return 1 if payload.get("status") == "blocked" else 0


def _capture_style(args: Any) -> dict[str, Any]:
    from sciplot_core.cli.dispatch.tasks import _object
    from sciplot_core.project_lifecycle.errors import EngineError
    from sciplot_core.project_lifecycle.paths import is_standalone_project

    if is_standalone_project(args.target) or args.project_id or args.revision_token or args.selection or args.saved_revision:
        from sciplot_core.project_lifecycle.project_file_style_recipe import capture_archive_style_request

        if (args.project_id is None or args.revision_token is None or args.out is not None
                or args.figure is not None or args.sample is not None):
            raise EngineError("style_recipe_invalid_request", "For an archive, use --project-id and --revision-token without --out, --figure or --sample.",
                              action="project.open")
        selection = _object(args.selection) if args.selection is not None else None
        if selection is not None and set(selection) != {"selection"}:
            raise EngineError("style_recipe_invalid_selection", "Use a JSON object with only a selection array of layer IDs and roles.",
                              action="capture_style_recipe")
        request = {**(selection or {}), "expected_project_id": args.project_id, "expected_revision": _object(args.revision_token),
                   "saved_revision": args.saved_revision}
        return capture_archive_style_request(args.target, request)
    from sciplot_core.studio_core.sample_style_presets import capture_sample_style_preset

    if args.out is None:
        raise EngineError("style_recipe_invalid_request", "Directory preset capture needs --out with a new preset directory.",
                          action="capture_style_recipe")
    return capture_sample_style_preset(args.target, figure_id=args.figure, samples=args.sample, output_dir=args.out)
