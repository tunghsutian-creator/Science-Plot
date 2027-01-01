"""A proposal can coexist with a formal generation but cannot stand in for one."""

import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import pytest

from sciplot_core.study import mcp
from test_manuscript_ledger import snap
from test_preprocessing_recipes import DECAY
from test_workbench_3_0 import ADJUST, change_curve, op, seed

pytestmark = pytest.mark.usefixtures("study_home")


def test_empty_focus_and_pending_ledger_are_distinct(tmp_path):
    op(tmp_path, "init")
    response = mcp.call(tmp_path, None, dict(name="sciplot_study_brief"))
    assert response["structuredContent"]["context"]["selected_panel"] is None
    assert "context" not in json.loads(response["content"][0]["text"])
    response = mcp.call(tmp_path, None, dict(name="sciplot_manuscript_ledger"))
    for result in [response["structuredContent"], json.loads(response["content"][0]["text"])]:
        assert result["has_accepted_figures"] is False and result["pending_proposal_count"] == 0
        assert result["status"] == "awaiting_first_acceptance"


def test_pending_count_and_read_only_reports(tmp_path):
    entry = seed(tmp_path)
    first = entry["proposal_id"]
    before = snap(tmp_path)
    ledger = op(tmp_path, "manuscript_ledger")
    assert ledger["status"] == "awaiting_first_acceptance"
    assert ledger["has_accepted_figures"] is False and ledger["pending_proposal_count"] == 1
    assert not ledger["quantitative_facts"]
    for action, opts in [
        ("statistical_summary", {}),
        ("export", {}),
        ("export", dict(archive=True)),
        ("deliver", {}),
        ("source_data", dict(output=str(tmp_path.parent / "empty.xlsx"))),
    ]:
        with pytest.raises(ValueError, match="1 proposal") as err:
            op(tmp_path, action, **opts)
        assert err.value.reason_code == "no_accepted_figures"
        assert "Workbench" in str(err.value) and ".sciplot/proposals/" in str(err.value)
    response = mcp.call(tmp_path, None, dict(name="sciplot_statistical_summary"))
    assert (
        response["isError"]
        and response["structuredContent"]["reason_code"] == "no_accepted_figures"
    )
    assert before == snap(tmp_path)
    op(tmp_path, "accept", proposal_id=first)
    accepted = op(tmp_path, "manuscript_ledger")
    assert accepted["has_accepted_figures"] and not accepted["pending_proposal_count"]
    assert "status" not in accepted
    held = op(tmp_path, "propose", **ADJUST)
    pending = op(tmp_path, "manuscript_ledger")
    assert pending == dict(accepted, pending_proposal_count=1, actionable_proposal_count=1)
    assert op(tmp_path, "statistical_summary")["generation"] == accepted["generation"]
    op(tmp_path, "reject", proposal_id=held["proposal_id"])
    assert op(tmp_path, "manuscript_ledger") == accepted


def test_empty_and_rejected_are_not_approval(tmp_path):
    entry = seed(tmp_path)
    op(tmp_path, "reject", proposal_id=entry["proposal_id"])
    assert op(tmp_path, "manuscript_ledger")["pending_proposal_count"] == 0
    with pytest.raises(ValueError, match="Submit a proposal") as err:
        op(tmp_path, "export", archive=True)
    assert (
        err.value.reason_code == "no_accepted_figures" and not (tmp_path / "Paper.sciplot").exists()
    )


def test_real_drift_then_pending_statistics(tmp_path):
    entry = seed(tmp_path)
    op(tmp_path, "accept", proposal_id=entry["proposal_id"])
    change_curve(tmp_path)
    for code in ("upstream_drift", "statistics_pending"):
        before = snap(tmp_path)
        for action in ("statistical_summary", "export", "deliver"):
            with pytest.raises(ValueError) as err:
                op(tmp_path, action)
            assert err.value.reason_code == code
            assert {row["code"] for row in err.value.issues} == (
                {"prepared_changed"} if code == "upstream_drift" else {code}
            )
        assert snap(tmp_path) == before
        fresh = op(
            tmp_path,
            "propose",
            kind="revise",
            refresh=[
                dict(table="curves")
                if code == "upstream_drift"
                else dict(table="stats", review=True)
            ],
        )
        op(tmp_path, "accept", proposal_id=fresh["proposal_id"])
    assert not op(tmp_path, "manuscript_ledger")["drift"]
    assert op(tmp_path, "statistical_summary")["markdown"]


def test_documented_shared_legend_and_named_table(tmp_path):
    op(tmp_path, "init")
    guide = (
        Path(os.environ.get("SCIPLOT_TEST_COMMAND", "skill/scripts/sciplot")).resolve().parents[1]
        / "references/figure-authoring.md"
    )
    [example] = [
        json.loads(s)
        for s in re.findall(r"```json\n(.*?)\n```", guide.read_text(), re.S)
        if "prepared/sweep.csv" in s
    ]
    (tmp_path / "prepared/sweep.csv").write_text(
        "Sample,Angular frequency (rad/s),G′ (Pa),G″ (Pa)\nA,1,10,4\nA,10,20,6\nB,1,2,3\nB,10,8,5\n"
    )
    result = op(tmp_path, example.pop("op"), **example)
    assert result["layout_ok"] and not result["soft_warnings"]


def run_recipe(root, raw, review):
    op(root, "init")
    (root / "scripts/decay.py").write_text(DECAY)
    (root / "raw/decay.csv").write_text("Sample,s,Pa,Status\n" + raw)
    (root / "raw/review.csv").write_text("Sample,t0_s,Basis\n" + review)
    return subprocess.run(
        [sys.executable, "-I", "-B", "scripts/decay.py"], cwd=root, capture_output=True, timeout=20
    )


def test_external_decay_exact_endpoint_and_trace(tmp_path):
    src = "A,0,9,load\nA,1,10,WMa\nB,1,11,ok\nA,2,6,ok\nA,4,2,ok\nB,2,8,ok\nA,8,1,ok\nA,16,-2,WMa\nA,32,1,ok\nA,64,-3,ok\n"
    r = run_recipe(tmp_path, src, "A,1,hold\nB,1,hold\n")
    assert not r.returncode, r.stderr

    def records(name):
        with (tmp_path / f"prepared/{name}.csv").open() as f:
            return list(csv.DictReader(f))

    trace = records("trace")
    assert len(trace) == 10 and [x["Reason"] for x in trace].count("after_zero_cutoff") == 2
    assert sorted((int(x["RawRow"]), x["Sample"], float(x["Pa"]), x["Status"]) for x in trace) == [
        (i, s, float(g), flag) for i, (s, _, g, flag) in enumerate(csv.reader(src.splitlines()), 2)
    ]
    key = "G(t)/G(t₀) (1)"
    assert [float(x[key]) for x in records("quantitative")] == [0.6, 0.2, 0.1, -0.2, 8 / 11]
    show = records("display")
    assert [float(x["Time (s)"]) for x in show] == [1, 3, 7, 15, 1]
    assert [float(x[key]) for x in show] == pytest.approx([0.6, 0.2, 0.1, 0, 8 / 11])
    assert [x["Role"] for x in show].count("zero_endpoint") == 1
    report = op(
        tmp_path,
        "table_inspect",
        source="prepared/display.csv",
        rule_id="rheology_stress_relaxation",
        x=1,
        y=2,
    )
    assert (
        report["row_counts"] == {"A": 4, "B": 1}
        and not report.get("warnings")
        and not report["diagnostics"]
    )


@pytest.mark.parametrize(
    "data",
    [
        "A,1,-1,ok\n",
        "A,1,10,ok\nA,1,9,ok\n",
        "A,1,10,ok\nA,2,nan,ok\n",
        "A,1,10,ok\nA,2,8,ok\nA,0,7,ok\n",
        "B,1,1,ok\n",
    ],
)
def test_no_output_without_reviewed_valid_series(tmp_path, data):
    assert run_recipe(tmp_path, data, "A,1,hold\n").returncode
    assert not list((tmp_path / "prepared").iterdir())
