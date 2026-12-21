"""MCP over stdio. Stdout belongs exclusively to JSON-RPC."""

from contextlib import redirect_stdout
import json
import sys

from sciplot_core import __version__
from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from sciplot_core.plot_backends.managed import Renderer
from . import handle


def tool(name, description, properties=None, required=()):
    schema = dict(type="object", properties=properties or {}, additionalProperties=False)
    if required:
        schema["required"] = list(required)
    return dict(name="sciplot_" + name, description=description, inputSchema=schema)


STRING = dict(type="string")
OBJECT = dict(type="object")
ROWS = dict(type="array", items=OBJECT)
TOOLS = [
    tool(
        "study_brief",
        "Read active panel, panel_notes, panel_pins (normalized x/y from top left), locks, samples, drift and pending proposals.",
    ),
    tool(
        "study_impact",
        "Trace one dependency through tables, panels, reviews and locks.",
        dict.fromkeys(("raw_id", "script_id", "table", "sample_id", "panel"), STRING),
    ),
    tool(
        "study_register",
        "Register raw [{id,path,kind,note}] and scripts [{id,path,inputs,outputs}].",
        dict(raw=ROWS, scripts=ROWS),
    ),
    tool(
        "study_propose",
        "Submit for review. Create with paper and figures, adjust with edits by panel, "
        "revise with refresh or profiles, or supply the complete grid of {id,title,panels}.",
        dict(
            kind=dict(type="string", enum=["create", "adjust", "revise", "grid"]),
            title=STRING,
            agent=STRING,
            note=STRING,
            base_generation=dict(type=["string", "null"]),
            paper=OBJECT,
            figures=ROWS,
            edits=OBJECT,
            grid_target=STRING,
            grid=ROWS,
            refresh=ROWS,
            steps=ROWS,
            profiles=ROWS,
            request=OBJECT,
        ),
        ["kind"],
    ),
    tool(
        "panel_inspect",
        "Read axes, legend and layers. Optional watch such as {s1:[{i:0}]}.",
        dict(panel=STRING, watch=OBJECT),
        ["panel"],
    ),
    tool("rules_catalog", "List available material plotting rules and units."),
]
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def call(path, worker, params):
    name = params.get("name")
    if name not in {t["name"] for t in TOOLS}:
        raise ValueError("Unknown tool.")
    args = params.get("arguments", {})
    from sciplot_core.cli.entrypoint import _failure
    from sciplot_core.rendering_contract.quantities import catalog

    try:
        op = name.split("_")[-1]
        result = catalog() if op == "catalog" else handle(path, {**args, "op": op}, renderer=worker)
        failed = False
    except Exception as exc:
        result = _failure(exc)
        failed = True
    return dict(
        content=[dict(type="text", text=json.dumps(result, ensure_ascii=False))], isError=failed
    )


def reply(path, worker, msg):
    response = dict(jsonrpc="2.0", id=msg.get("id") if isinstance(msg, dict) else None)

    def error(code, message):
        return dict(**response, error=dict(code=code, message=message))

    if (
        not isinstance(msg, dict)
        or msg.get("jsonrpc") != "2.0"
        or not isinstance(msg.get("method"), str)
    ):
        return error(-32600, "Invalid request")
    if "id" not in msg:
        return None
    method, params = msg["method"], msg.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Invalid params")
    if method == "initialize":
        version = params.get("protocolVersion")
        result = dict(
            protocolVersion=version if version in VERSIONS else VERSIONS[0],
            serverInfo=dict(name="sciplot", version=__version__),
            capabilities=dict(tools={}),
        )
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = dict(tools=TOOLS)
    elif method == "tools/call":
        try:
            result = call(path, worker, params)
        except (TypeError, ValueError) as exc:
            return error(-32602, str(exc))
    else:
        return error(-32601, "Method not found")
    return dict(**response, result=result)


def serve(path):
    source, out = sys.stdin.buffer, sys.stdout.buffer
    with redirect_stdout(sys.stderr), Renderer() as worker:
        while line := source.readline():
            if not line.strip():
                continue
            header = line.lower().startswith(b"content-length:")
            try:
                if header:
                    size = int(line.split(b":", 1)[1])
                    if size < 0:
                        raise ValueError("Invalid length.")
                    while source.readline().strip():
                        pass
                    line = source.read(size)
                response = reply(path, worker, decode_json(line))
            except ValueError:
                response = dict(
                    jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error")
                )
            if response is not None:
                raw = encode_json_line(response)
                if header:
                    raw = raw.rstrip()
                    out.write(f"Content-Length: {len(raw)}\r\n\r\n".encode())
                out.write(raw)
                out.flush()
    return 0
