import asyncio
import json
import re
from pathlib import Path

import pytest


def _comparison(fact, status, *, reason=None, prop="axis.label"):
    return {"id": fact * 64, "kind": "appearance", "status": status,
            "donor_project_id": fact * 32, "recipient_plot_id": "plot:parent",
            "property": prop, "target_id": "axis:x", "before": "X", "current": "Original",
            "proposed": "Returned", **({"reason": reason} if reason is not None else {})}


def test_qt_return_selection_requires_every_conflict_and_cannot_override_changed_science():
    from PyQt6 import QtWidgets
    from sciplot_core.plot_editor_return_review import ReturnConflictChoices, branch_return_text

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    rows = [{**_comparison("a", "conflict", reason="overlapping_field"), "can_take_return": True},
            _comparison("b", "unsupported", reason="measurement_changed_outside_granted_curve", prop="source_measurements"),
            _comparison("c", "ready")]
    dialog = ReturnConflictChoices(None, rows, [])
    dialog.show()
    app.processEvents()
    a, b = dialog.choices.values()
    assert not dialog.continue_review.isEnabled()
    assert a.findData("take_return") > 0 and b.findData("take_return") == -1
    a.setCurrentIndex(a.findData("keep_parent"))
    assert not dialog.continue_review.isEnabled()
    b.setCurrentIndex(b.findData("set_aside"))
    assert dialog.continue_review.isEnabled()
    assert dialog.resolutions() == [{"conflict_id": "a" * 64, "choice": "keep_parent"},
                                    {"conflict_id": "b" * 64, "choice": "set_aside"}]
    assert "可合并" in dialog.facts.toPlainText()
    measured = {**_comparison("d", "ready", prop="source_measurements"),
                "proposed": {"y": {"region": {"unit": "%", "column_index": 1}}},
                "physical_changes": {"y": {"count": 2, "first": {"row_index": 3, "before": 55.0, "after": 57.0}}}}
    details = branch_return_text({"comparisons": [*rows, measured], "impact": []})
    assert "原项目当前值" in details and "55.0 → 57.0 %" in details and "原始列 1" in details
    dialog.close()



def test_qt_competing_returns_offer_one_supported_winner_and_exact_native_page_pin():
    from PyQt6 import QtWidgets
    from sciplot_core.plot_editor_return_review import ReturnConflictChoices, branch_return_text

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    competing = [{**_comparison(c, "conflict", reason="competing_branch_field"), "can_take_return": True}
                 for c in ("a", "b")]
    dialog = ReturnConflictChoices(None, competing, [])
    first, second = dialog.choices.values()
    first.setCurrentIndex(first.findData("take_return"))
    assert not dialog.continue_review.isEnabled()
    second.setCurrentIndex(second.findData("take_return"))
    assert not dialog.continue_review.isEnabled() and "只能采用一份" in dialog.choice_status.text()
    first.setCurrentIndex(first.findData("set_aside"))
    assert dialog.continue_review.isEnabled()
    assert dialog.resolutions() == [{"conflict_id": "a" * 64, "choice": "set_aside"},
                                    {"conflict_id": "b" * 64, "choice": "take_return"}]
    second.setCurrentIndex(second.findData("set_aside"))
    assert dialog.continue_review.isEnabled() and {r["choice"] for r in dialog.resolutions()} == {"set_aside"}
    impact = {"page_id": "Main", "panel_id": "strength", "action": "rebind"}
    reviewed = {**impact, "prospective_binding": {"plot_id": "plot:parent", "revision": 3}}
    facts = branch_return_text({"comparisons": competing, "impact": [impact]}, [reviewed])
    assert facts.count("版面 Main / strength") == 1 and "plot:parent r3" in facts
    assert app is not None


@pytest.mark.comprehensive
def test_native_qt_handoff_signed_then_readable_through_cli_and_official_daily(tmp_path, monkeypatch):
    from mcp import Client
    from PyQt6 import QtCore, QtWidgets

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_editor_catalog import CatalogDialog
    from sciplot_core.plot_editor_editable_handoff import HandoffScopeDialog
    from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog
    from test_mcp_stdio import _call, _parameters
    from test_project_file_observed_peaks import _named
    from test_reviewed_paper_intake_native import _cli

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    source = tmp_path / "original.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nE1,E1\n100,0.01\n120,0.05\n140,0.02\n160,0.03\n")
    archive, output = tmp_path / "Study.sciplot", tmp_path / "Branch.sciplot"
    plot = _named(archive, source, "dsc_curve")["plot_id"]
    original = file_sha256(archive)
    record = project_file_catalog(archive)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_: (str(output), ""))
    dialog = CatalogDialog(None, record, lambda _: pytest.fail("Unexpected catalogue review"))
    dialog.show()
    dialog.figures.selectAll()
    app.processEvents()
    accepted, errors = False, []
    native_exec = QtWidgets.QDialog.exec

    def annotate_scope(window):
        if not isinstance(window, HandoffScopeDialog):
            return native_exec(window)
        def click_grant():
            try:
                assert not window.plan.isEnabled()
                for n in range(window.scope.count()):
                    item = window.scope.item(n)
                    note = item.data(QtCore.Qt.ItemDataRole.UserRole)
                    if note.get("target_id") == "axis:x" and note.get("property") == "axis.label":
                        item.setCheckState(QtCore.Qt.CheckState.Checked)
                assert window.plan.isEnabled()
                window.plan.click()
            except BaseException as exc:
                errors.append(exc)
                window.reject()
        QtCore.QTimer.singleShot(0, click_grant)
        return native_exec(window)

    def confirm(_parent, _title, message, **_):
        # Render review text but control approval to check the exact transition.
        assert "原项目会保存一份授权回执" in message and "原始文件" in message
        return accepted

    monkeypatch.setattr(QtWidgets.QDialog, "exec", annotate_scope)
    monkeypatch.setattr("sciplot_core.plot_editor_editable_handoff.confirm", confirm)
    dialog.issue.click()
    assert not errors and not output.exists() and file_sha256(archive) == original
    accepted = True
    dialog.issue.click()
    assert not errors and output.exists() and file_sha256(archive) != original
    match = re.search(r"[0-9a-f]{64}", dialog.feedback.text())
    assert match
    handoff = match.group()
    lookup = {"mode": "lookup", "expected_project_id": record["project_id"], "handoff_id": handoff}
    wire = tmp_path / "receipt.json"
    wire.write_text(json.dumps(lookup))
    receipt = _cli("project", "editable-handoff", archive, "--request", wire)
    assert receipt["status"] == "saved"
    assert receipt["allowed_edits"] == [{"kind": "appearance", "plot_id": plot, "property": "axis.label", "target_id": "axis:x"}]
    assert receipt["child_sha256"] == file_sha256(output)

    async def from_official_daily():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            actual = await _call(client, "sciplot_project_file_editable_handoff", {"target": str(archive), "request": lookup})
            assert actual["handoff_id"] == handoff and actual["figures"] == receipt["figures"]

    asyncio.run(from_official_daily())
    dialog.close()
