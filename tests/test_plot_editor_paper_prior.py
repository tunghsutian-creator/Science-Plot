"""Select actual issue/occurrence identities before the existing portfolio gate."""

from pathlib import Path

import pytest

from sciplot_core.plot_editor_paper_portfolio import _origin_text, _require_exact_portfolio
from sciplot_core.plot_editor_paper_prior import PriorIssueDraft
from sciplot_core.task_paper_contract import PAPER_PAGE_TRIO


def _page(number, *, page="main"):
    return {"project_id": "project", "page_id": page, "revision": number,
            "generation": "g1", "member_sha256": str(number) * 64}


def _alpha():
    return {"paper_dir": "/old/review-A", "review_id": "1" * 64,
            "items": [{"kind": "page", "expected_page": _page(1), "label": "Same"}]}


def _beta():
    return {"paper_dir": "/old/review-B", "review_id": "2" * 64,
            "items": [{"kind": "panel", "expected_page": _page(2), "panel_id": "wide", "label": "Same"}]}


def test_qt_issue_draft_binds_exact_moved_roots_and_uses_shared_review(tmp_path, monkeypatch):
    from PyQt6 import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    paths = iter(("/old/review-A", "/moved/issue-A", "/old/review-B", "/moved/issue-B"))
    read_args = []
    def read(checkpoint, delivery, project):
        read_args.append((checkpoint, delivery, project))
        return {**{"/old/review-A": _alpha, "/old/review-B": _beta}[str(checkpoint)](), "delivery_dir": str(delivery)}

    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *_: next(paths))
    fresh = {"kind": "page", "expected_page": _page(3, page="appendix"), "label": "Appendix",
             "policy": "current", "formats": list(PAPER_PAGE_TRIO)}
    draft = PriorIssueDraft(None, tmp_path, "project", [fresh], read)
    draft.show()
    app.processEvents()
    draft.add_origin.click()
    draft.add_origin.click()
    assert read_args == [(Path("/old/review-A"), Path("/moved/issue-A"), "project"),
                         (Path("/old/review-B"), Path("/moved/issue-B"), "project")]
    draft.candidates.setCurrentIndex(2)
    assert "issue-1 · review-A · Same" in draft.candidates.currentText()
    assert "/moved/issue-A" in draft.status.text()
    draft.add.click()
    draft.candidates.setCurrentIndex(3)
    assert "issue-2 · review-B · Same" in draft.candidates.currentText()
    draft.add.click()
    assert draft.items.count() == 1
    draft.label.setText("Prior wide panel")
    draft.add.click()
    draft.candidates.setCurrentIndex(1)
    draft.add.click()
    request = draft.request(tmp_path / "new issue")
    items = request["items"]
    assert [item["label"] for item in items] == ["Same", "Prior wide panel", "Appendix"]
    assert "reuse_from" not in items[2] and items[2]["policy"] == "current"
    assert items[0]["reuse_from"] == {"issue_id": "issue-1", "page_id": "main", "prior_label": "Same"}
    assert items[1]["reuse_from"] == {"issue_id": "issue-2", "page_id": "main", "prior_label": "Same", "panel_id": "wide"}
    assert items[1]["policy"] == "exact"
    origins = request["reuse_issues"]
    receipts = []
    for item in items:
        actual = {key: value for key, value in item.items() if key != "reuse_from"}
        if item["kind"] == "panel":
            actual["panel_occurrence"] = {"panel_id": item["panel_id"], "page_token": item["expected_page"]}
        source = item.get("reuse_from")
        actual["artifact_origin"] = ({"kind": "prior_issue", **source, "review_id": origins[source["issue_id"]]["review_id"]}
                                     if source else {"kind": "native"})
        receipts.append(actual)
    _require_exact_portfolio(receipts, items, None, origins)
    assert "/moved/issue-B" in _origin_text(receipts[1], origins)
    assert "面板 wide" in _origin_text(receipts[1], origins)
    assert "本次原生绘制" in _origin_text(receipts[2], origins)
    receipts[1]["artifact_origin"]["review_id"] = origins["issue-1"]["review_id"]
    with pytest.raises(ValueError, match="旧交付凭证"):
        _require_exact_portfolio(receipts, items, None, origins)
    draft.close()
