"""Independent register/dispatch helper for the public ``task paper`` entry."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def register_paper_commands(task_actions: Any) -> None:
    parser = task_actions.add_parser("paper", help="Review and deliver exact selected pages, placed panels, and figures from a .sciplot or saved projects in paper order.")
    actions = parser.add_subparsers(dest="paper_action", required=True)
    for name in ("capabilities", "start", "inspect", "resume", "approve", "cancel"):
        action = actions.add_parser(name)
        action.add_argument("--json", action="store_true")
        if name == "capabilities":
            action.add_argument("--project", type=Path, help="Read a selected figure's exact current version.")
            action.add_argument("--figure", help="Exact plot ID or registered figure ID; required with --project.")
        elif name == "start":
            selection = action.add_mutually_exclusive_group(required=True)
            selection.add_argument("--request", type=Path,
                                   help="Exact ordered review JSON. For a placed panel use kind=panel, expected_page and its saved panel_id. To retain unchanged released page or measured panel artifacts from named or moved issues, give reuse_issues and explicit per-item reuse_from.")
            selection.add_argument("--group", type=Path, help="Freeze the current ordered group figures locally.")
            action.add_argument("--paper-dir", type=Path, required=True)
            action.add_argument("--out", type=Path, help="New output directory; required with --group.")
            action.add_argument("--title", help="Optional title for --group selection.")
            group_selection = action.add_mutually_exclusive_group()
            group_selection.add_argument("--item-id", action="append", dest="item_ids", help="Select all figures from each item in this order.")
            group_selection.add_argument("--figure", action="append", nargs=2, dest="figure_refs", metavar=("ITEM_ID", "FIGURE_ID"),
                                         help="Select one registered figure from a group item. Repeat in paper order.")
        else:
            action.add_argument("target", type=Path)
            if name in {"approve", "cancel"}:
                action.add_argument("--review-id", required=True, help="Exact review ID from task paper start.")
            if name in {"inspect", "approve"}:
                action.add_argument("--project-file", type=Path, help="Explicit .sciplot location for checking the same held selection, if moved.")


def dispatch_paper(args: Any) -> int:
    from sciplot_core.task_papers import paper_capabilities, start_paper, inspect_paper, resume_paper

    if args.paper_action == "capabilities":
        result = paper_capabilities(project=args.project, figure_id=args.figure)
    elif args.paper_action == "start":
        if args.group is not None:
            from sciplot_core.task_paper_selection import start_group_paper

            if args.out is None:
                raise ValueError("--group requires a new --out directory.")
            result = start_group_paper(args.group, paper_dir=args.paper_dir, out=args.out,
                                      title=args.title, item_ids=args.item_ids, figure_refs=args.figure_refs)
        else:
            if any(value is not None for value in (args.out, args.title, args.item_ids, args.figure_refs)):
                raise ValueError("--out/--title/--item-id/--figure select a current --group; explicit requests retain their closed wire contract.")
            request = args.request.expanduser().resolve()
            result = start_paper(json.loads(request.read_text(encoding="utf-8")), paper_dir=args.paper_dir, base_dir=request.parent)
    elif args.paper_action == "inspect":
        result = inspect_paper(args.target, project_file=args.project_file)
    elif args.paper_action in {"approve", "cancel"}:
        from sciplot_core.task_papers import approve_paper, cancel_paper

        result = (approve_paper(args.target, args.review_id, project_file=args.project_file)
                  if args.paper_action == "approve" else cancel_paper(args.target, args.review_id))
    else:
        result = resume_paper(args.target)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get("status") in {"blocked", "quality_blocked", "partial", "pending", "running"} else 0


def main() -> int:
    """Runnable equivalent while the shared task CLI composes this helper."""
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="task_action", required=True)
    register_paper_commands(actions)
    args = parser.parse_args()
    try:
        return dispatch_paper(args)
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "blocked", "reason_code": getattr(exc, "reason_code", "paper_request_failed"), "message": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
