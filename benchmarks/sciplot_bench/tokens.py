"""Measure real stdio tool results with one independent synthetic study per build."""

from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import tiktoken

ENCODING = tiktoken.get_encoding("o200k_base")


def encoded(text):
    return len(ENCODING.encode_ordinary(text))


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def sample(cli, folder):
    cli = cli.resolve()
    env = dict(os.environ, HOME=str(folder))
    root = folder / "Study"
    root.mkdir()

    def run(*args, stdin=None):
        result = subprocess.run([cli, *args], env=env, capture_output=True, text=True, input=stdin)
        if result.returncode:
            raise ValueError(result.stdout + result.stderr)
        return result.stdout

    def study(**req):
        return json.loads(run("study", str(root), "--request", compact(req), "--json"))

    status = json.loads(run("doctor", "--json"))
    assert status["status"] == "ready"
    study(op="init", title="Test")
    (root / "prepared/input.csv").write_text(
        "Strain (%),Tensile stress (MPa)\n0,0\n1,5\n2,7\n3,6\n"
    )
    figure = dict(
        name="Fig1a",
        rule_id="tensile_curve",
        source="prepared/input.csv",
        x=0,
        y=1,
        panel_size="60x55",
    )
    proposal = study(op="propose", kind="create", figures=[figure])
    study(op="accept", proposal_id=proposal["proposal_id"])
    study(op="context", selected_panel="Fig1a")
    tasks = {
        "study_brief": {},
        "rules_catalog": {},
        "study_propose": dict(kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}}),
    }
    requests = "".join(
        compact(
            dict(
                jsonrpc="2.0",
                id=i,
                method="tools/call",
                params=dict(name="sciplot_" + name, arguments=args),
            )
        )
        + "\n"
        for i, (name, args) in enumerate(tasks.items())
    )
    results = run("mcp", str(root), stdin=requests).splitlines()
    skill = encoded((cli.parents[1] / "SKILL.md").read_text())
    costs = {"SKILL.md": [skill, skill]}
    for name, reply in zip(tasks, results, strict=True):
        result = json.loads(reply)["result"]
        if result["isError"]:
            raise ValueError(result["content"])
        plain = "".join(c["text"] for c in result["content"] if c["type"] == "text")
        costs[name] = [encoded(plain), encoded(compact(result))]
    return status["version"], costs


def compare(commands, scratch):
    costs = {}
    for cmd in commands:
        with TemporaryDirectory(dir=scratch) as folder:
            version, measured = sample(Path(cmd), Path(folder))
            costs[version] = measured
    return costs


if __name__ == "__main__":
    print(json.dumps(compare(sys.argv[2:], sys.argv[1]), indent=2))
