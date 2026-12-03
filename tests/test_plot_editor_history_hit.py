"""History routes native hits through exact read-only evidence, never current."""
from contextlib import nullcontext
from types import SimpleNamespace

from PyQt6 import QtCore, QtTest, QtWidgets


def test_history_hit_overlay_uses_saved_revision_with_no_annotation(monkeypatch, tmp_path):
    from sciplot_core import plot_editor_history, plot_editor_native_hit, plot_editor_native_view
    from sciplot_core.panel_assembly import archive_selection
    from sciplot_core.project_lifecycle import project_file, project_file_mark_evidence
    from sciplot_core.project_lifecycle.contracts import RevisionToken

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    token = RevisionToken.from_payload({"plot_id": "plot:original", "revision": 1, "authority": "managed",
        "scientific_hash": "a" * 64, "presentation_hash": "b" * 64})
    scope = {"expected_project_id": "project:original", "expected_revision": token.to_payload()}
    session = SimpleNamespace(project_id="project:original", path=tmp_path / "archive.sciplot",
        matches_path=lambda path, *, exact: exact,
        store=SimpleNamespace(_validation_window=nullcontext))
    ir = {"test": "historical"}
    proof = {"family": "curve", "view_id": "view:a", "layer_id": "layer:a", "mark_id": "point:a", "index": 2}
    selections, reads, seen = [], [], []
    monkeypatch.setattr(project_file, "open_project_file_observation", lambda path: nullcontext(session))

    def selected(_reader, revision, policy):
        selections.append((revision, policy))
        return SimpleNamespace(ir=ir)
    monkeypatch.setattr(archive_selection.PageFigureReader, "selected_figure", selected)
    monkeypatch.setattr(plot_editor_native_view, "open_plot_view", lambda window, *_a, **_k: QtWidgets.QGraphicsView(window))

    def locate(viewer, native, at):
        assert native is ir
        seen.append(at)
        return [proof]
    monkeypatch.setattr(plot_editor_native_hit, "native_hits", locate)

    def lookup(path, **request):
        reads.append((path, request))
        return {"revision_token": token.to_payload(), "reference": proof,
                "evidence": {"sample": "Old", "coordinates": {}, "point": {}}}
    monkeypatch.setattr(project_file_mark_evidence, "mark_evidence", lookup)

    def show(inspection):
        assert inspection.add_peak.isHidden()
        assert "r1" in inspection.details.toPlainText()
        return QtWidgets.QDialog.DialogCode.Rejected
    monkeypatch.setattr(QtWidgets.QDialog, "exec", show)
    obs = QtWidgets.QDialog()
    obs.rows = QtWidgets.QPlainTextEdit(obs)
    obs._path, obs._token, obs._scope = session.path, token.to_payload(), scope
    obs._service = SimpleNamespace(backend=SimpleNamespace(compile_ir=lambda ir, out, *, preview:
        {"document": str(out / "document.vsz"), "document_sha256": "c" * 64}))
    plot_editor_history.ArchiveHistoryObservation._inspect_native(obs)
    app.processEvents()
    assert not obs.rows.toPlainText(), obs.rows.toPlainText()
    child = obs.findChild(QtWidgets.QMainWindow)
    inspector = child._history_hit_inspector
    point = inspector.overlay.rect().center()
    QtTest.QTest.mouseClick(inspector.overlay, QtCore.Qt.MouseButton.LeftButton, pos=point)
    assert seen == [QtCore.QPointF(point)]
    assert selections == [(token, "exact")]
    assert reads == [(session.path, {**scope, "policy": "exact", "reference": proof})]
    child.close()
    obs.deleteLater()


