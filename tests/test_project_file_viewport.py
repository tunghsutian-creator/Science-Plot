"""Exact native .sciplot viewport, review, recovery, history and transport."""
from contextlib import closing, suppress
from pathlib import Path
import json
import os
import signal

import pytest

from socket_fixture_helpers import socket_directory
from test_mcp_stdio import _parameters


@pytest.mark.comprehensive
def test_native_archive_viewport_qt_and_mcp_keep_exact_science_and_history(tmp_path, monkeypatch, capsys):
    from PyQt6 import QtCore, QtTest, QtWidgets
    import anyio
    import pymupdf
    from mcp import Client

    from sciplot_core.cli import main
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_presentation import ArchivePresentationDraft
    from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_protocol.paths import read_owner
    from sciplot_core.project_lifecycle import project_file
    from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session
    from test_project_file_append import _coordinates

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    source, other = tmp_path / "Time Force.csv", tmp_path / "Sibling.csv"
    raw = b"Time,Force\ns,N\nSample A,Sample A\n0,-5\n1,0\n2,2\n2,3\n3,\n4,3\n5,-2\n"
    source.write_bytes(raw)
    other.write_bytes(raw.replace(b"0,-5", b"0,-3"))
    archive = tmp_path / "Study.sciplot"
    request_file = tmp_path / "viewport.json"

    def cli(*args, expected=0):
        assert main([*map(str, args), "--json"]) == expected
        return json.loads(capsys.readouterr().out)

    flags = ("--x", "time", "--y", "force")
    created = cli("task", "create", source, *flags, "--project-file", archive)["result"]
    sibling = cli("task", "create", other, *flags, "--append-to", archive,
                  "--expected-generation", created["generation"])["result"]
    plot = created["plot_id"]
    project = created["project_id"]
    assert source.read_bytes() == raw
    source.unlink()
    other.unlink()

    def add_page(page_id):
        return compose({"action": "archive-apply", "project_file": str(archive), "page_id": page_id,
                        "expected_revision": None, "operations": [
                            {"op": "create_page", "name": page_id, "rows": 1, "columns": 1,
                             "width_mm": 120, "height_mm": 100},
                            {"op": "add_figure", "id": "panel", "plot_id": plot, "row": 0, "column": 0},
                        ]})

    def opened():
        return cli("plot", "open", archive, "--figure", plot, "--direct")

    def command(action, request, *, expected=0):
        request_file.write_text(json.dumps(request))
        return cli("plot", action, archive, "--request", request_file, "--direct", expected=expected)

    def arg(current, key, **extra):
        return {"plot_id": plot, "base_revision": current["revision"], "idempotency_key": key,
                "expected_project_id": project, "expected_revision": current["revision_token"], **extra}

    before = opened()
    x = before["edit_targets"]["scale:x"]
    original_bounds = x["viewport"]["domain"]
    assert x["properties"] == ["scale.domain"] and x["viewport"]["unit"] == "s"
    command("intent", arg(before, "fix-ticks", mode="apply", property="axis.ticks", target_id="axis:x",
                          value=[0, 2, 5]))
    pane = add_page("paper")
    r1 = opened()
    old_bytes = archive.read_bytes()
    viewport = arg(r1, "crop", mode="plan", property="scale.domain", target_id="scale:x", value=[1, 3])
    assert command("intent", {**viewport, "mode": "apply"}, expected=1)["reason_code"] == "plot_intent_plan_required"
    assert command("intent", viewport, expected=1)["reason_code"] == "figure_fixed_ticks_domain_conflict"
    assert command("intent", {**viewport, "value": {"minimum": {"mode": "auto"},
        "maximum": {"mode": "auto"}, "transform": "log"}}, expected=1)["reason_code"] == "plot_intent_invalid"
    assert command("intent", {**viewport, "property": "scale.direction", "value": "descending"}, expected=1)["reason_code"] == "plot_intent_invalid"
    edits = [{key: viewport[key] for key in ("property", "target_id", "value")},
             {"property": "axis.ticks", "target_id": "axis:x", "value": {"mode": "automatic"}}]
    batch = arg(r1, "reviewed-batch", mode="plan", edits=edits)
    no_layer = {**batch, "edits": [{**edits[0], "value": [6, 7]}, edits[1]]}
    assert command("intent", no_layer, expected=1)["reason_code"] == "figure_empty_visible_layer"
    plan = command("intent", batch)
    assert plan["status"] == "needs_review" and plan["preview"]["mime_type"] == "image/png"
    assert plan["clipped_geometry"] and archive.read_bytes() == old_bytes
    same_generation_tamper = {**plan["apply_request"], "edits": [{**edits[0], "value": [0, 1]}, edits[1]]}
    assert command("intent", same_generation_tamper, expected=1)["reason_code"] == "plot_intent_plan_changed"
    add_page("another-page")
    present = archive.read_bytes()
    assert opened()["revision_token"] == r1["revision_token"]
    assert command("intent", plan["apply_request"], expected=1)["reason_code"] == "project_file_save_conflict"
    assert archive.read_bytes() == present

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, figure_id=plot, socket_path=None, timeout=5)
    window.show()
    failures = []
    approved = []
    published = []
    real_publish = project_file._publish

    def lose_reply(path, staged, candidate, baseline):
        result = real_publish(path, staged, candidate, baseline)
        if path == archive:
            published.append(candidate.receipt.generation)
            raise ProjectFileSaveUnconfirmed(candidate.receipt)
        return result

    def stage(accept):
        def check_candidate():
            dialog = app.activeModalWidget()
            try:
                assert dialog.windowTitle() == "核对当前图的修改"
                labels = dialog.findChildren(QtWidgets.QLabel)
                assert any("实际范围" in label.text() and "原始观测仍保留" in label.text() for label in labels)
                assert any(label.pixmap() is not None and not label.pixmap().isNull() for label in labels)
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                button = QtWidgets.QDialogButtonBox.StandardButton.Save if accept else QtWidgets.QDialogButtonBox.StandardButton.Cancel
                approved.append(accept)
                QtTest.QTest.mouseClick(buttons.button(button), QtCore.Qt.MouseButton.LeftButton)
            except Exception as exc:
                failures.append(exc)
                dialog.reject()

        def populate():
            draft = app.activeModalWidget()
            try:
                assert isinstance(draft, ArchivePresentationDraft)
                draft.target.setCurrentIndex(draft.target.findData("scale:x"))
                assert "当前实际范围" in draft.viewport.text() and draft.value.text() == "auto, auto"
                draft.value.setText("1, 3")
                QtTest.QTest.mouseClick(draft.add_edit, QtCore.Qt.MouseButton.LeftButton)
                draft.target.setCurrentIndex(draft.target.findData("axis:x"))
                draft.prop.setCurrentIndex(draft.prop.findData("axis.ticks"))
                draft.value.clear()
                QtTest.QTest.mouseClick(draft.add_edit, QtCore.Qt.MouseButton.LeftButton)
                QtCore.QTimer.singleShot(0, check_candidate)
                QtTest.QTest.mouseClick(draft.review, QtCore.Qt.MouseButton.LeftButton)
                if not accept or failures:
                    draft.reject()
            except Exception as exc:
                failures.append(exc)
                draft.reject()

        QtCore.QTimer.singleShot(0, populate)
        QtTest.QTest.mouseClick(window.presentation, QtCore.Qt.MouseButton.LeftButton)

    try:
        stage(False)
        assert not failures and approved == [False] and archive.read_bytes() == present
        with monkeypatch.context() as fault:
            fault.setattr(project_file, "_publish", lose_reply)
            stage(True)
        assert not failures and approved == [False, True] and len(published) == 1
        pending = window.archive_request
        assert pending is not None and not window.presentation.isEnabled()
        saved_bytes = archive.read_bytes()
        receipt = command("resume", archive_intent_lookup_request(pending))
        assert receipt["revision"] == 2 and command("intent", pending)["status"] == "already_saved"
        assert archive.read_bytes() == saved_bytes
        window.retry.click()
        assert window.summary["revision"] == 2 and window.archive_request is None
        assert window.summary["edit_targets"]["scale:x"]["viewport"]["domain"] == [1., 3.]
        assert window.summary["revision_token"].scientific_hash == r1["scientific_hash"]
        with project_file_read_session(archive) as session:
            assert session.opened_generation == published[0]
        after = opened()

        async def peer(parameters):
            async with Client(parameters, read_timeout_seconds=75) as client:
                async def call(name, **params):
                    res = await client.call_tool(name, params)
                    assert not res.is_error, res.structured_content
                    return res.structured_content

                read = await call("sciplot_project_open", target=str(archive), figure_id=plot)
                assert read["revision_token"] == receipt["revision_token"]
                target = read["edit_targets"]["scale:x"]
                assert target["viewport"]["domain"] == [1., 3.] and target["viewport"]["direction"] == "ascending"
                auto = {side: {"mode": "auto"} for side in ("minimum", "maximum")}
                plan = await call("sciplot_plot_intent", plot=str(archive), request=arg(after, "mcp-auto",
                                  mode="plan", property="scale.domain", target_id="scale:x", value=auto))
                assert plan["status"] == "needs_review" and not plan["clipped_geometry"]
                assert archive.read_bytes() == saved_bytes
                return await call("sciplot_plot_intent", plot=str(archive), request=plan["apply_request"])

        with socket_directory(prefix="sp-viewport-") as directory:
            socket = Path(directory) / "engine.sock"
            parameters = _parameters(cli=True, profile="daily")
            parameters.env = {**(parameters.env or {}), "SCIPLOT_ENGINE_SOCKET": str(socket)}
            try:
                with capsys.disabled():
                    reopened = anyio.run(peer, parameters)
            finally:
                with suppress(OSError):
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        assert reopened["revision"] == 3 and reopened["scientific_hash"] == r1["scientific_hash"]
        current = opened()
        assert current["edit_targets"]["scale:x"]["viewport"]["domain"] == original_bounds
        done = archive.read_bytes()
        with monkeypatch.context() as no_render:
            no_render.setattr(ManagedVeuszCompiler, "compile_ir",
                              lambda *_a, **_kw: pytest.fail("same viewport was previewed"))
            no_op = command("intent", arg(current, "same-current", mode="plan", property="scale.domain",
                                          target_id="scale:x", value={"minimum": {"mode": "auto"}, "maximum": {"mode": "auto"}}))
        assert no_op["status"] == "no_change" and "apply_request" not in no_op and archive.read_bytes() == done
        assert command("intent", plan["apply_request"], expected=1)["reason_code"] == "document_revision_conflict"

        with project_file_figure(archive, plot) as (session, owner, document):
            assert _coordinates(owner, document) == {"x": [0., 1., 2., 2., 3., 4., 5.], "y": [-5., 0., 2., 3., None, 3., -2.]}
            matches = [(name, version) for name, versions in session.store.snapshot()["sources"].items()
                       for version, item in versions.items() if item["locator"] == str(source)]
            [(name, version)] = matches
            assert session.store.resolve_source(name, version).read_bytes() == raw
        still = compose({"action": "archive-inspect", "project_file": str(archive), "page_id": "paper"})
        assert still["revision"] == pane["revision"] and still["panels"] == pane["panels"]
        assert still["source_issues"][0]["change"] == "presentation"

        with closing(PlotService()) as service:
            assert service.open(archive, sibling["plot_id"])["revision_token"] == sibling["revision_token"]
            exports = []
            for label, token in (("cropped", receipt["revision_token"]), ("automatic", reopened["revision_token"])):
                exports.append(service.export(archive, handoff={"output_dir": str(tmp_path / label),
                    "formats": ["pdf"], "plot_id": plot, "revision": token["revision"],
                    "expected_revision": token, "expected_project_id": project,
                    **({"saved_revision": True} if label == "cropped" else {})}))
            with pymupdf.open(Path(exports[0]["exports"][0]["path"])) as fixed, pymupdf.open(Path(exports[1]["exports"][0]["path"])) as auto:
                assert fixed[0].rect == auto[0].rect and fixed[0].get_pixmap().samples != auto[0].get_pixmap().samples
                assert not fixed[0].get_images() and fixed[0].get_drawings() and auto[0].get_drawings()
        assert archive.read_bytes() == done
    finally:
        window.close()
        app.processEvents()
