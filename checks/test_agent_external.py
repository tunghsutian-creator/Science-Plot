"""Exercise real stdio, isolated HOME, rejection and a bounded retry, without a model."""

from pathlib import Path
import shlex
import sys

import pytest

from benchmarks.sciplot_bench import agent_bench as bench
from benchmarks.sciplot_bench.agent_external import External


CLIENT = r"""
import json,os,sys
from pathlib import Path

assert os.environ["SCIPLOT_NO_DAEMON"]==os.environ["SCIPLOT_NO_BROWSER"]=="1"
assert Path.cwd()==Path(os.environ["SCIPLOT_PAPER"]) and Path.cwd().parent==Path.home()
assert not {"PYTHONPATH","EXPECTED","SCORER","SCIPLOT_TEST_COMMAND"} & os.environ.keys()
assert not any(k in os.environ["SCIPLOT_PROMPT"] for k in ("agent_cases","batch_pin_queue","expected"))
def rpc(method, **params):
    print(json.dumps(dict(jsonrpc="2.0",id=1,method=method,params=params)),flush=True)
    return json.loads(input())
def call(name, **args):
    reply=rpc("tools/call",name="sciplot_"+name,arguments=args)
    assert not reply.get("error") and not reply["result"]["isError"],reply
    return reply["result"]["structuredContent"]

assert rpc("initialize")["result"]["serverInfo"]["name"]=="sciplot"
print(json.dumps(dict(jsonrpc="2.0",method="notifications/initialized")),flush=True)
tools={t["name"]:t for t in rpc("tools/list")["result"]["tools"]}
assert "sciplot_study_switch" not in tools
assert tools["sciplot_app"]["inputSchema"]["properties"]["action"]["enum"]==["derivation"]
assert "error" in rpc("tools/call",name="sciplot_app",arguments=dict(action="accept"))
assert "error" in rpc("tools/call",name="sciplot_panel_recipe",arguments=dict(panel="Fig1a",source_paper="/elsewhere"))
info=call("study_brief")
if sys.argv[1]=="timeout":
    import time
    time.sleep(60)
if sys.argv[1]=="ledger":
    ledger=call("manuscript_ledger",baseline_sample="Control")
    rows=ledger["quantitative_facts"]
    answer=dict(comparisons={r["panel"]:dict(error=r["error_definition"],pct=r["comparisons"][0]["pct_change"])
             for r in rows if r["comparisons"]},
        impacted=sorted({r["panel"] for r in ledger["impacted_by_recent_updates"]}),
        renamed={r["historical_panel"]:r["panel"] for r in ledger["figure_mapping"]["history"]
                  if r["historical_panel"]!=r["panel"]})
    print(json.dumps(dict(jsonrpc="2.0",method="notifications/answer",params=answer)),flush=True)
else:
    edits={}
    retry="上轮反馈" in os.environ["SCIPLOT_PROMPT"]
    if retry:
        assert "Fig2a" in str(info["context"]["last_feedback"]) and not info["pending_proposals"]
    for name,pins in info["context"]["panel_pins"].items():
        for pin in pins:
            target=pin["target"]
            if target.startswith("view:"):
                box=pin["resolved_target"]["config"]["placement"]["box_mm"]
                box[0]-=2
                changes={"placement.box_mm":box}
            elif target.startswith("layer:"):
                changes={"line.color":"#"+pin["text"].split("#")[1][:6]}
            elif target.startswith("decoration:"):
                changes={"text":"**"}
            else:
                if not retry or sys.argv[1]=="omit":
                    continue
                changes={"limits":[0,12]}
            edits.setdefault(name,[]).append(dict(target=target,set=changes))
    call("study_propose",kind="adjust",edits=edits)
"""


def external(tmp_path, monkeypatch, mode):
    client = tmp_path / "fake client.py"
    client.write_text(CLIENT)
    monkeypatch.setenv("EXPECTED", "not forwarded")
    monkeypatch.setenv("HOME", str(tmp_path))
    cmd = shlex.join([sys.executable, "-I", "-B", str(client), mode])
    agent = External(cmd, timeout=1 if mode == "timeout" else 45)
    case = "ledger_fact_check" if mode == "ledger" else "batch_pin_queue"
    with bench.Renderer() as worker:
        trial = bench.Trial(tmp_path / "Study", worker, case)
        return trial.execute(agent, len)


@pytest.mark.parametrize("mode", ["retry", "omit"])
def test_real_stdio_reject_feedback_and_turn_limit(tmp_path, monkeypatch, mode):
    row = external(tmp_path, monkeypatch, mode)
    assert "rejected" in row["events"] and "axis:main:x" in row["feedback"][0], row
    assert row["turns"] == (2 if mode == "retry" else 3)
    assert row["attempts"] == ([False, True] if mode == "retry" else [False] * 3)
    assert row["completed"] == (mode == "retry"), row
    assert row["audited_panels"] == (3 if mode == "retry" else 0)
    report = bench.report([row])
    assert report["first_pass_rate"] == 0 and report["mean_correction_turns"] == row["turns"] - 1
    assert report["unintended_change_rate"] == 0 and report["passed"] == (mode == "retry")
    assert not bench.handle(tmp_path / "Study", dict(op="brief"))["pending_proposals"]


def test_external_ledger_requires_an_answer(tmp_path, monkeypatch):
    row = external(tmp_path, monkeypatch, "ledger")
    assert row["completed"] and row["facts"]["impacted"] == ["Fig2a"], row


def test_external_timeout_fails_closed(tmp_path, monkeypatch):
    row = external(tmp_path, monkeypatch, "timeout")
    assert not row["completed"] and "TimeoutError" in row["failure"], row


def test_external_configuration():
    for args in [("",), ("model", 4), ("model", 0), ("model", 2, -1)]:
        with pytest.raises(ValueError):
            External(*args)


def test_prompt_cli_adapter_uses_only_the_external_conversation(tmp_path, monkeypatch):
    driver = Path(bench.__file__).with_name("model_client.py")
    model = tmp_path / "model.py"
    model.write_text("""
import json,sys
context=json.load(sys.stdin)
assert set(context)=={"prompt","paper","protocol","history","tools"}
history=context["history"]
if not history:
    action=dict(name="sciplot_study_brief")
elif len(history)==1:
    action=dict(name="sciplot_panel_inspect",arguments=dict(panel="Fig1a"))
elif len(history)==2:
    assert "axis:main:x" in history[-1]["result"]["targets"]
    action=dict(name="sciplot_study_propose",arguments=dict(kind="adjust",panel="Fig1a",
        ops=[dict(target="axis:main:x",set=dict(limits=[0,12],ticks=[0,3,6,9,12]))]))
else:
    action=dict(answer={})
print(json.dumps(action))
""")
    monkeypatch.setenv("HOME", str(tmp_path))
    cmd = shlex.join([sys.executable, "-I", str(driver), sys.executable, "-I", str(model)])
    with bench.Renderer() as worker:
        row = bench.Trial(tmp_path / "Study", worker, "axes").execute(External(cmd), len)
    assert row["completed"] and row["audited_panels"] == 1, row
