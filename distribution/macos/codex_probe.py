"""Check actual scripted Codex transport, optionally against a qualified saved first figure."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from distribution.macos.codex_transport_receipt import (
    TransportReceipt, qualify_codex_connection, read_transport_receipt, verification_object,
)
from distribution.macos.first_figure_recovery import ProbeToolError, stop_probe_engine
from distribution.macos.identity import bundle_snapshot, content_digest, file_hash
from distribution.macos.mcp_probe import ToolCall, read_connection, training_preview_payload, verify_first_figure
from distribution.macos.welcome import connection_files


async def verify_codex(codex: Path, connection_directory: Path, command: Path, output: Path, *,
                       receipt: TransportReceipt | None = None) -> dict:
    read_connection(connection_directory, command)
    snippets = connection_files(command)
    config = (connection_directory / "codex-mcp.toml").read_text(encoding="utf-8")
    if config != snippets["codex-mcp.toml"]:
        raise ValueError("Use this application's unmodified Welcome Codex snippet")
    with TemporaryDirectory(prefix="sp-cdx-", dir="/tmp") as temporary:
        home = Path(temporary).resolve()
        socket = home / "engine.sock"
        (home / "config.toml").write_text(config + "[mcp_servers.sciplot.env]\n"
                                         f"SCIPLOT_ENGINE_SOCKET = {json.dumps(str(socket))}\n", encoding="utf-8")
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "CODEX_HOME": str(home),
               "QT_QPA_PLATFORM": "offscreen", "OPENAI_BASE_URL": "http://127.0.0.1:9/v1"}
        child = await asyncio.create_subprocess_exec(
            str(codex.resolve()), "app-server", "--stdio", "--strict-config", cwd=home, env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=4 << 20,
        )
        assert child.stdin is not None and child.stdout is not None
        request = 0

        async def send(message: dict) -> None:
            child.stdin.write(json.dumps(message).encode() + b"\n")
            await child.stdin.drain()

        async def rpc(method: str, params: dict) -> dict:
            nonlocal request
            request += 1
            await send({"id": request, "method": method, "params": params})
            async with asyncio.timeout(305):
                while line := await child.stdout.readline():
                    response = json.loads(line)
                    if response.get("id") == request:
                        if "error" in response:
                            raise RuntimeError(f"{method}: {response['error']}")
                        return response["result"]
            raise RuntimeError(f"Codex exited before answering {method}")

        try:
            identity = await rpc("initialize", {"clientInfo": {"name": "sciplot_smoke", "version": "1"}})
            if Path(identity["codexHome"]).resolve() != home:
                raise RuntimeError("Codex did not use the isolated configuration")
            await send({"method": "initialized"})
            session = await rpc("thread/start", {"cwd": str(home), "ephemeral": True})
            thread = session["thread"]

            def tool_call(thread_id: str) -> ToolCall:
                async def call(tool: str, arguments: dict) -> dict:
                    result = await rpc("mcpServer/tool/call", {
                        "threadId": thread_id, "server": "sciplot", "tool": tool, "arguments": arguments,
                    })
                    payload = result.get("structuredContent")
                    if not isinstance(payload, dict):
                        raise RuntimeError(f"{tool} did not return a structured result")
                    if result.get("isError"):
                        raise ProbeToolError(tool, payload)
                    if tool == "sciplot_read_result" and payload.get("mimeType") == "image/png":
                        images = [part["data"] for part in result["content"]
                                  if part.get("type") == "image" and part.get("mimeType") == "image/png"]
                        if len(images) != 1:
                            raise RuntimeError("The training preview did not return the actual PNG resource")
                        return training_preview_payload(payload, images[0])
                    return payload

                return call

            @asynccontextmanager
            async def reconnect():
                fresh = await rpc("thread/start", {"cwd": str(home), "ephemeral": True})
                yield tool_call(fresh["thread"]["id"])

            call = tool_call(thread["id"])
            if receipt is not None:
                published = output.resolve()
                published.mkdir()
                statuses = await rpc("mcpServerStatus/list", {"threadId": thread["id"]})
                servers = statuses["data"]
                if (len(servers) != 1 or servers[0]["name"] != "sciplot" or statuses.get("nextCursor") is not None):
                    raise RuntimeError("The isolated Codex configuration did not expose exactly one SciPlot server")
                result = await qualify_codex_connection(call, servers[0], receipt)
                result["codex_version"] = thread["cliVersion"]
                (published / "transport.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
                return result
            capabilities = await call("sciplot_capabilities", {})
            if capabilities.get("transport") != "mcp_stdio" or capabilities.get("model_configuration_required") is not False:
                raise RuntimeError("Codex did not connect to the bundled local SciPlot server")
            result = await verify_first_figure(
                call, output, reconnect=reconnect,
                claim="actual_codex_app_server_scripted_first_figure_without_model_turn",
            )
            result["recovery"]["transport_restart"] = {"claim": "fresh_codex_thread_same_app_server"}
            return {**result, "codex_version": thread["cliVersion"], "transport": "mcp_stdio"}
        finally:
            child.stdin.close()
            try:
                await asyncio.wait_for(child.wait(), timeout=5)
            except TimeoutError:
                child.kill()
                await child.wait()
            if socket.exists():
                # A restarted isolated app-server may leave the plot engine
                # behind; retire only the exact socket allocated above.
                await asyncio.to_thread(_stop_private_engine, socket)


def _stop_private_engine(socket: Path) -> None:
    import anyio

    anyio.run(stop_probe_engine, socket)


def verify_qualified_transport(verification: Path, *, command: Path, connection_directory: Path,
                               codex: Path, output: Path) -> dict:
    """Standalone, exact-bundle reuse; never execute another native workflow."""
    report = verification_object(verification)
    if (report.get("kind") != "sciplot_macos_verification" or report.get("status") != "passed"
            or report.get("first_figure_required") is not True):
        raise ValueError("Choose a passed candidate verification with the native first-figure gate")
    command = command.resolve(strict=True)
    app = command.parents[2]
    if command != app / "Contents/MacOS/sciplot" or app.suffix != ".app":
        raise ValueError("Choose the qualified application's official Contents/MacOS/sciplot")
    before = bundle_snapshot(app)
    if (report.get("bundle_sha256") != content_digest(before)
            or report.get("build_manifest_sha256") != file_hash(app / "Contents/Resources/build-manifest.json")):
        raise ValueError("This application does not match the exact candidate bundle and build manifest")
    if output.resolve().is_relative_to(app):
        raise ValueError("Transport evidence must be outside the qualified application")
    receipt = read_transport_receipt(report["mcp"], verification.parent.resolve(), command)
    result = asyncio.run(verify_codex(codex, connection_directory, command, output, receipt=receipt))
    if bundle_snapshot(app) != before:
        raise RuntimeError("Read-only transport verification changed application bytes or permissions")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("codex", "connection-directory", "command", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--verification", type=Path, help="Reuse one exact passed native candidate review; do not re-render")
    args = parser.parse_args()
    if args.verification is None:
        result = asyncio.run(verify_codex(args.codex, args.connection_directory, args.command, args.output))
    else:
        result = verify_qualified_transport(args.verification, command=args.command,
            connection_directory=args.connection_directory, codex=args.codex, output=args.output)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
