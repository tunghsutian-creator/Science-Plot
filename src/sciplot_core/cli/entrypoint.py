"""Small local control surface; no service or prior task directory required."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from sciplot_core.current import service
from sciplot_core.rendering_contract.quantities import catalog
from sciplot_core.foundation.strict_json import decode_json


def commands():
    parser = argparse.ArgumentParser(prog="sciplot", allow_abbrev=False)
    cmds = parser.add_subparsers(dest="action", required=True)

    def sub(name):
        return cmds.add_parser(
            name, allow_abbrev=False, argument_default=argparse.SUPPRESS
        )

    sub("rules")
    sub("doctor")
    create = sub("create")
    create.add_argument("source", nargs="?")
    create.add_argument("--rule", "--rule-id", dest="rule_id")
    for key in (
        "request",
        "project-file",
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
    create.add_argument("--line-width-pt", type=float)
    for key in ("line-only", "legend", "stack"):
        create.add_argument("--" + key, action=argparse.BooleanOptionalAction)

    def project_action(action):
        cmd = sub(action)
        cmd.add_argument("path")
        cmd.add_argument("--plot-id", "--figure", "--figure-id", dest="plot_id")
        return cmd

    project_action("open").add_argument("--scope", choices=["summary", "full"])
    edit = sub("intent")
    edit.add_argument("path")
    edit.add_argument("--request", required=True)
    export = project_action("export")
    export.add_argument("--revision", type=int)
    export.add_argument("--expected-generation")
    export.add_argument("--output-dir", required=True)
    export.add_argument("--tiff", action="store_true")
    return parser


def request_data(source):
    obj = decode_json(
        sys.stdin.buffer.read()
        if source == "-"
        else Path(source).expanduser().read_bytes()
    )
    if not isinstance(obj, dict):
        raise ValueError("A request must be a JSON object.")
    return obj


def run(action, opts):
    if action == "rules":
        return catalog()
    if action == "doctor":
        from sciplot_core.current.runtime import doctor

        return doctor()
    if action == "create":
        if "request" in opts:
            payload = request_data(opts.pop("request"))
            if set(opts) & set(payload):
                raise ValueError("Specify each option only once.")
            opts.update(payload)
        if "source" in opts and not {"project_file", "append_to"} & opts.keys():
            opts["project_file"] = str(Path(opts["source"]).with_suffix(".sciplot"))
        return service.create(opts)
    if action == "open":
        full = opts.pop("scope", "summary") == "full"
        return service.inspect(**opts, full=full)
    if action == "intent":
        return service.intent(opts["path"], request_data(opts["request"]))
    if action == "export":
        return service.export(**opts)
    raise ValueError("Unsupported action.")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if "--json" in args:
        args.remove("--json")
    if args[:1] in (["task"], ["plot"]):
        args = args[1:]
    opts = vars(commands().parse_args(args))
    try:
        result = run(opts.pop("action"), opts)
        print(json.dumps({"ok": True, **result}, ensure_ascii=False, allow_nan=False))
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "reason_code": getattr(exc, "reason_code", "request_failed"),
                    "message": str(exc),
                    "issues": getattr(exc, "issues", []),
                },
                ensure_ascii=False,
                default=str,
            )
        )
        return 1
