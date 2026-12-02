"""Actual native desktop and Official Daily share one selected grouped publication."""

from contextlib import suppress
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys

import pytest


def _original(tmp_path: Path, groups: int, repeats: int) -> tuple[Path, Path, str]:
    original, project = tmp_path / "Measured groups.csv", tmp_path / "Measured groups.sciplot"
    with original.open("w", newline="") as sink:
        writer = csv.writer(sink)
        writer.writerow(("Sample", "Condition", "Strength (MPa)", "Specimen ID", "Unselected"))
        for category in range(groups):
            for condition in ("Dry", "Wet"):
                for k in range(repeats):
                    value: str | float = "" if k == 2 else (0.85, .04, 0.0, 0.0)[k % 4]
                    if isinstance(value, float) and category:
                        value = -value if (category, condition) == (1, "Wet") else value + category
                    writer.writerow((f"{category:02d}", condition, value, "UNSELECTED-ID", "PRIVATE-R17-DONOT-EXPORT"))
        for k in range(repeats):
            writer.writerow(("Omit", "" if k == 0 else "Dry", 4029, "UNSELECTED-ID", "PRIVATE-R17-DONOT-EXPORT"))
    digest = sha256(original.read_bytes()).hexdigest()
    categories = [f"{index:02d}" for index in range(groups)]
    request = {"version": 1, "action": "create", "source": str(original), "project_file": str(project),
               "categorical": {"source_sha256": digest, "mode": "mean_sample_sd_n", "sample_column": 0,
                   "condition_column": 1, "value_columns": [{"column_index": 2}], "include_categories": categories,
                   "category_order": categories, "condition_order": ["Dry", "Wet"], "category_aliases": {"00": "Control"},
                   "table_selection": {"sheet": None, "header_rows": [0], "data_start_row": 1,
                                       "data_end_row": (groups * 2 + 1) * repeats + 1}},
               "missing_values": "exclude"}
    wire = tmp_path / "confirmed groups.json"
    wire.write_text(json.dumps(request))
    return original, wire, digest


@pytest.mark.comprehensive
@pytest.mark.parametrize(("groups", "repeats"), [(2, 4), (10, 120)])
def test_moved_native_group_inspection_and_daily_selected_package(tmp_path, monkeypatch, groups, repeats):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtTest, QtWidgets
    import pymupdf
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_grouped_replicates import GroupedReplicateInspection
    from sciplot_core.plot_protocol.paths import read_owner

    original, request, digest = _original(tmp_path, groups, repeats)
    reply, _ = _run("task", "start", "--request", request, "--task-dir", tmp_path / "task", "--full")
    assert reply["status"] == "complete", reply
    saved = reply["result"]
    assert sha256(original.read_bytes()).hexdigest() == digest
    parent = tmp_path / "new location"
    parent.mkdir()
    archive = Path(saved["project_file"]).rename(parent / "Grouped comparison.sciplot")
    original.rename(tmp_path / "removed original source")
    baseline = archive.read_bytes()
    pins = {"expected_project_id": saved["project_id"], "expected_revision": saved["revision_token"]}

    token_file = tmp_path / "same revision token.json"
    token_file.write_text(json.dumps(saved["revision_token"]))
    summary, _ = _run("plot", "open", archive, "--figure", saved["plot_id"], "--direct")
    selector = summary["grouped_replicate_report"]["selector"]
    observations = []
    for layer, sample in summary["grouped_replicate_report"]["targets"].items():
        if sample["sample"] != "00":
            continue
        selected, _ = _run("plot", "open", archive, "--scope", "grouped_replicates", "--figure", saved["plot_id"],
                            "--project-id", saved["project_id"], "--revision-token", token_file, "--target-id", layer,
                            "--point-start", "0", "--point-end", "4", "--direct")
        observations.append((layer, selected))
    [(target, selected)] = [(layer, item) for layer, item in observations if item["group"]["condition"] == "Dry"]
    assert selector["expected_revision"] == pins["expected_revision"]
    assert selected["group"]["sample"] == "00" and selected["group"]["condition"] == "Dry"
    assert selected["group"]["category_label"] == "Control" and selected["group"]["label"] == "Dry"
    assert selected["group"]["n"] == repeats - 1 and selected["group"]["missing_n"] == 1
    assert selected["group"]["mean"] > 0 > selected["group"]["plotted"]["low"]
    assert [point["value"] for point in selected["points"]] == [.85, .04, None, 0.]
    assert [point["row_index"] for point in selected["points"]] == [1, 2, 3, 4]

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=75, figure_id=saved["plot_id"])
    window.show()
    errors, choices = [], []
    local, remote, blocked = [tmp_path / name for name in ("gui paper", "official paper", "must not exist")]

    def choose(*_args, **_kwargs):
        choices.append(True)
        return str(local if len(choices) == 1 else blocked), ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", choose)

    def details_action(*, stale=False):
        ran = []

        def interact():
            ran.append(True)
            dialog = app.activeModalWidget()
            try:
                assert isinstance(dialog, GroupedReplicateInspection)
                assert dialog.group.count() == groups * 2
                dialog.group.setCurrentIndex(dialog.group.findData(target))
                details = dialog.details.toPlainText()
                for item in ("00", "Dry", "图例：Dry", "分类轴标签：Control", f"n={repeats - 1}", "排除缺测 1", "ddof=1", "MPa", digest,
                             "行 3，列 2：缺测", str(selected["group"]["plotted"]["low"])):
                    assert item in details, details
                assert ": 4029" not in details and "PRIVATE-R17" not in details
                if repeats > 20:
                    QtTest.QTest.mouseClick(dialog.next, QtCore.Qt.MouseButton.LeftButton)
                    assert "21–40" in dialog.page_label.text() and "行 21，列 2" in dialog.details.toPlainText()
                if stale:
                    moved = archive.rename(archive.with_name("replaced while open.sciplot"))
                    archive.write_bytes(moved.read_bytes())
                QtTest.QTest.mouseClick(dialog.export, QtCore.Qt.MouseButton.LeftButton)
                expected_status = "已更改" if stale else "已导出修订 0"
                assert expected_status in dialog.notice.text(), dialog.notice.text()
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog is not None:
                    dialog.reject()

        [menu] = [item.menu() for item in window.menuBar().actions() if item.text() == "重复测量" and item.isVisible()]
        [action] = menu.actions()
        QtCore.QTimer.singleShot(0, interact)
        action.trigger()
        assert ran and not errors, errors or window.status.text()

    try:
        QtTest.QTest.qWait(140)
        assert window.viewer.__class__.__module__ == "veusz.windows.plotwindow"
        assert not window.viewer.pixmapitem.pixmap().isNull()
        assert window.summary["revision_token"].to_payload() == pins["expected_revision"]
        details_action()
        assert len(list(local.iterdir())) == 2 and archive.read_bytes() == baseline

        async def peer(parameters):
            async with Client(stdio_client(parameters, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
                read = await _call(client, "sciplot_project_open", {
                    "target": str(archive), "figure_id": saved["plot_id"], "description": {
                        **pins, "scope": "grouped_replicates", "target": target, "point_start": 0, "point_end": 4,
                    },
                })
                assert read["group"] == selected["group"] and read["points"] == selected["points"]
                return await _call(client, "sciplot_plot_export", {"plot": str(archive), "handoff": {
                    **pins, "plot_id": saved["plot_id"], "revision": saved["revision"],
                    "output_dir": str(remote), "formats": ["pdf", "source_data"],
                }})

        with socket_directory(prefix="sp-e17-", endpoints=("e.sock",)) as directory:
            socket = Path(directory) / "e.sock"
            monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
            try:
                receipt = anyio.run(peer, _parameters(cli=True, profile="daily"))
            finally:
                with suppress(OSError, TypeError, KeyError):
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        assert all(receipt[key] == pins["expected_revision"][key] for key in
                   ("plot_id", "revision", "scientific_hash", "presentation_hash"))

        def artifacts(path):
            [record], [pdf] = path.glob("*.csv"), path.glob("*.pdf")
            payload = record.read_text()
            assert all(text not in payload for text in ("UNSELECTED-ID", "PRIVATE-R17", str(original)))
            with record.open(newline="") as handle:
                evidence = list(csv.DictReader(handle))
            assert {row.pop("pdf_sha256") for row in evidence} == {sha256(pdf.read_bytes()).hexdigest()}
            assert {row["plot_id"] for row in evidence} == {saved["plot_id"]}
            assert len(evidence) == (repeats + 6) * groups * 2
            assert all(row["raw_value"] != "4029" for row in evidence)
            with pymupdf.open(pdf) as paper:
                page = paper[0]
                assert "Control" in page.get_text()
                assert page.get_drawings() and not page.get_images()
                return evidence, page.rect, page.get_pixmap().samples

        assert artifacts(local) == artifacts(remote)
        details_action(stale=True)
        assert len(choices) == 1 and not blocked.exists() and archive.read_bytes() == baseline
    finally:
        window.close()
        app.processEvents()
