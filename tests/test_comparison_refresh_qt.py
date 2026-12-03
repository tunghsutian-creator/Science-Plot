"""Native correction review distinguishes recalculated comparisons from retained history."""

from sciplot_core.plot_editor_source_review import _correction_detail


def _token(plot_id, revision):
    return {"plot_id": plot_id, "revision": revision}


def test_correction_review_narrates_exact_comparison_roles_and_no_current_held_result():
    raw = {"plot_id": "plot:source", "figure_id": "Exposure",
           "revision_token": _token("plot:source", 2), "rule_id": "grouped_replicates",
           "action": "workbook_correction"}
    compared = {"plot_id": "plot:delta", "figure_id": "Paired change",
                "revision_token": _token("plot:delta", 0), "rule_id": "comparison",
                "action": "comparison_refresh"}
    reference = _token("plot:reference", 3)
    expected = _token("plot:source", 2)
    observed = _token("plot:source", 3)
    roles = [{"role": "observed", "expected_revision": expected, "current_revision": observed,
              "change": "raw_source_version"}]
    before = {"paired": 2, "reference_revision": reference, "observed_revision": expected}
    after = {**before, "observed_revision": observed}
    impact = [{"plot_id": "plot:delta", "expected_revision": compared["revision_token"], "roles": roles,
               "action": "refresh", "status": "refreshed", "before": before, "after": after},
              {"plot_id": "plot:previous", "expected_revision": _token("plot:previous", 4), "roles": roles,
               "action": "keep_historical", "status": "historical_only", "before": before, "reason": "Ambiguous run identity"}]
    ticket = {"source_changes": [], "comparison_impact": impact, "page_impact": []}
    summary = _correction_detail(ticket, raw)
    assert "参考组：已存比较所用 plot:reference · r3；提交后对应 plot:reference · r3" in summary
    assert "实测对比组：已存比较所用 plot:source · r2；提交后对应 plot:source · r3" in summary
    assert "比较图 plot:previous · r4" in summary and "不能作为当前结果交付" in summary
    assert "Ambiguous run identity" in summary and "原件版本改变" in summary
    assert "参考组 · 旧比较所用 plot:reference · r3" in summary
    selected = _correction_detail(ticket, compared)
    assert "重新计算实测比较" in selected and "重算前" in selected and "重算后" in selected
    assert "plot:previous" not in selected
    legacy = _correction_detail({"source_changes": [], "page_impact": []}, raw)
    assert "当前 r2" in legacy and "比较图" not in legacy
