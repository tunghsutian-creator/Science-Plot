"""Print portable stdio configuration or add one verified entry without replacing others."""

import json
from pathlib import Path
import subprocess
import tomllib

from sciplot_core.current import project
from .state import install

LOCATIONS = {
    "codex": ".codex/config.toml",
    "claude-code": ".claude.json",
    "claude": "Library/Application Support/Claude/claude_desktop_config.json",
    "cursor": ".cursor/mcp.json",
    "antigravity": ".gemini/config/mcp_config.json",
}


def connect(client=None, preview=False):
    home = Path.home()
    command = home / ".local/bin/sciplot"
    local = Path(__file__).resolve().parents[3] / "skill/scripts/sciplot"
    if command.resolve() != local:
        command = local
    msg = dict(
        jsonrpc="2.0",
        id=1,
        method="initialize",
        params=dict(
            protocolVersion="2025-11-25",
            capabilities={},
            clientInfo=dict(name="connect", version="1"),
        ),
    )
    hello = json.loads(
        subprocess.check_output(
            [command, "mcp"], input=(json.dumps(msg) + "\n").encode(), timeout=15
        )
    )
    info = hello["result"]["serverInfo"]
    if info["name"] != "sciplot":
        raise ValueError("Unexpected server.")
    paths = LOCATIONS if client in (None, "all") else [client]
    configs = {}
    for name in paths:
        path = home / LOCATIONS[name]
        entry = dict(command=str(command), args=["mcp"])
        if name == "claude-code":
            entry["type"] = "stdio"
        toml = name == "codex"
        snippet = (
            "[mcp_servers.sciplot]\ncommand = "
            + json.dumps(str(command), ensure_ascii=False)
            + '\nargs = ["mcp"]\n'
            if toml
            else dict(mcpServers=dict(sciplot=entry))
        )
        configs[name] = dict(path=str(path), config=snippet)
        if preview or not client:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with project.directory_lock(path.parent):
            if path.is_symlink():
                raise ValueError("Edit linked configuration manually.")
            old = path.read_text() if path.exists() else ""
            data = (tomllib.loads(old) if toml else json.loads(old)) if old else {}
            servers = data.setdefault("mcp_servers" if toml else "mcpServers", {})
            if "sciplot" in servers:
                if servers["sciplot"] != entry:
                    raise ValueError(f"Existing sciplot entry in {path} differs. Use --print.")
                continue
            servers["sciplot"] = entry
            if toml:
                text = old + "\n" + snippet
                tomllib.loads(text)
            else:
                text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
            install(path.parent, {path: text.encode()}, private=True)
    return dict(server=info, clients=configs, printed=preview or not client)
