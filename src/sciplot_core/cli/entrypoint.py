"""Small local control surface; no service or prior task directory required."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys

from sciplot_core.foundation.strict_json import decode_json, encode_json_line


class UsageError(ValueError):
    reason_code = "invalid_arguments"


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(f"{self.prog}: {message}")


def commands(*, machine=False):
    parser = (Parser if machine else argparse.ArgumentParser)(prog="sciplot", allow_abbrev=False)
    cmds = parser.add_subparsers(dest="action", required=True)

    def sub(name):
        return cmds.add_parser(name, allow_abbrev=False, argument_default=argparse.SUPPRESS)

    sub("mcp").add_argument("path", nargs="?", default=None)
    connect = sub("connect")
    connect.add_argument(
        "--client", choices=["claude", "claude-code", "codex", "antigravity", "cursor", "all"]
    )
    connect.add_argument("--print", dest="preview", action="store_true")
    sub("rebuild").add_argument("path", nargs="?", default=".")
    study = sub("study")
    study.add_argument("path", nargs="?", default=None)
    mode = study.add_mutually_exclusive_group()
    mode.add_argument("--request")
    mode.add_argument("--serve", action="store_true")
    workbench = cmds.add_parser("serve", aliases=["workbench"], allow_abbrev=False)
    workbench.add_argument("path", nargs="?")
    operation = workbench.add_mutually_exclusive_group()
    for mode in ("daemon", "status", "stop"):
        operation.add_argument("--" + mode, dest="mode", action="store_const", const=mode)
    for entry in (study, workbench):
        entry.add_argument("--port", type=int, default=argparse.SUPPRESS)
        entry.add_argument("--no-open", action="store_true", default=argparse.SUPPRESS)
    rules = sub("rules")
    for option in ("domain", "query", "rule-id", "archetype", "category"):
        rules.add_argument("--" + option)
    sub("doctor")
    return parser


def request_data(source):
    obj = decode_json(
        sys.stdin.buffer.read() if source == "-" else Path(source).expanduser().read_bytes()
    )
    if not isinstance(obj, dict):
        raise ValueError("A request must be a JSON object.")
    return obj


def run(action, opts):
    if action in ("serve", "workbench"):
        from sciplot_core.study.daemon import manage

        return manage(**opts)
    if action == "connect":
        from sciplot_core.study.connect import connect

        return connect(**opts)
    if action in ("study", "rebuild"):
        from sciplot_core.study import handle

        if action == "rebuild":
            return handle(opts["path"], dict(op="rebuild"))
        source = opts.get("request", "{}")
        request = decode_json(source) if source.lstrip().startswith("{") else request_data(source)
        return handle(opts["path"], request)
    if action == "rules":
        if opts:
            from sciplot_core.study.mcp import json_request

            return json_request(None, None, "rules_catalog", opts)
        from sciplot_core.rendering_contract.domains import using

        from sciplot_core.policy.visual_identity import FIELD_PALETTES

        with using({}, local=True) as catalog:
            return {
                **catalog,
                "field_palettes": list(FIELD_PALETTES),
                "custom_field_palette": {
                    "id": "project_id",
                    "colors": ["#123456", "#FEDCBA"],
                    "reverse": False,
                },
            }
    if action == "doctor":
        from sciplot_core.current.runtime import doctor

        return doctor()
    raise ValueError("Unsupported action.")


def _failure(exc):
    code = getattr(exc, "reason_code", None)
    if not code:
        code = next(
            (
                value
                for cls, value in (
                    (FileNotFoundError, "missing_file"),
                    (FileExistsError, "output_exists"),
                    (PermissionError, "permission_denied"),
                    (OSError, "io_error"),
                    ((ValueError, TypeError, KeyError), "invalid_request"),
                )
                if isinstance(exc, cls)
            ),
            "request_failed",
        )
    message = f"Missing field or identifier: {exc}" if isinstance(exc, KeyError) else str(exc)
    result = dict(ok=False, reason_code=code, message=message, issues=getattr(exc, "issues", []))
    for key in (
        "step",
        "skipped_steps",
        "state",
        "generation",
        "panel",
        "delivery",
        "manifest_sha256",
    ):
        if (value := getattr(exc, key, None)) is not None:
            result[key] = value
    if result.get("state") == "already_current":
        result["next_action"] = "check_current_result"
    elif code in {"project_conflict", "project_sync_failed"}:
        result["next_action"] = "reopen_project"
    elif code == "native_layout_conflict":
        result["next_action"] = "revise_layout"
    elif code == "statistics_pending":
        result["next_action"] = "review_statistics"
    elif code == "output_exists":
        result["next_action"] = "choose_new_directory"
    if result.get("issues"):
        from sciplot_core.study.diagnostics import limit, safe_text

        result["message"] = safe_text(message, 1600)
        limit(result)
    return result


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    machine = "--json" in args
    if machine:
        args.remove("--json")
    try:
        opts = vars(commands(machine=machine).parse_args(args))
        if (
            opts.pop("serve", False)
            or opts["action"] in {"serve", "workbench"}
            and not opts.get("mode")
        ):
            from sciplot_core.study.server import serve

            if opts.pop("action") == "study" and opts["path"] is None:
                opts["path"] = "."
            opts.pop("mode", None)
            return serve(**opts)
        if opts["action"] == "mcp":
            from sciplot_core.study.mcp import serve

            return serve(opts["path"])
        # Reserve stdout for the machine reply. Some readers (e.g. xlrd)
        # bind their diagnostics stream at import time inside run().
        with redirect_stdout(sys.stderr):
            result = run(opts.pop("action"), opts)
        line = encode_json_line({"ok": True, **result})
    except KeyboardInterrupt:
        print(
            json.dumps(
                dict(
                    ok=False,
                    reason_code="cancelled",
                    message="Cancelled. Recheck the project or output before retrying.",
                    issues=[],
                    next_action="check_current_result",
                )
            )
        )
        return 130
    except Exception as exc:
        print(json.dumps(_failure(exc), ensure_ascii=False, default=str, allow_nan=False))
        return 2 if isinstance(exc, UsageError) else 1
    sys.stdout.buffer.write(line)
    return 0
