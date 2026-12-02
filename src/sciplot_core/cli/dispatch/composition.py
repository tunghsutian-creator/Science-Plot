"""Thin CLI conversion into the shared local assembly owner."""

import json
from pathlib import Path
from typing import Any

from sciplot_core.cli.value_io import _print_json


def _json_argument(value: str) -> Any:
    if value.startswith("@"):
        value = Path(value[1:]).expanduser().read_text(encoding="utf-8")
    return json.loads(value)


def _archive_request(args: Any) -> dict[str, Any]:
    from sciplot_core.panel_assembly.errors import AssemblyError

    request = {"action": args.compose_action, "project_file": str(args.project_file)}
    if getattr(args, "page", None) is not None:
        request["page_id"] = args.page
    if getattr(args, "project_id", None) is not None:
        request["expected_project_id"] = args.project_id
    if args.compose_action == "archive-review":
        payload = _json_argument(args.request)
        if not isinstance(payload, dict) or set(payload) != {"expected_project_id", "expected_generation", "edit", "formats"}:
            raise AssemblyError("assembly_request_invalid", "Use the exact fields for a local archive review request.")
        request.update(payload)
    elif args.compose_action == "archive-preview":
        request.update(expected_revision=args.expected_revision, expected_generation=args.expected_generation)
        if args.source_policy is not None:
            request["source_policy"] = args.source_policy
    elif args.compose_action == "archive-confirm":
        request.update(review_id=args.review_id, mode=args.mode)
        if args.out is not None:
            request["out"] = str(args.out)
    elif args.compose_action == "archive-save":
        spec = _json_argument(args.spec)
        if not isinstance(spec, dict) or set(spec) != {"grid", "panels"}:
            raise AssemblyError("assembly_request_invalid", "The layout spec must contain exactly grid and panels.")
        request.update(spec, expected_revision=args.expected_revision, plan_only=args.plan)
    elif args.compose_action == "archive-apply":
        request.update(expected_revision=args.expected_revision, operations=_json_argument(args.operations))
    elif args.compose_action in {"archive-export-pdf", "archive-export-source-data"}:
        request.update(expected_revision=args.expected_revision, out=str(args.out))
        if args.source_policy is not None:
            request["source_policy"] = args.source_policy
        if args.expected_generation is not None:
            request["expected_generation"] = args.expected_generation
        if args.compose_action == "archive-export-source-data" and args.formats is not None:
            request["formats"] = [item.strip() for item in args.formats.split(",")]
    return request


def dispatch_composition(args: Any) -> int | None:
    if args.command != "compose":
        return None
    if args.compose_action == "open":
        from sciplot_core.panel_assembly.errors import AssemblyError

        raise AssemblyError(
            "manual_composer_retired",
            "manual_composer_retired: The manual composition workbench has been retired. "
            "Ask your AI client to use sciplot compose capabilities --json, then "
            "compose new/inspect/apply/export with the current layout revision. "
            "This command does not inspect or change a layout.",
        )
    from sciplot_core.panel_assembly.service import compose, composition_capabilities

    if args.compose_action == "capabilities":
        _print_json(composition_capabilities())
        return 0
    if args.compose_action.startswith("archive-"):
        _print_json(compose(_archive_request(args)))
        return 0
    request: dict[str, Any] = {"action": args.compose_action, "layout": str(args.layout)}
    if args.compose_action == "new":
        request.update(rows=args.rows, columns=args.columns, width_mm=args.width_mm, height_mm=args.height_mm)
    elif args.compose_action == "apply":
        request.update(operations=_json_argument(args.operations), expected_revision=args.expected_revision)
    elif args.compose_action == "inspect":
        request["check_sources"] = args.check_sources
    elif args.compose_action == "export":
        request.update(out=str(args.out), dpi=args.dpi)
    elif args.compose_action == "export-pdf":
        request["out"] = str(args.out)
    result = compose(request)
    _print_json(result)
    return 0 if result.get("status") not in {"blocked", "failed", "needs_revision"} else 1
