"""Stdio front end for a single Codex turn. Only the evaluator owns the backend.

The host starts this file with an isolated Python interpreter. A private Unix
socket outside the study carries JSON-RPC, never Python objects. The parent
applies the same Trial policy as the external client and retains both directions.
"""

from copy import deepcopy
import json
import os
from pathlib import Path
import socket
from subprocess import DEVNULL, PIPE, Popen
import sys
from threading import Timer

ALLOWED = {
    "study_brief",
    "study_preflight",
    "study_discover",
    "table_inspect",
    "raw_inspect",
    "panel_inspect",
    "proposal_preview",
    "study_propose",
    "study_impact",
    "study_rebuild",
    "rules_catalog",
    "app",
    "domain_save",
    "study_register",
    "panel_recipe",
    "manuscript_ledger",
    "statistical_summary",
    "study_milestone",
}
CARD_FIELDS = {"action", "paper", "panel", "target", "view_cursor"}


PALETTE_FIELDS = {"action", "paper", "palette", "base_generation"}


def advertised(reply, *, palette=False, discover=False, preprocess=False):
    result = deepcopy(reply)
    specs = result["result"]["tools"]
    specs[:] = [t for t in specs if t["name"] in {"sciplot_" + k for k in ALLOWED}]
    if not discover:
        specs[:] = [spec for spec in specs if spec["name"] != "sciplot_study_discover"]
    for spec in specs:
        spec.pop("_meta", None)
        props = spec["inputSchema"]["properties"]
        if spec["name"] in {"sciplot_study_preflight", "sciplot_study_propose"}:
            # The public contract allows user-requested revisions. Here an independent
            # reviewer owns the draft until review finishes, even after a layout check.
            field = props["proposal_id"]
            props["proposal_id"] = dict(
                field,
                description=(
                    "While independent review is pending, end this turn and wait for the reviewer. "
                    "A ready preflight checks the draft without granting permission to revise it. "
                    + field["description"]
                ),
            )
        if spec["name"] == "sciplot_study_propose":
            spec["description"] += (
                " In this session the reviewer owns pending submissions. Inspect previews and"
                " wait for the reviewer before editing or resubmitting, even with proposal_id."
            )
        elif spec["name"] == "sciplot_app" and palette:
            spec["inputSchema"]["properties"] = {
                k: v for k, v in props.items() if k in PALETTE_FIELDS
            }
            props["action"]["enum"] = ["palette"]
            spec["inputSchema"]["required"] = ["action", "palette", "base_generation"]
            spec["description"] = (
                "Propose a built-in paper palette for review with the current generation. Does not accept."
            )
        elif spec["name"] == "sciplot_app":
            spec["inputSchema"]["properties"] = {k: v for k, v in props.items() if k in CARD_FIELDS}
            props["action"]["enum"] = ["derivation"]
            spec["inputSchema"]["required"] = ["action", "panel", "target"]
            spec["description"] = "Read a specimen card for a panel and target (derivation only)."
        elif spec["name"] == "sciplot_study_milestone":
            props["action"]["enum"] = ["list", "inspect"]
            spec["description"] = "List or inspect sealed submissions."
    if preprocess:
        from .raw_host import PYTHON

        specs.append(deepcopy(PYTHON))
    return result


def guard(name, args, root, *, palette=False, discovery_root=None):
    if name not in {"sciplot_" + k for k in ALLOWED} or not isinstance(args, dict):
        raise ValueError("Use the scoped SciPlot tools.")
    if args.get("paper", str(root)) != str(root):
        raise ValueError("Use the current synthetic study only.")
    if name == "sciplot_study_discover" and (
        discovery_root is None
        or args.get("roots") != [str(discovery_root)]
        or args.get("include_recent") is not False
    ):
        raise ValueError(
            "Only the supplied synthetic directory, with include_recent=false, may be inventoried."
        )
    if name == "sciplot_app":
        if palette:
            if args.get("action") != "palette" or args.keys() - PALETTE_FIELDS:
                raise ValueError("Only a palette proposal is permitted.")
        elif args.get("action") != "derivation" or args.keys() - CARD_FIELDS:
            raise ValueError("Reviewer only. The agent may only read derivation cards.")
        args["paper"] = str(root)
    if name == "sciplot_study_milestone" and args.get("action") not in ("list", "inspect"):
        raise ValueError("Read-only milestone access.")

    def walk(value):
        if isinstance(value, dict):
            if value.keys() & {"accept", "reject", "unlock", "lock"} or (
                any(
                    str(value.get(key))
                    in {"accept", "reject", "context", "plate", "unlock", "lock"}
                    for key in ("op", "action", "kind")
                )
            ):
                raise ValueError("Reviewer action denied.")
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(args)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def record(trial, request, response):
    params = request.get("params", {})
    result = response.get("result", response.get("error"))
    trial.payloads.extend([params, result])
    if getattr(trial, "trace", None):
        row = dict(
            turn=trial.row["turns"],
            request=request,
            response=response,
            request_tokens=trial.count(compact(params)),
            response_tokens=trial.count(compact(result)),
        )
        with os.fdopen(
            os.open(trial.trace, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600),
            "a",
            encoding="utf-8",
        ) as out:
            out.write(compact(row) + "\n")


def transport(trial, client, listener, server):
    from sciplot_core.foundation.strict_json import decode_json, encode_json_line

    def send(message):
        server.stdin.write(encode_json_line(message))
        server.stdin.flush()
        if "id" in message:
            line = server.stdout.readline()
            if not line:
                raise RuntimeError("SciPlot disconnected.")
            return decode_json(line)

    listener.settimeout(0.25)
    while client.poll() is None:
        try:
            channel, _ = listener.accept()
        except TimeoutError:
            continue
        with channel, channel.makefile("rb") as reader:
            for _ in range(128):
                raw = reader.readline(2**20 + 1)
                if not raw:
                    break
                if len(raw) > 2**20:
                    raise ValueError("Request exceeds 1 MiB.")
                request = decode_json(raw)
                if "id" not in request:
                    if request.get("method") == "notifications/initialized":
                        send(request)
                    continue
                if request.get("method") not in {"initialize", "ping", "tools/list", "tools/call"}:
                    reply = dict(
                        jsonrpc="2.0",
                        id=request["id"],
                        error=dict(code=-32601, message="Method not available"),
                    )
                else:
                    reply = trial.dispatch(request, send)
                    if request["method"] == "initialize":
                        reply["result"]["capabilities"] = {"tools": {}}
                channel.sendall(encode_json_line(reply))
            else:
                raise ValueError("Proxy message limit exceeded.")


def run_host(trial, cli, argv, env, folder, timeout):
    from .agent_external import stop

    # macOS limits Unix addresses to 103 bytes. Resolve each end relative
    # to its own cwd. The owning temporary directory has mode 0700.
    path = trial.root.parent / "review.sock"
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(os.path.relpath(path))
        listener.listen(1)
        try:
            with (
                (folder / "events.jsonl").open("wb") as out,
                (folder / "host.log").open("wb") as err,
                Popen(
                    [sys.executable, "-B", "-m", "benchmarks.sciplot_bench.raw_host", trial.root]
                    if trial.raw
                    else [cli, "mcp", trial.root],
                    stdin=PIPE,
                    stdout=PIPE,
                    stderr=err,
                    start_new_session=True,
                ) as server,
                Popen(
                    argv,
                    cwd=trial.root,
                    env=env,
                    stdin=DEVNULL,
                    stdout=out,
                    stderr=err,
                    start_new_session=True,
                ) as client,
            ):
                expired = []

                def abort():
                    expired.append(True)
                    stop(client)
                    stop(server)

                timer = Timer(timeout, abort)
                timer.start()
                try:
                    transport(trial, client, listener, server)
                    if expired:
                        raise TimeoutError("Codex turn timed out.")
                    if client.wait():
                        raise RuntimeError("Codex failed. Inspect the private host log.")
                finally:
                    timer.cancel()
                    stop(client)
                    stop(server)
        finally:
            path.unlink(missing_ok=True)
            if trial.raw:
                from sciplot_core.study import daemon

                assert Path.home() == trial.root.parent
                daemon.stop()
                assert not daemon.status()["running"]


def stdio(root):
    with socket.socket(socket.AF_UNIX) as channel:
        os.chdir(root)
        channel.connect("../review.sock")
        with channel.makefile("rb") as stream:
            for line in sys.stdin.buffer:
                channel.sendall(line)
                if "id" in json.loads(line):
                    reply = stream.readline()
                    if not reply:
                        raise RuntimeError("Reviewer disconnected.")
                    sys.stdout.buffer.write(reply)
                    sys.stdout.buffer.flush()


if __name__ == "__main__":
    stdio(Path(sys.argv[1]))
