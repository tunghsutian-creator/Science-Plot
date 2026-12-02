"""Real native catalogue publication meets the same written receipt seen by CLI/MCP."""

import csv
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from sciplot_core.project_lifecycle.project_file_summary import project_file_figure


@pytest.mark.comprehensive
def test_catalogue_publication_uses_exact_order_and_same_native_paper_receipt(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PIL import Image
    import pymupdf
    from PyQt6 import QtCore, QtTest, QtWidgets
    from test_mcp_stdio import _call, _parameters
    from test_project_file_style_editor import _project

    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_catalog import CatalogDialog
    from sciplot_core.plot_editor_paper import CataloguePublication
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.task_papers import inspect_paper

    state = tmp_path / "application state"
    monkeypatch.setattr("platformdirs.user_state_path", lambda _name: state)
    archive, ids, originals = _project(tmp_path)
    original_hashes = {source.stem: sha256(raw).hexdigest() for source, raw in originals}
    for original, raw in originals:
        assert original.read_bytes() == raw
        original.unlink()
    archive = archive.rename(tmp_path / "Relocated ordered figures.sciplot")
    order = ["dsc", "ftir", "xy"]
    inspected = {}
    for name in ids:
        with project_file_figure(archive, ids[name]) as (_session, _owner, document):
            inspected[name] = document
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = PlotEditor(archive, socket_path=None, timeout=75)
    w.show()
    [open_catalogue] = [b for b in w.findChildren(QtWidgets.QPushButton) if b.text() == "管理项目图目录…"]
    seen, errors = {}, []
    target = tmp_path / "Publication package"
    forbidden = tmp_path / "Never output"
    output = forbidden
    titles = {
        "dsc": "Heat Flow",
        "ftir": "Wavenumber",
    }
    expected_names = [
        "001_F01.pdf", "001_F01_300dpi.tiff", "001_F01.vsz", "001_F01_Source Data.csv",
        "002_F02.pdf", "002_F02_300dpi.tiff", "002_F02_Source Data.csv",
        "003_F03_data_001.csv", "003_F03_data_002.csv", "003_F03_data_003.csv",
    ]
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(output), ""))
    buttons = QtWidgets.QDialogButtonBox.StandardButton

    def click(widget, modifier=QtCore.Qt.KeyboardModifier.NoModifier, at=QtCore.QPoint()):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton, modifier, at)

    def schedule(action):
        def guarded():
            dialog = app.activeModalWidget()
            try:
                action(dialog)
            except Exception as error:
                errors.append(error)
                active = app.activeModalWidget()
                if active is not None:
                    active.reject()
                if dialog is not None and active is not dialog:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, guarded)

    def select(catalogue):
        assert isinstance(catalogue, CatalogDialog) and not catalogue.publish.isEnabled()
        for index, name in enumerate(reversed(order)):  # Deliberately not the click order.
            item = next(catalogue.figures.item(i) for i in range(catalogue.figures.count())
                        if catalogue.figures.item(i).data(QtCore.Qt.ItemDataRole.UserRole)["plot_id"] == ids[name])
            click(catalogue.figures.viewport(), QtCore.Qt.KeyboardModifier.ControlModifier if index else
                  QtCore.Qt.KeyboardModifier.NoModifier, catalogue.figures.visualItemRect(item).center())
        assert catalogue.selected_plot_ids() == [ids[name] for name in order] and catalogue.publish.isEnabled()

    def change_saved(name, label):
        with project_file_figure(archive, ids[name]) as (_session, _owner, document):
            rev = document["revision"]
        with closing(PlotService()) as service:
            saved = service.intent(archive, {"mode": "apply", "plot_id": ids[name], "base_revision": rev,
                "idempotency_key": "catalogue-competitor-" + name, "property": "axis.label",
                "target_id": "axis:y", "value": label})
        assert saved["revision"] == rev + 1

    def configure(dialog, revisions):
        assert isinstance(dialog, CataloguePublication) and not dialog.publish.isEnabled()
        assert dialog.options.rowCount() == 3
        for row, name in enumerate(order):
            cell = dialog.options.item(row, 0)
            assert ids[name] in cell.toolTip() and f"r{revisions[name]}" in cell.text()
        def tick(box):
            box.setFocus()
            QtTest.QTest.keyClick(box, QtCore.Qt.Key.Key_Space)

        for row in (0, 1):
            source = dialog.checks[row]["source_data"]
            assert not source.isEnabled() and not dialog.checks[row]["editable_vsz"].isChecked()
            tick(dialog.checks[row]["pdf"])
            assert source.isEnabled()
            tick(dialog.checks[row]["tiff_300"])
            tick(source)
        tick(dialog.checks[0]["editable_vsz"])
        assert not dialog.checks[2]["source_data"].isEnabled()
        tick(dialog.checks[2]["plotted_csv"])
        assert not dialog.publish.isEnabled()  # Review before choosing a fresh target directory.
        click(dialog.choose)
        assert dialog.publish.isEnabled() and dialog.destination.text() == str(output), dialog.status.text()
        review = dialog.manifest.toPlainText()
        offset = -1
        for name in expected_names:
            assert review.index(name) > offset, review
            offset = review.index(name)
        assert "不会复制完整原件" in dialog.scope.text() and "独立可编辑 Veusz" in dialog.scope.text()
        return review

    def catalogue(action):
        def act(qt_dialog):
            select(qt_dialog)
            schedule(action)
            click(qt_dialog.publish)
            click(qt_dialog.findChild(QtWidgets.QDialogButtonBox).button(buttons.Cancel))
        schedule(act)
        click(open_catalogue)
        assert not errors, errors

    try:
        pristine = archive.read_bytes()
        w.label.setText("unsaved presentation"); w.label.setModified(True)
        click(open_catalogue)
        assert w.label.text() == "unsaved presentation" and w.label.isModified()
        assert "草稿" in w.status.text() and archive.read_bytes() == pristine
        w.label.setModified(False)

        def cancel(dialog):
            configure(dialog, dict.fromkeys(order, 0))
            click(dialog.cancel)

        catalogue(cancel)
        assert archive.read_bytes() == pristine and not forbidden.exists() and not state.exists()

        def stale(dialog):
            configure(dialog, dict.fromkeys(order, 0))
            change_saved("dsc", "Contemporary Heat Flow")
            seen["race"] = archive.read_bytes()
            click(dialog.publish)
            assert "未出版" in dialog.status.text() and not forbidden.exists()
            assert dialog.checks[0]["source_data"].isChecked() and dialog.options.isEnabled()
            click(dialog.cancel)

        catalogue(stale)
        assert archive.read_bytes() == seen["race"]

        output = target
        compile_during_release = []
        real_compile = ManagedVeuszCompiler.compile_ir

        def audit_compile(compiler, ir, *args, **kwargs):
            compile_during_release.append(ir["scientific_hash"])
            return real_compile(compiler, ir, *args, **kwargs)

        def publish(dialog):
            seen["review"] = configure(dialog, {"dsc": 1, "ftir": 0, "xy": 0})
            change_saved("other", "Unselected figure changed")
            seen["current"] = archive.read_bytes()
            with monkeypatch.context() as observer:
                observer.setattr(ManagedVeuszCompiler, "compile_ir", audit_compile)
                click(dialog.publish)
            assert "已出版 3 张图" in dialog.status.text(), dialog.status.text()
            assert dialog.inspect.isEnabled()
            click(dialog.inspect)
            seen["manifest"] = dialog.manifest.toPlainText()
            seen["checkpoint"] = Path(seen["manifest"].split("共同回执：", 1)[1])
            click(dialog.cancel)

        catalogue(publish)
        assert archive.read_bytes() == seen["current"]
        assert set(compile_during_release) <= {inspected[n]["scientific_hash"] for n in ("dsc", "ftir")}
        assert len(compile_during_release) == len(set(compile_during_release))
        assert {f.name for f in target.iterdir()} == set(expected_names)
        checkpoint = seen["checkpoint"]
        assert checkpoint.is_relative_to(state) and (checkpoint / "paper.json").exists()
        assert not checkpoint.is_relative_to(target)
        receipt = inspect_paper(checkpoint)
        assert receipt["ready_to_use"] and [item["plot_id"] for item in receipt["result"]["items"]] == [ids[n] for n in order]
        ordered_files = [value for item in receipt["result"]["items"] for value in item["exports"]]
        assert [value["relative_path"] for value in ordered_files] == expected_names
        assert all(sha256(Path(value["path"]).read_bytes()).hexdigest() == value["sha256"] for value in ordered_files)
        executable = Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"
        cli = subprocess.run([str(executable), "task", "paper", "inspect", str(checkpoint), "--json"],
                             capture_output=True, text=True, timeout=90)
        assert cli.returncode == 0, (cli.stdout, cli.stderr)
        assert json.loads(cli.stdout) == receipt

        async def peer():
            async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                              read_timeout_seconds=75) as mcp:
                capabilities = await _call(mcp, "sciplot_paper_capabilities", {
                    "project": str(archive), "figure_id": ids["dsc"],
                })
                assert "editable_vsz" in capabilities["archive_selection"]["formats"]
                assert capabilities["selection"]["expected_revision"]["revision"] == 1
                replay = await _call(mcp, "sciplot_paper_resume", {"paper": str(checkpoint)})
                assert replay["ready_to_use"]
                return await _call(mcp, "sciplot_paper_inspect", {"paper": str(checkpoint)})

        assert anyio.run(peer) == receipt
        assert archive.read_bytes() == seen["current"]
        first, second = receipt["result"]["items"][:2]
        assert first["mode"] == "independent_native_snapshot"
        assert first["managed_project_included"] is False and len(first["native_state_sha256"]) == 64
        assert "native_state_sha256" not in second
        for index, name in enumerate(("dsc", "ftir"), 1):
            stem = f"{index:03d}_F{index:02d}"
            pdf_path = target / f"{stem}.pdf"
            with pymupdf.open(pdf_path) as pdf:
                [page] = pdf
                assert titles[name] in page.get_text() and page.get_drawings() and not page.get_images()
                points = tuple(page.rect)[2:]
                assert points == pytest.approx((170, 156), abs=1)
            with Image.open(target / f"{stem}_300dpi.tiff") as tiff:
                assert tiff.info["dpi"] == (300, 300)
                assert tiff.size == pytest.approx(tuple(point * 300 / 72 for point in points), abs=2)
            with (target / f"{stem}_Source Data.csv").open() as stream:
                rows = list(csv.DictReader(stream))
            assert len(rows) == 18
            assert {row["plot_id"] for row in rows} == {ids[name]}
            assert {row["source_sha256"] for row in rows} == {original_hashes[name]}
            assert {row["pdf_sha256"] for row in rows} == {sha256(pdf_path.read_bytes()).hexdigest()}
            assert all("page_id" not in row for row in rows)
        # Load the single elected VSZ from another directory with no adjacent imports.
        from sciplot_core.plot_backends.managed_audit import native_state
        from sciplot_core.veusz_worker.document_edit import loaded_native_document

        portable = tmp_path / "Only native file" / "001_F01.vsz"
        portable.parent.mkdir()
        portable.write_bytes((target / portable.name).read_bytes())
        with loaded_native_document(portable) as native:
            snapshot = native_state(native)
            assert snapshot["datasets"] and not any(row["linked"] for row in snapshot["datasets"].values())
            assert any(row["type"] == "xy" for row in snapshot["widgets"].values())
        for data_name in expected_names[-3:]:
            assert len((target / data_name).read_text().splitlines()) == 4
    finally:
        w.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
