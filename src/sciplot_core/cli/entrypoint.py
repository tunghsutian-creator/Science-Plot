"""Small local control surface; no service or prior task directory required."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout, closing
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
    study.add_argument("path", nargs="?", default=".")
    mode = study.add_mutually_exclusive_group()
    mode.add_argument("--request")
    mode.add_argument("--serve", action="store_true")
    workbench = cmds.add_parser("serve", aliases=["workbench"], allow_abbrev=False)
    workbench.add_argument("path", nargs="?")
    for entry in (study, workbench):
        entry.add_argument("--port", type=int, default=argparse.SUPPRESS)
        entry.add_argument("--no-open", action="store_true", default=argparse.SUPPRESS)
    sub("rules")
    sub("doctor")
    ai = sub("ai")
    ai.epilog = (
        'Open a panel with {"op":"open","panel":"Fig2b"}. '
        "Use the returned ref and layer with zero-based indices. "
        '{"op":"get","ref":"R","watch":{"s1":[{"i":0}]}}'
    )
    ai.add_argument("path")
    mode = ai.add_mutually_exclusive_group(required=True)
    mode.add_argument("--request")
    mode.add_argument("--stream", action="store_true")
    create = sub("create")
    create.add_argument("source", nargs="?")
    create.add_argument("--rule", "--rule-id", dest="rule_id")
    from sciplot_core.current.panel import PANEL_SIZES

    create.add_argument("--sample-id")
    create.add_argument("--panel-size", choices=tuple(PANEL_SIZES))
    create.add_argument("--interval-style", choices=("auto", "errorbar", "band"))
    create.add_argument("--series-role", choices=("data", "fit"))
    create.add_argument("--reference-lines", type=decode_json)
    for key in (
        "request",
        "project-file",
        "publish-to",
        "style-from",
        "append-to",
        "expected-generation",
        "sheet",
        "x",
        "y",
        "z",
        "low",
        "high",
        "x-quantity",
        "y-quantity",
        "x-unit",
        "y-unit",
        "z-unit",
        "x-label",
        "y-label",
        "x-scale",
        "y-scale",
        "label",
        "name",
        "script",
        "sha256",
        "marks",
        "endotherm",
    ):
        create.add_argument("--" + key)
    for key in ("unit-row", "sample-row", "legend-columns", "marker-every"):
        create.add_argument("--" + key, type=int)
    for key in (
        "line-width-pt",
        "marker-size-pt",
        "bar-panel-fraction",
        "min-width-mm",
    ):
        create.add_argument("--" + key, type=float)
    for key in ("x-padding", "y-padding", "phase-range-deg"):
        create.add_argument("--" + key, type=float, nargs=2)
    for key in ("line-only", "legend", "stack"):
        create.add_argument("--" + key, action=argparse.BooleanOptionalAction)

    def project_action(action):
        cmd = sub(action)
        cmd.add_argument("path")
        cmd.add_argument("--plot-id", "--figure", "--figure-id", dest="plot_id")
        return cmd

    project_action("open").add_argument("--scope", choices=["index", "summary", "full"])
    sub("samples").add_argument("path")
    binding = sub("bind")
    binding.add_argument("path")
    binding.add_argument("--request", required=True)
    impact = sub("impact")
    impact.add_argument("path")
    impact.add_argument("--sample-id", required=True)
    revise = sub("revise")
    revise.add_argument("path")
    revise.add_argument("--request", required=True)
    revise.add_argument("--publish-to")
    memory = sub("remember")
    memory.add_argument("path")
    memory.add_argument("--request", required=True)
    edit = sub("intent")
    edit.add_argument("path")
    edit.add_argument("--request", required=True)
    export = project_action("export")
    export.add_argument("--revision", type=int)
    export.add_argument("--expected-generation")
    export.add_argument("--output-dir", required=True)
    export.add_argument("--tiff", action="store_true")
    export.add_argument("--with-data", action="store_true")
    deliver = sub("deliver")
    deliver.add_argument("path")
    deliver.add_argument("--output-dir", required=True)
    deliver.add_argument("--expected-generation", required=True)
    selection = deliver.add_mutually_exclusive_group(required=True)
    selection.add_argument("--changed", action="store_true")
    selection.add_argument("--all", action="store_true", dest="all_plots")
    selection.add_argument("--plot-id", action="append", dest="plot_ids")
    deliver.add_argument("--since")
    deliver.add_argument("--baseline-sha256")
    deliver.add_argument("--workbook", action="store_true")
    deliver.add_argument("--tiff", action="store_true")
    book = sub("manuscript")
    book.add_argument("--request", required=True)
    operation = book.add_mutually_exclusive_group(required=True)
    operation.add_argument("--output-dir")
    operation.add_argument("--publish-to")
    operation.add_argument("--verify")
    book.add_argument("--expected-generation")
    book.add_argument("--since")
    book.add_argument("--manifest-sha256")
    audit = sub("check-workbook")
    audit.add_argument("path")
    audit.add_argument("--workbook", required=True)
    audit.add_argument("--request", required=True)
    verify = sub("verify")
    verify.add_argument("path")
    verify.add_argument("--delivery")
    verify.add_argument("--manifest-sha256")
    return parser


def request_data(source):
    obj = decode_json(
        sys.stdin.buffer.read() if source == "-" else Path(source).expanduser().read_bytes()
    )
    if not isinstance(obj, dict):
        raise ValueError("A request must be a JSON object.")
    return obj


def run(action, opts):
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
    if action == "ai":
        from sciplot_core.current.dialogue import handle

        return handle(opts["path"], request_data(opts["request"]))
    if action in {"create", "open", "export"}:
        from sciplot_core.current import service
    if action == "rules":
        from sciplot_core.rendering_contract.quantities import catalog

        from sciplot_core.policy.visual_identity import FIELD_PALETTES

        return {
            **catalog(),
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
    if action == "create":
        if "request" in opts:
            payload = request_data(opts.pop("request"))
            if set(opts) & set(payload):
                raise ValueError("Specify each option only once.")
            opts.update(payload)
        if "source" in opts and not {"project_file", "append_to", "publish_to"} & opts.keys():
            opts["project_file"] = str(Path(opts["source"]).with_suffix(".sciplot"))
        return service.create(opts)
    if action == "open":
        scope = opts.pop("scope", "summary")
        return service.inspect(**opts, full=scope == "full", index=scope == "index")
    if action in {"samples", "impact"}:
        from sciplot_core.current.samples import inventory

        return inventory(**opts)
    if action in {"bind", "revise", "remember", "intent"}:
        from sciplot_core.current.changes import run as change

        payload = request_data(opts["request"])
        if "publish_to" in opts:
            if "publish_to" in payload or payload.get("mode") != "plan":
                raise ValueError("Specify --publish-to once at planning time.")
            payload["publish_to"] = opts["publish_to"]
        return change(action, opts["path"], payload)
    if action == "manuscript":
        from sciplot_core.current import manuscript

        return manuscript.run(**opts)
    if action == "check-workbook":
        from sciplot_core.current.submission import audit

        return audit(opts["path"], opts["workbook"], request_data(opts["request"]))
    if action == "verify" and "delivery" not in opts:
        from sciplot_core.current.manuscript import verify_release

        return verify_release(**opts)
    if action in {"deliver", "verify"}:
        from sciplot_core.current.paper import deliver, verify

        return (deliver if action == "deliver" else verify)(**opts)
    if action == "export":
        return service.export(**opts)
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
    for key in ("step", "state", "generation", "panel", "delivery", "manifest_sha256"):
        if (value := getattr(exc, key, None)) is not None:
            result[key] = value
    if result.get("state") == "already_current":
        result["next_action"] = "check_current_result"
    elif code in {"project_conflict", "project_sync_failed"}:
        result["next_action"] = "reopen_project"
    elif code == "statistics_pending":
        result["next_action"] = "review_statistics"
    elif code == "output_exists":
        result["next_action"] = "choose_new_directory"
    return result


def _stream(path):
    """One response per input line. Keep independent requests usable after errors."""
    from sciplot_core.current.session import Session

    with closing(Session(path)) as session:
        for raw in sys.stdin.buffer:
            try:
                with redirect_stdout(sys.stderr):
                    result = session.request(decode_json(raw))
                line = encode_json_line(dict(ok=True, **result))
            except Exception as exc:
                line = encode_json_line(_failure(exc))
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
    return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    machine = "--json" in args
    if machine:
        args.remove("--json")
    if args[:1] in (["task"], ["plot"]):
        args = args[1:]
    try:
        opts = vars(commands(machine=machine).parse_args(args))
        if opts.pop("serve", False) or opts["action"] in {"serve", "workbench"}:
            from sciplot_core.study.server import serve

            opts.pop("action")
            return serve(**opts)
        if opts["action"] == "mcp":
            from sciplot_core.study.mcp import serve

            return serve(opts["path"])
        if opts.get("stream"):
            return _stream(opts["path"])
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
