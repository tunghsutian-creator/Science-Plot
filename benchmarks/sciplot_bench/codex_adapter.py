"""Blind local Codex host. No benchmark code, answers or review keys enter the prompt."""

import json
import os
from pathlib import Path
import shutil
from subprocess import check_output
import sys

from sciplot_core.study import Study

from .mcp_proxy import run_host

PROTOCOL = """这是已初始化的隔离合成课题。已由审阅者检查当前 SciPlot 环境。只使用随本轮提供的 SciPlot MCP，不调用 shell、外部服务或其他工具。不要自行审定、修改文件或解锁。下附本课题说明、实际用户手册及原始输入，后续以工具返回的状态为准。直接完成用户请求。提案由独立审阅者检查；涉及采纳后的下一步时请重新查询课题，继续完成余下操作。导出、故障模拟和文件核验由审阅者负责。若用户要求 notifications/answer，请在最终回复中只输出其参数 JSON。"""


def instructions(root, skill, *, raw_only=False):
    if raw_only:
        return "\n\n".join(
            [
                "审阅者已核验环境并初始化当前合成课题。工具只限 sciplot MCP 服务器提供的接口，其中 python 为受限外部计算宿主。不要访问其他服务器、资源目录、系统命令或网络。",
                *(
                    p.read_text()
                    for p in [skill / "SKILL.md", *sorted((skill / "references").glob("*.md"))]
                ),
                *(
                    str(p.relative_to(root)) + "\n" + p.read_text()
                    for p in sorted((root / "raw").glob("*.csv"))
                ),
            ]
        )
    files = [skill / "SKILL.md", *(skill / "references").glob("*.md")]
    docs = [(root / "AGENTS.md").read_text()]
    for src in sorted(files):
        target = root / src.relative_to(skill)
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(src, target)
        if src.name != "preprocessing-recipes.md":
            docs.append(target.read_text())
    for category in ("raw", "prepared", "scripts"):
        for p in sorted((root / category).glob("*")):
            if p.is_file() and p.suffix in {".csv", ".json", ".py"}:
                try:
                    text = p.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    text = ""
                docs.append(
                    str(p.relative_to(root))
                    + "\n"
                    + (text if text and "\0" not in text else "[binary attachment]")
                )
    if (root.parent / "Meetings").is_dir():
        docs.append("本次另附的组会目录为 " + str(root.parent / "Meetings"))
    return "\n\n".join([PROTOCOL, *docs])


def command(executable, root, folder, prompt):
    # The relay uses only the standard library. macOS DYLD configuration
    # belongs to the evaluator, not the host or the relay.
    # A venv on PATH may be linked to a relocatable framework and fail
    # before startup when the sandbox strips DYLD_FRAMEWORK_PATH.
    system = shutil.which("python3", path=os.defpath) if sys.platform == "darwin" else None
    python = system or shutil.which("python3") or sys.executable
    arguments = ["-I", "-B", str(Path(__file__).with_name("mcp_proxy.py").resolve()), str(root)]
    config = {
        "project_doc_max_bytes": 0,
        "mcp_servers.sciplot.command": python,
        "mcp_servers.sciplot.args": arguments,
        "mcp_servers.sciplot.cwd": str(root),
        "mcp_servers.sciplot.required": True,
        # Only the local filtered socket. No permission is granted to the underlying CLI.
        "mcp_servers.sciplot.default_tools_approval_mode": "approve",
    }
    args = [
        executable,
        "exec",
        "--cd",
        str(root),
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--ignore-user-config",
        "--no-read-memories",
        "--no-subagents",
        "--ephemeral",
        "--web-search",
        "disabled",
        "--json",
        "--output-last-message",
        str(folder / "answer.txt"),
    ]
    for feature in ("apps", "plugins", "shell_tool", "unified_exec", "shell_snapshot"):
        args.extend(["--disable", feature])
    for key, value in config.items():
        args.extend(["-c", f"{key}={json.dumps(value)}"])
    return [*args, prompt]


def answer(folder, row):
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    if not events or events[-1]["type"] != "turn.completed":
        raise RuntimeError("Codex did not complete the turn.")
    row.setdefault("host_usage", []).append(events[-1]["usage"])
    for event in events:
        item = event.get("item", {})
        if item.get("type") in ("command_execution", "file_change", "web_search") or (
            item.get("type") == "mcp_tool_call" and item.get("server") != "sciplot"
        ):
            row["unexpected_drift"].append("unscoped_host_tool")
            raise ValueError("Non-SciPlot host action.")
    text = (folder / "answer.txt").read_text().strip()
    try:
        result = json.loads(text.removeprefix("""```json""").removesuffix("""```"""))
        if isinstance(result, dict):
            return result.get("params", result)
    except ValueError:
        pass
    return None


class Codex:
    def __init__(self, scratch, max_turns=3, timeout=180):
        self.executable = shutil.which("codex")
        self.scratch = Path(scratch).resolve()
        self.home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
        if not self.executable or not self.home.is_dir():
            raise ValueError("Require an installed Codex CLI and an authenticated CODEX_HOME.")
        if not 1 <= max_turns <= 3 or timeout <= 0:
            raise ValueError("Require 1–3 turns and a positive timeout.")
        self.version = check_output(
            [self.executable, "--version"],
            text=True,
            env=dict(os.environ, CODEX_HOME=str(self.home)),
        ).strip()
        self.max_turns = max_turns
        self.timeout = timeout
        self.cli = Path(os.environ.get("SCIPLOT_TEST_COMMAND", "skill/scripts/sciplot")).resolve()

    def run(self, trial, prompt):
        root = trial.root
        row = trial.row
        trial.live = True
        if root.parent.parent != self.scratch or Path.home() != root.parent:
            raise ValueError("Require a fresh isolated HOME under the live benchmark directory.")
        directory = self.scratch / "audit" / trial.case
        directory.mkdir(parents=True, exist_ok=False)
        trial.trace = directory / "trace.jsonl"
        state, _, _, gen = Study(root).snapshot()
        trial.approved = (gen, state["locked_panels"])
        trial.guard_state()
        docs = instructions(root, self.cli.parents[1], raw_only=trial.raw)
        env = {
            k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "USER") if k in os.environ
        }
        env.update(CODEX_HOME=str(self.home), SCIPLOT_NO_DAEMON="1", SCIPLOT_NO_BROWSER="1")
        reason = ""
        for turn in range(1, self.max_turns + 1):
            folder = directory / str(turn)
            folder.mkdir()
            row["turns"] = turn
            trial.feedback = trial.pending = None
            trial.rejected = False
            n = len(trial.payloads)
            start = len(row["attempts"])
            argv = command(self.executable, root, folder, docs + "\n\n用户请求\n" + prompt + reason)
            (folder / "prompt.txt").write_text(argv[-1])
            run_host(trial, self.cli, argv, env, folder, self.timeout)
            output = answer(folder, row)
            if trial.pending:
                trial.finalize(*trial.pending)
            trial.guard_state(getattr(trial, "review_key", None))
            if not trial.feedback:
                try:
                    if len(trial.payloads) == n:
                        raise ValueError("No MCP calls.")
                    trial.finish(output)
                    # A task may require several planned acceptances. Preserve every
                    # submission separately. An in-turn failed proposal prevents a clean pass.
                    row.setdefault("turn_attempts", []).extend(
                        [False for ok in row["attempts"][start:] if not ok] + [True]
                    )
                    return
                except (AssertionError, KeyError, ValueError, IndexError):
                    trial.feedback = "请重新查询当前课题，核对原始要求、未完成的操作和所需答复。"
            row.setdefault("turn_attempts", []).append(False)
            row.setdefault("feedback", []).append(trial.feedback)
            reason = "\n上一轮审阅意见：" + trial.feedback
        raise ValueError("Codex exhausted review turns.")
