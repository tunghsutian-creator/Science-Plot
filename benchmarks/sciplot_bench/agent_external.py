"""A blind external process acts as the MCP client on stdin/stdout.

The process only sees the study path, prompt and scoped MCP stream. The synthetic
reviewer owns acceptance. A command is trusted local code, not an OS sandbox.
"""

import os
from pathlib import Path
import shlex
import sys
from signal import SIGKILL
from subprocess import PIPE, Popen, TimeoutExpired
from threading import Timer

from sciplot_core.foundation.strict_json import decode_json, encode_json_line

MAX_LINE = 2**20


def stop(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, SIGKILL)
        except ProcessLookupError:
            pass


def run_turn(trial, command, prompt, timeout):
    """Relay newline-delimited JSON-RPC to the selected build, never to the daily CLI."""
    root = trial.root
    env = {
        k: os.environ[k]
        for k in ("HOME", "PATH", "LANG", "DYLD_FRAMEWORK_PATH", "SYSTEMROOT")
        if k in os.environ
    }
    env.update(
        SCIPLOT_NO_DAEMON="1",
        SCIPLOT_NO_BROWSER="1",
        SCIPLOT_PAPER=str(root),
        SCIPLOT_PROMPT=prompt,
        TMPDIR=str(root.parent),
        PYTHONDONTWRITEBYTECODE="1",
    )
    cli = Path(os.environ.get("SCIPLOT_TEST_COMMAND", "skill/scripts/sciplot")).resolve()
    options = dict(stdin=PIPE, stdout=PIPE, start_new_session=True)
    server_args = (
        [sys.executable, "-B", "-m", "benchmarks.sciplot_bench.raw_host", root]
        if trial.raw
        else [cli, "mcp", root]
    )
    with Popen(server_args, **options) as server:
        try:
            with Popen(command, cwd=root, env=env, **options) as client:
                expired = []

                def abort():
                    expired.append(True)
                    stop(client)
                    stop(server)

                alarm = Timer(timeout, abort)
                alarm.start()
                try:

                    def send(message):
                        server.stdin.write(encode_json_line(message))
                        server.stdin.flush()
                        if "id" in message:
                            line = server.stdout.readline()
                            if not line:
                                raise RuntimeError("MCP server disconnected")
                            return decode_json(line)

                    output = None
                    for _ in range(128):
                        line = client.stdout.readline(MAX_LINE + 1)
                        if not line:
                            break
                        if len(line) > MAX_LINE:
                            raise ValueError("External agent exceeded 1 MiB message limit.")
                        message = decode_json(line)
                        if message.get("method") == "notifications/answer":
                            output = message["params"]
                            break
                        reply = trial.dispatch(message, send)
                        if reply is not None:
                            client.stdin.write(encode_json_line(reply))
                            client.stdin.flush()
                        if trial.feedback:
                            break
                    else:
                        raise ValueError("External agent exceeded call limit.")
                    client.stdin.close()
                    try:
                        code = client.wait(timeout=2 if trial.feedback else timeout)
                    except TimeoutExpired:
                        stop(client)
                        code = client.wait()
                    if expired:
                        raise TimeoutError("External agent turn timed out.")
                    if code and not trial.feedback:
                        raise RuntimeError(f"External agent exited with status {code}.")
                    return output
                finally:
                    alarm.cancel()
                    stop(client)
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=5)
            except TimeoutExpired:
                stop(server)


class External:
    def __init__(self, command, max_turns=3, timeout=180):
        self.command = shlex.split(command)
        if not self.command or not 1 <= max_turns <= 3 or timeout <= 0:
            raise ValueError("Require --agent-cmd, 1–3 turns and a positive timeout.")
        self.max_turns = max_turns
        self.timeout = timeout

    def run(self, trial, prompt):
        reason = ""
        for turn in range(1, self.max_turns + 1):
            trial.feedback = None
            trial.row["turns"] = turn
            n = len(trial.payloads)
            output = run_turn(trial, self.command, prompt + reason, self.timeout)
            if not trial.feedback:
                try:
                    if len(trial.payloads) == n:
                        raise ValueError("请实际调用 MCP 工具完成任务。")
                    trial.finish(output)
                    return
                except (AssertionError, ValueError, KeyError, IndexError):
                    trial.feedback = "请核对原始要求与已采纳的结果，补齐遗漏的操作或核对内容。"
            reason = "\n上轮反馈：" + trial.feedback
            trial.row.setdefault("feedback", []).append(trial.feedback)
        raise ValueError("External agent exhausted the review turns.")
