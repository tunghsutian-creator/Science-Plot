"""Select actual issue/occurrence identities before the existing portfolio gate."""

from pathlib import Path

import pytest

from sciplot_core.plot_editor_paper_portfolio import _origin_text, _require_exact_portfolio
from sciplot_core.plot_editor_paper_prior import PriorIssueDraft, fresh_item_label
from sciplot_core.task_paper_contract import PAPER_PAGE_TRIO


def _page(number, *, page="main"):
    return {"project_id": "project", "page_id": page, "revision": number,
            "generation": "g1", "member_sha256": str(number) * 64}


def _alpha():
    return {"paper_dir": "/old/review-A", "review_id": "1" * 64,
            "items": [{"kind": "page", "expected_page": _page(1), "label": "Same",
                       "formats": list(PAPER_PAGE_TRIO)}]}


def _beta():
    return {"paper_dir": "/old/review-B", "review_id": "2" * 64,
            "items": [{"kind": "panel", "expected_page": _page(2), "panel_id": "wide", "label": "Same",
                       "formats": ["pdf", "source_data"]}]}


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
    assert draft.reused_formats["tiff_300"].isEnabled()
    draft.reused_formats["tiff_300"].setChecked(False)
    draft.add.click()
    draft.candidates.setCurrentIndex(3)
    assert not draft.reused_formats["tiff_300"].isEnabled()
    assert draft.reused_formats["source_data"].isChecked()
    assert "issue-2 · review-B · Same" in draft.candidates.currentText()
    draft.add.click()
    assert draft.items.count() == 1
    draft.label.setText("Prior wide panel")
    draft.add.click()
    assert draft.items.count() == 1 and "最多 64" in draft.status.text()
    draft.label.setText("Prior_wide_panel")
    draft.add.click()
    draft.candidates.setCurrentIndex(1)
    draft.add.click()
    request = draft.request(tmp_path / "new issue")
    items = request["items"]
    assert [item["label"] for item in items] == ["Same", "Prior_wide_panel", "Appendix"]
    assert "reuse_from" not in items[2] and items[2]["policy"] == "current"
    assert items[0]["reuse_from"] == {"issue_id": "issue-1", "page_id": "main", "prior_label": "Same"}
    assert items[1]["reuse_from"] == {"issue_id": "issue-2", "page_id": "main", "prior_label": "Same", "panel_id": "wide"}
    assert items[1]["policy"] == "exact"
    assert [item["formats"] for item in items] == [["pdf", "source_data"], ["pdf", "source_data"], list(PAPER_PAGE_TRIO)]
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
    assert fresh_item_label("main:v2", "placed.figure-12") == "Fresh_main_v2_placed_figure-12"
    assert len(fresh_item_label("m" * 100)) == 64
    draft.close()


@pytest.mark.comprehensive
@pytest.mark.parametrize("scale", [2, 8])
def test_native_qt_selects_real_issued_origins_and_leaves_review_for_official_daily(tmp_path, monkeypatch, scale):
    import json

    from PyQt6 import QtCore, QtWidgets

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_editor_pages import PaperPages
    from sciplot_core.plot_editor_paper_portfolio import PortfolioReview
    from test_paper_relocated_issue_workflow import build_cases

    _, archive, request, expected, _ = build_cases(tmp_path, scale)
    request["out"] = str(tmp_path / "Qt successor")
    project_id = request["expected_project_id"]
    signature = file_sha256(archive)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    editor = PaperPages(None, archive, project_id)
    fresh = next(item for item in request["items"] if "reuse_from" not in item)
    editor.pages.setCurrentIndex(editor.pages.findData(fresh["expected_page"]["page_id"]))
    panel = next(p for p in editor.page["panels"] if p["id"] == fresh["panel_id"])
    editor.grid.setCurrentCell(panel["row"], panel["column"])
    editor.show()
    app.processEvents()
    origins = request["reuse_issues"]
    oldpaths = iter(path for issue in origins.values() for path in (issue["paper_dir"], issue["delivery_dir"]))
    checkpoint = tmp_path / "Qt successor review"
    targets = iter(((request["out"], ""), (str(checkpoint), "")))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *_: next(oldpaths))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_: next(targets))

    tickets, problems = [], []
    native_exec = QtWidgets.QDialog.exec
    def exec_with_native_controls(dialog):
        def interact():
            try:
                if isinstance(dialog, PriorIssueDraft):
                    for _ in origins:
                        dialog.add_origin.click()
                        assert "已添加" in dialog.status.text(), dialog.status.text()
                    for planned in request["items"]:
                        source = planned.get("reuse_from")
                        desired = None if source is None else dict(source, issue_id=f"issue-{list(origins).index(source['issue_id'])+1}")
                        choices = [i for i in range(1, dialog.candidates.count())
                                   if (candidate := dialog.candidates.itemData(i))["kind"] == planned["kind"]
                                   and candidate.get("reuse_from") == desired]
                        [index] = choices
                        dialog.candidates.setCurrentIndex(index)
                        dialog.label.setText(planned["label"])
                        if source is not None:
                            dialog.exact.setChecked(planned["policy"] == "exact")
                        dialog.add.click()
                    dialog.review.click()
                else:
                    assert isinstance(dialog, PortfolioReview)
                    for i, actual in enumerate(dialog.ticket["items"]):
                        dialog.items.setCurrentIndex(i)
                        assert not dialog.image.pixmap().isNull()
                        if actual["label"] in expected:
                            assert "沿用已发布文件" in dialog.fact.text() and "Filed delivery" in dialog.fact.text()
                            assert [(f["format"], f["sha256"]) for f in actual["exports"]] == [
                                (f["format"], f["sha256"]) for f in expected[actual["label"]]["exports"]]
                        else:
                            assert "本次原生绘制" in dialog.fact.text()
                    assert dialog.release.isEnabled()
                    tickets.append(dialog.ticket)
                    dialog.delegate.click()
            except BaseException as error:
                problems.append(error)
                dialog.reject()
        QtCore.QTimer.singleShot(0, interact)
        return native_exec(dialog)

    monkeypatch.setattr(QtWidgets.QDialog, "exec", exec_with_native_controls)
    editor.reuse_issue.click()
    if problems:
        raise problems[0]
    assert "保留原审核" in editor.status.text(), editor.status.text()
    [ticket] = tickets
    assert not Path(request["out"]).exists()
    assert file_sha256(archive) == signature
    (tmp_path / "qt-daily-handoff.json").write_text(json.dumps({
        "paper_dir": str(checkpoint), "review_id": ticket["review_id"], "project_file": str(archive),
        "out": request["out"], "source_origins": origins, "scale": scale, "archive_sha256": signature,
    }, ensure_ascii=False, indent=2))
    editor.close()
