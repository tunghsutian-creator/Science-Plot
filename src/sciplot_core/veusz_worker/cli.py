"""Parse and dispatch the internal Veusz worker command line."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sciplot_core.foundation.json_values import json_safe
from sciplot_core.veusz_worker.operations import (
    audit_documents,
    export_document,
    export_request,
    inspect_document_state,
    migrate_unit_labels,
)
from sciplot_core.veusz_worker.save import (
    save_spec,
)
from sciplot_core.veusz_worker.spec_audit import audit_spec_data


def _split_formats(value: str) -> list[str]:
    formats = [item.strip().lower() for item in value.split(",") if item.strip()]
    return formats or ["pdf", "tiff_300"]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Internal SciPlot Veusz export worker."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("font-families", help="Read the installed native font catalog; no document or file arguments.")
    export_parser = subparsers.add_parser(
        "export", help="Generate and export a Veusz document from a request."
    )
    export_parser.add_argument("request", type=Path)
    export_parser.add_argument("--formats", default="pdf,tiff_300")
    export_document_parser = subparsers.add_parser(
        "export-document", help="Export an existing Veusz document."
    )
    export_document_parser.add_argument("document", type=Path)
    export_document_parser.add_argument("--formats", default="pdf,tiff_300")
    export_document_parser.add_argument("--out", type=Path)
    export_document_parser.add_argument("--audit-spec", type=Path)
    export_document_parser.add_argument("--exact-scalar-grid", action="store_true")
    audit_parser = subparsers.add_parser(
        "audit-documents", help="Audit exact current Veusz documents."
    )
    audit_parser.add_argument("documents", nargs="+", type=Path)
    spec_data_audit_parser = subparsers.add_parser(
        "audit-spec-data",
        help="Verify that an exact-current VSZ consumes one SciPlot data spec.",
    )
    spec_data_audit_parser.add_argument("document", type=Path)
    spec_data_audit_parser.add_argument("spec", type=Path)
    spec_data_audit_parser.add_argument(
        "--allow-presentation-edits", action="store_true"
    )
    save_spec_parser = subparsers.add_parser(
        "save-spec", help="Generate a VSZ from a SciPlot Veusz spec."
    )
    save_spec_parser.add_argument("document", type=Path)
    save_spec_parser.add_argument("spec", type=Path)
    inspect_state_parser = subparsers.add_parser(
        "inspect-document-state",
        help="Reopen a VSZ and materialize its widget settings.",
    )
    inspect_state_parser.add_argument("document", type=Path)
    inspect_state_parser.add_argument(
        "--font-evidence", action="store_true",
        help="Include read-only requested-font and Qt screen-match preflight evidence.",
    )
    inspect_state_parser.add_argument("--legacy-custody", action="store_true",
                                      help="Require the saved legacy document's real linked originals.")
    legacy_xy_parser = subparsers.add_parser("inspect-legacy-xy", help="Read one convertible saved XY plot.")
    legacy_xy_parser.add_argument("document", type=Path)
    preview_parser = subparsers.add_parser(
        "preview-document", help="Render the exact saved first page as a PNG."
    )
    preview_parser.add_argument("document", type=Path)
    preview_parser.add_argument("--out", required=True, type=Path)
    edit_parser = subparsers.add_parser(
        "edit-document", help="Apply a safe native setting batch to a new candidate."
    )
    edit_parser.add_argument("document", type=Path)
    edit_parser.add_argument("--changes", required=True, type=Path)
    edit_parser.add_argument("--output-document", required=True, type=Path)
    edit_parser.add_argument("--preview-png", required=True, type=Path)
    edit_parser.add_argument("--audit-spec", type=Path)
    validation_parser = subparsers.add_parser("validate-document-settings", allow_abbrev=False,
        help="Validate a complete setting batch in an isolated document without saving or previewing.")
    validation_parser.add_argument("document", type=Path)
    validation_parser.add_argument("spec", type=Path)
    validation_parser.add_argument("--changes", required=True, type=Path)
    annotation_parser = subparsers.add_parser("edit-annotations")
    annotation_parser.add_argument("document", type=Path)
    annotation_parser.add_argument("spec", type=Path)
    annotation_parser.add_argument("--operations", required=True, type=Path)
    annotation_parser.add_argument("--figure-id", required=True)
    annotation_parser.add_argument("--output-document", required=True, type=Path)
    annotation_parser.add_argument("--output-spec", required=True, type=Path)
    annotation_parser.add_argument("--preview-png", required=True, type=Path)
    annotation_parser.add_argument("--audit-candidate", action="store_true")
    migrate_unit_labels_parser = subparsers.add_parser(
        "migrate-unit-labels",
        help="Normalize visible unit labels in an existing Veusz document.",
    )
    migrate_unit_labels_parser.add_argument("document", type=Path)
    for command in ("transfer-styles", "preview-transfer-styles"):
        transfer_parser = subparsers.add_parser(command, help="Copy compatible native styles between source revisions.")
        for name in ("previous", "current", "previous_spec", "current_spec"):
            transfer_parser.add_argument(name, type=Path)
        if command == "preview-transfer-styles":
            transfer_parser.add_argument("--output-document", required=True, type=Path)
            transfer_parser.add_argument("--output-spec", required=True, type=Path)
    managed_compile = subparsers.add_parser("compile-plot-ir")
    managed_compile.add_argument("ir", type=Path)
    managed_compile.add_argument("document", type=Path)
    managed_compile.add_argument("--preview", type=Path)
    panel = subparsers.add_parser("render-panel-pdf")
    panel.add_argument("ir", type=Path)
    panel.add_argument("pdf", type=Path)
    panel.add_argument("--tiff-300", type=Path)
    panel.add_argument("--document", type=Path)
    managed_inspect = subparsers.add_parser("inspect-plot-ir")
    managed_inspect.add_argument("ir", type=Path)
    managed_inspect.add_argument("document", type=Path)
    managed_inspect.add_argument("--preview", type=Path)
    return parser


def _execute(argv: list[str] | None = None) -> int:
    supplied = argv if argv is not None else sys.argv[1:]
    if supplied and supplied[0] == "validate-document-settings":
        from sciplot_core.native_process.protocol import validate_request

        validate_request({"id": "native-setting-validation", "argv": supplied})
    args = _build_parser().parse_args(argv)
    from sciplot_core.foundation.source_locations import resolve_source_path
    from sciplot_core.project_store.native_artifacts import require_native_artifact_command, resolve_native_artifact

    require_native_artifact_command(argv if argv is not None else sys.argv[1:])

    # Only explicit read arguments are relocated. Outputs and all serialized
    # scientific paths inside saved specs stay untouched.
    for name in ("document", "spec", "request", "ir", "previous", "current", "previous_spec",
                 "current_spec", "changes", "operations", "audit_spec"):
        value = getattr(args, name, None)
        if value is not None:
            if name == "document" and args.command in {"save-spec", "compile-plot-ir"}:
                if args.command == "compile-plot-ir":
                    setattr(args, name, resolve_native_artifact(value, role=name, output=True))
                else:
                    from sciplot_core.project_store.runtime import resolve_runtime_output_path

                    setattr(args, name, resolve_runtime_output_path(value))
            else:
                setattr(args, name, resolve_native_artifact(value, role=name))
    if args.command == "render-panel-pdf":
        args.pdf = resolve_native_artifact(args.pdf, role="pdf", output=True)
        if args.tiff_300 is not None:
            args.tiff_300 = resolve_native_artifact(args.tiff_300, role="tiff", output=True)
    if args.command in {"compile-plot-ir", "inspect-plot-ir"} and args.preview is not None:
        args.preview = resolve_native_artifact(args.preview, role="preview", output=True)
    elif args.command == "preview-document":
        args.out = resolve_native_artifact(args.out, role="out", output=True)
    if hasattr(args, "documents"):
        args.documents = [resolve_source_path(path) for path in args.documents]
    if args.command == "font-families":
        from sciplot_core.veusz_worker.font_catalog import font_families

        payload = font_families()
    elif args.command == "compile-plot-ir":
        from sciplot_core.veusz_worker.managed import compile_plot_ir

        payload = compile_plot_ir(args.ir, args.document, args.preview)
    elif args.command == "render-panel-pdf":
        from sciplot_core.veusz_worker.managed import render_panel_pdf

        payload = render_panel_pdf(args.ir, args.pdf, tiff_300=args.tiff_300, document=args.document)
    elif args.command == "inspect-plot-ir":
        from sciplot_core.veusz_worker.managed import inspect_plot_ir

        payload = inspect_plot_ir(args.ir, args.document, preview=args.preview)
    elif args.command == "export":
        payload = export_request(args.request, formats=_split_formats(args.formats))
    elif args.command == "export-document":
        from sciplot_core.studio_core.export_execution import optional_export_arguments

        payload = export_document(
            args.document,
            formats=_split_formats(args.formats),
            output_dir=args.out,
            **optional_export_arguments(audit_spec_path=args.audit_spec, exact_scalar_grid=args.exact_scalar_grid),
        )
    elif args.command == "audit-documents":
        payload = audit_documents(args.documents)
    elif args.command == "audit-spec-data":
        payload = audit_spec_data(
            args.document,
            args.spec,
            check_presentation=not args.allow_presentation_edits,
        )
    elif args.command == "inspect-document-state":
        options = {key:True for key,value in (("include_font_evidence",args.font_evidence),
                                              ("legacy_custody",args.legacy_custody)) if value}
        payload = inspect_document_state(args.document,**options)
    elif args.command == "inspect-legacy-xy":
        from sciplot_core.veusz_worker.legacy_xy import inspect_legacy_xy

        payload = inspect_legacy_xy(args.document)
    elif args.command == "preview-document":
        from sciplot_core.veusz_worker.document_edit import preview_document

        payload = preview_document(args.document, output_png=args.out)
    elif args.command == "validate-document-settings":
        from sciplot_core.veusz_worker.document_edit import validate_document_settings

        payload = validate_document_settings(args.document, args.spec, args.changes)
    elif args.command == "edit-document":
        from sciplot_core.veusz_worker.document_edit import edit_document

        payload = edit_document(
            args.document, json.loads(args.changes.read_text(encoding="utf-8")),
            output_document=args.output_document, preview_png=args.preview_png,
        )
    elif args.command == "edit-annotations":
        from sciplot_core.veusz_worker.annotations import edit_native_annotations

        payload = edit_native_annotations(
            args.document, args.spec, json.loads(args.operations.read_text()),
            figure_id=args.figure_id, output_document=args.output_document,
            output_spec=args.output_spec, preview_png=args.preview_png,
        )
    elif args.command == "migrate-unit-labels":
        payload = migrate_unit_labels(args.document)
    elif args.command in {"transfer-styles", "preview-transfer-styles"}:
        from sciplot_core.veusz_worker.style_transfer import transfer_document_styles

        output = ({"output_document": args.output_document, "output_spec": args.output_spec}
                  if args.command == "preview-transfer-styles" else {})
        payload = transfer_document_styles(args.previous, args.current, args.previous_spec, args.current_spec, **output)
    else:
        payload = save_spec(args.document, args.spec)
    if (args.command == "edit-document" and args.audit_spec is not None) or (
        args.command == "edit-annotations" and args.audit_candidate
    ):
        from sciplot_core.source_coverage.document_audit import (
            _audit_exact_document_data,
        )

        payload["document_audit"], _ = _audit_exact_document_data(
            document_path=args.output_document,
            spec_path=args.audit_spec if args.command == "edit-document" else args.output_spec,
            check_presentation=False, audit_runner=audit_spec_data,
        )
    print(json.dumps(json_safe(payload), indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Keep native traceback and typed domain rejection on the same transport."""
    import sys
    import traceback

    from sciplot_core.plot_document import DocumentError

    try:
        arguments = sys.argv[1:] if argv is None else argv
        if arguments[:1] == ["--project-runtime"]:
            from sciplot_core.project_store.worker_binding import worker_project_runtime

            if len(arguments) < 5 or arguments[3] != "--":
                raise ValueError("Invalid closed native project locator arguments.")
            reference = {"path": arguments[1], "sha256": arguments[2]}
            with worker_project_runtime(reference, arguments[4:]):
                return _execute(arguments[4:])
        return _execute(arguments)
    except DocumentError as exc:
        traceback.print_exc()
        print(json.dumps({"kind": "sciplot_worker_failure", "version": 1,
                          "reason_code": exc.reason_code, "message": str(exc),
                          "issues": exc.issues, "repair": exc.repair}, ensure_ascii=False), file=sys.stderr)
        return 1
