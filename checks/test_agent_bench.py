"""The simulated client measures the real MCP outcomes and fails closed on drift."""

import pytest

from benchmarks.sciplot_bench import agent_bench


def test_report_counts_retries_and_blocks_drift():
    first = dict(
        attempts=[False, True],
        local=True,
        unexpected_drift=[],
        payload_tokens=20,
        latency_ms=650,
        completed=True,
    )
    second = dict(
        attempts=[True],
        local=False,
        unexpected_drift=[],
        payload_tokens=80,
        latency_ms=350,
        completed=True,
    )
    result = agent_bench.report([first, second])
    assert result["first_pass_rate"] == 0.5 and result["mean_correction_turns"] == 0.5
    assert result["unintended_change_rate"] == 0.0 and result["passed"]
    budget = result["token_and_latency_budget"]
    assert budget["payload_tokens"] == 100 and budget["median_latency_ms"] == 500
    first["unexpected_drift"] = ["axis:main:x"]
    result = agent_bench.report([first, second])
    assert result["unintended_change_rate"] == 1.0 and not result["passed"]
    first.update(unexpected_drift=[], completed=False)
    assert not agent_bench.report([first, second])["passed"]


def test_agent_bench_public_workflows(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "empty"))
    result = agent_bench.run(tmp_path, counter=len)
    assert len(result["tasks"]) == len(set(t["prompt"] for t in result["tasks"])) == 20
    for task in result["tasks"]:
        assert task["completed"] and task["attempts"] and task["attempts"][-1], task
        assert len(task["tools"]) >= 2 and task["payload_tokens"] > 0 and task["latency_ms"] > 0
        if task["local"]:
            assert task["verified_reports"] and not task["unexpected_drift"]
    assert result["first_pass_rate"] == 1.0 and result["mean_correction_turns"] == 0
    rows = {r["case"]: r for r in result["tasks"]}
    assert "card" in rows["derivation_audit"]["events"]
    assert "recipe" in rows["clone_cross_study"]["events"]
    assert "offline" in rows["custom_domain_offline"]["events"]
    assert rows["batch_pin_queue"]["verified_reports"] == 3
    assert rows["batch_pin_queue"]["tools"].count("sciplot_study_propose") == 1
    assert rows["ledger_fact_check"]["facts"]["impacted"] == ["Fig2a"]
    assert result["passed"] and result["unintended_change_rate"] == 0.0
    assert rows["arrhenius_top_axis"]["facts"]["max_relative_error"] < 1e-4
    assert "measurements_only" in rows["xrd_reference_sticks"]["events"]
    assert rows["cross_panel_scale_lock"]["facts"]["domain"][1] >= 54
    assert "protected_svg" in rows["illustrator_live_link"]["events"]
    assert rows["rebuttal_milestone_diff"]["facts"]["Foam_mean"] == [12, 15]
    assert "rebuttal_isolated" in rows["rebuttal_milestone_diff"]["events"]
    assert not any(tmp_path.iterdir())


def test_no_false_positive_on_empty_suite():
    with pytest.raises(ValueError):
        agent_bench.report([])
