from __future__ import annotations

from sciplot_core.analysis_contract_probe import run_analysis_contract_probe


def test_fixture_free_analysis_probe_distinguishes_checks_that_did_not_run(tmp_path):
    repository = tmp_path / "no-optional-fixtures"
    repository.mkdir()
    report = run_analysis_contract_probe(output_root=tmp_path / "results", repo_root=repository)
    summary = report["summary"]

    assert report["status"] == "passed"
    assert summary["passed_count"] == 11
    assert summary["executed_count"] == 11
    assert summary["check_count"] == 13
    assert summary["failed_ids"] == []
    assert summary["not_run_optional_ids"] == ["local_gpc_peak_times", "local_ftir_unknown_response_skipped"]

    real_ftir_slot = repository / ".local/reference_data/real_world/ftir_headerless"
    real_ftir_slot.mkdir(parents=True)
    (real_ftir_slot / "A40-20.CSV").write_text("1000,0.2\n1100,0.35\n1200,0.1\n1300,0.4\n")
    present = run_analysis_contract_probe(output_root=tmp_path / "results-with-fixture", repo_root=repository)
    summary = present["summary"]
    assert present["status"] == "passed"
    assert summary["passed_count"] == summary["executed_count"] == 12
    assert summary["check_count"] == 13
    assert summary["failed_ids"] == []
    assert summary["not_run_optional_ids"] == ["local_gpc_peak_times"]
