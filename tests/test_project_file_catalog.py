"""Use a real archive and one shared native catalogue across its public clients."""
import hashlib
import json

import pytest
from mcp import Client

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog


def _request(observed, items, key):
    return {"expected_project_id": observed["project_id"], "expected_generation": observed["generation"],
            "idempotency_key": key, "items": [
                {"plot_id": row["plot_id"], "name": row.get("name")} for row in items]}


def _seal(path):
    from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session

    with project_file_read_session(path) as session:
        snapshot = session.store.snapshot()
        return ({name: spec["sha256"] for name, spec in snapshot["files"].items() if name != ".sciplot_semantic/index.json"},
                snapshot["sources"])


def _existing(tmp_path, number):
    from sciplot_core.project_commands import PreparedSource
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_managed_group import project_file_create_managed_group
    from test_project_file_append import _ordinary_request

    archive = tmp_path / "Draft.sciplot"
    raw, requests, sources = {}, {}, []
    for i in range(number):
        folder = tmp_path / f"existing-{i}"
        folder.mkdir()
        path = folder / "study.csv"
        data = f"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n40,{90+i}\n42,{88+i}\n44,{86-i}\n".encode()
        path.write_bytes(data)
        raw[path] = data
        request = requests[f"Figure{i:02}"] = _ordinary_request(path)
        aliases = tuple(row["source_id"] for row in request["data_binding"]["data_sources"])
        sources.append(PreparedSource(f"{i:032x}", str(path), hashlib.sha256(data).hexdigest(), data, aliases))
    created = project_file_create_managed_group(
        archive, idempotency_key="same-labels", request_identity={"raw": [source.version for source in sources]},
        figure_ids=tuple(requests), prepare=lambda: (requests, tuple(sources)), capabilities=COMPATIBILITY_CAPABILITIES)
    return archive, created, raw


@pytest.mark.comprehensive
def test_catalogue_group_titles_and_qt_cli_mcp_share_exact_order_without_figure_writes(tmp_path, monkeypatch, capsys):
    import anyio
    from PyQt6 import QtCore, QtTest, QtWidgets

    from sciplot_core.cli import main
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_catalog import CatalogDialog
    from sciplot_core.project_lifecycle import project_file_catalog as catalog_reader
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession
    from test_mcp_stdio import _parameters

    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    archive, created, raw = _existing(tmp_path, 12)
    existing = [item["plot_id"] for item in created["figures"]]
    for n, plot_id in enumerate(existing[:2]):
        compose({"action": "archive-apply", "project_file": str(archive), "page_id": f"page{n}",
                 "expected_revision": None, "operations": [
                     {"op": "create_page", "name": f"Page {n}", "rows": 1, "columns": 1, "width_mm": 100, "height_mm": 80},
                     {"op": "add_figure", "id": "panel", "plot_id": plot_id, "row": 0, "column": 0}]})
    before = project_file_catalog(archive)

    def cli(*args):
        code = main([*map(str, args), "--json"])
        output = json.loads(capsys.readouterr().out)
        assert code == 0, output
        return output

    def json_file(name, data):
        path = tmp_path / name
        path.write_text(json.dumps(data))
        return path

    request_items = []
    for i in range(6):
        folder = tmp_path / f"new-{i}"
        folder.mkdir()
        path = folder / "study.csv"
        data = f"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n40,{99+i}\n42,{97+i}\n44,{92-i}\n".encode()
        path.write_bytes(data)
        raw[path] = data
        request_items.append({"id": f"new-{i}", "label": f"测量循环 {i}", "request": {
            "version": 1, "action": "create", "sources": [str(path)], "append_to": str(archive),
            "expected_generation": before["generation"], "intent": {"x": {"quantity": "temperature"}, "y": {"quantity": "heat_flow"}}}})
    saves = []
    real_save = ProjectFileSession.save
    def save(session, *, expected_generation):
        stored = real_save(session, expected_generation=expected_generation)
        saves.append(stored.generation)
        return stored
    monkeypatch.setattr(ProjectFileSession, "save", save)
    result = cli("task", "group", "start", "--group-dir", tmp_path / "checkpoints",
                 "--request", json_file("request.json", {"version": 1, "title": "Six", "items": request_items}))
    assert result["counts"] == {"complete": 6} and saves == [result["archive_batch"]["saved"]["generation"]]
    imported = [item["plot_id"] for item in result["ordered_figures"]]
    moved = archive.rename(tmp_path / "Moved 探索.sciplot")
    for path, data in raw.items():
        assert path.read_bytes() == data
        path.unlink()
    immutable = _seal(moved)

    head_reads, real_read = [], catalog_reader._read_saved_project_file_figure
    def read_figure(session, entry, *, logical):
        assert logical
        head_reads.append(entry["plot_id"])
        return real_read(session, entry, logical=logical)
    with monkeypatch.context() as measure:
        measure.setattr(catalog_reader, "_read_saved_project_file_figure", read_figure)
        opened = cli("project", "catalog", moved)
    assert [row["plot_id"] for row in opened["items"]] == existing + imported
    assert [row["name"] for row in opened["items"][-6:]] == [f"测量循环 {i}" for i in range(6)]
    assert head_reads == existing  # Named figures never read plot documents merely to calculate a menu label.

    # Actual native Qt button and user events: edit one title and move it by one row.
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(moved, socket_path=None, timeout=5)
    window.show()
    modal_errors = []
    try:
        assert [window.figures.itemData(i) for i in range(window.figures.count())] == existing + imported
        [button] = [b for b in window.findChildren(QtWidgets.QPushButton) if b.text() == "管理项目图目录…"]
        def edit_catalogue():
            dialog = app.activeModalWidget()
            try:
                assert isinstance(dialog, CatalogDialog)
                dialog.figures.setCurrentRow(12)
                assert dialog.selected_plot_ids() == [imported[0]]
                dialog.name.selectAll()
                QtTest.QTest.keyClicks(dialog.name, "Hand edited")
                [up] = [b for b in dialog.findChildren(QtWidgets.QPushButton) if b.text() == "上移"]
                QtTest.QTest.mouseClick(up, QtCore.Qt.MouseButton.LeftButton)
                box = dialog.findChild(QtWidgets.QDialogButtonBox)
                QtTest.QTest.mouseClick(box.button(QtWidgets.QDialogButtonBox.StandardButton.Save),
                                        QtCore.Qt.MouseButton.LeftButton)
            except Exception as exc:
                modal_errors.append(exc)
                dialog.reject()
        QtCore.QTimer.singleShot(0, edit_catalogue)
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        assert not modal_errors, modal_errors
        assert len(saves) == 2 and _seal(moved) == immutable
        expect = existing[:11] + imported[:1] + existing[11:] + imported[1:]
        assert [window.figures.itemData(i) for i in range(window.figures.count())] == expect
        after = cli("project", "catalog", moved)
        assert [item["plot_id"] for item in after["items"]] == expect
        assert after["items"][11]["name"] == "Hand edited"

        async def peer():
            async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=75) as app:
                async def call(**values):
                    answer = await app.call_tool("sciplot_project_file_catalog", {"target": str(moved), **values})
                    assert not answer.is_error, answer.content
                    return answer.structured_content
                current = await call()
                assert current == after
                items = list(reversed(current["items"]))
                key = _request(current, items, "second-session-mcp-sort")
                repeated = await call(request=key)
                assert repeated["status"] == "saved"
                assert (await call(request=key))["status"] == "already_saved"
                return [item["plot_id"] for item in items]
        with capsys.disabled():
            reversed_plots = anyio.run(peer)
        window.refresh_on_reopen()
        assert [window.figures.itemData(i) for i in range(window.figures.count())] == reversed_plots
    finally:
        window.close()
        app.processEvents()
    assert _seal(moved) == immutable
    assert not list(tmp_path.glob("*.pdf"))


def test_catalogue_rejects_invalid_or_stale_order_and_recovers_a_saved_reply(tmp_path, monkeypatch):
    from sciplot_core.project_lifecycle import project_file
    from sciplot_core.project_lifecycle.errors import EngineError

    archive, _, _ = _existing(tmp_path, 2)
    start = project_file_catalog(archive)
    items = start["items"]
    before = file_sha256(archive)
    assert project_file_catalog(archive, _request(start, items, "unchanged"))["status"] == "unchanged"
    invalid = _request(start, [items[0], items[0]], "duplicate")
    with pytest.raises(EngineError, match="each current"):
        project_file_catalog(archive, invalid)
    with pytest.raises(EngineError, match="one line"):
        project_file_catalog(archive, _request(start, [{**items[1], "name": "one\ntwo"}, items[0]], "invalid"))
    assert file_sha256(archive) == before

    desired = _request(start, [{**items[1], "name": "样品 β"}, items[0]], "original")
    save = project_file.ProjectFileSession.save
    saved = []
    with monkeypatch.context() as fault:
        def persist_then_interrupt(self, *, expected_generation):
            receipt = save(self, expected_generation=expected_generation)
            saved.append(receipt.generation)
            raise project_file.ProjectFileSaveUnconfirmed(receipt)
        fault.setattr(project_file.ProjectFileSession, "save", persist_then_interrupt)
        with pytest.raises(EngineError, match="identical catalogue request"):
            project_file_catalog(archive, desired)
    assert len(saved) == 1 and file_sha256(archive) != before
    after = file_sha256(archive)
    receipt = project_file_catalog(archive, desired)
    assert receipt["status"] == "already_saved" and receipt["generation"] == saved[0]
    with pytest.raises(EngineError, match="different catalogue"):
        project_file_catalog(archive, {**desired, "items": list(reversed(desired["items"]))})
    with pytest.raises(EngineError, match="latest project"):
        project_file_catalog(archive, {**desired, "idempotency_key": "another"})
    assert file_sha256(archive) == after
    assert project_file_catalog(archive)["items"][0]["name"] == "样品 β"


def test_catalogue_stale_archive_vetoes_pack_but_late_collision_still_checks_sha(tmp_path, monkeypatch, capsys):
    from contextlib import contextmanager
    import os
    import shutil

    from sciplot_core.cli import main
    from sciplot_core.project_lifecycle import project_file

    archive, _, originals = _existing(tmp_path, 2)
    for source in originals:
        source.unlink()
    old = project_file_catalog(archive)
    immutable = _seal(archive)
    baseline = archive.read_bytes()

    winner = tmp_path / "Elsewhere.sciplot"
    shutil.copyfile(archive, winner)
    items = old["items"]
    won = project_file_catalog(winner, _request(
        old, [{**items[0], "name": "Other writer"}, items[1]], "winner"))
    assert won["generation"] != old["generation"] and _seal(winner) == immutable
    expected = winner.read_bytes()
    request = tmp_path / "rename.json"
    request.write_text(json.dumps(_request(
        old, [{**items[0], "name": "My edit"}, items[1]], "original editor")))

    def cli(code):
        result = main(["project", "catalog", str(archive), "--request", str(request), "--json"])
        captured = capsys.readouterr()
        assert result == code, captured.out + captured.err
        return json.loads(captured.out)

    pack = project_file._candidate
    check_current = project_file._current
    save = project_file.ProjectFileSession.save
    def run(when):
        archive.write_bytes(baseline)
        competitor = tmp_path / "competing-save.sciplot"
        shutil.copyfile(winner, competitor)
        packed, locked_hashes = [], []

        def save_open_session(session, **kwargs):
            if when == "before_pack":
                os.replace(competitor, archive)
            return save(session, **kwargs)

        @contextmanager
        def pack_candidate(*args, **kwargs):
            with pack(*args, **kwargs) as (stage, candidate):
                packed.append(stage.stat().st_size)
                if when == "after_pack":
                    assert os.stat(archive).st_ino != os.stat(competitor).st_ino
                    os.replace(competitor, archive)
                yield stage, candidate

        def read_locked_target(stream, *args, **kwargs):
            version = check_current(stream, *args, **kwargs)
            locked_hashes.append(version.sha256)
            return version

        with monkeypatch.context() as observe:
            observe.setattr(project_file.ProjectFileSession, "save", save_open_session)
            observe.setattr(project_file, "_candidate", pack_candidate)
            observe.setattr(project_file, "_current", read_locked_target)
            if when == "never":
                saved = cli(0)
                assert saved["status"] == "saved"
                saved_bytes = archive.read_bytes()
                assert cli(0)["status"] == "already_saved" and archive.read_bytes() == saved_bytes
                assert len(packed) == 1 and locked_hashes == [hashlib.sha256(baseline).hexdigest()]
                assert project_file_catalog(archive)["items"][0]["name"] == "My edit"
            else:
                assert cli(1)["reason_code"] == "project_file_generation_conflict"
                assert archive.read_bytes() == expected
                assert project_file_catalog(archive)["items"][0]["name"] == "Other writer"
                if when == "before_pack":
                    assert not packed and not locked_hashes
                else:
                    assert len(packed) == 1 and locked_hashes == [hashlib.sha256(expected).hexdigest()]
        assert not list(tmp_path.glob(".sciplot-save-*"))
        assert _seal(archive) == immutable

    for phase in ("before_pack", "after_pack", "never"):
        run(phase)
