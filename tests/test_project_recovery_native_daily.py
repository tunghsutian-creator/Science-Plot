"""Recover selected retained science through native Qt, restarted Daily and fresh CLI."""

import base64
from contextlib import asynccontextmanager
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic

import pytest


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples", [2, 8])
def test_qt_recovery_native_pairs_and_restarted_daily(tmp_path, capfd, monkeypatch, samples):
    import anyio
    from jsonschema import Draft202012Validator
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtWidgets

    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_pages import PaperPages
    from sciplot_core.mcp_server.schemas import tool_definitions
    from test_mcp_stdio import _call, _parameters
    from test_project_history_recovery_native import prepare_restore_study, restore_request

    start = monotonic()
    fixture = prepare_restore_study(tmp_path, samples, capfd)
    built = monotonic()
    recipient = fixture["recv"]
    def issued_files():
        return {file for name in ("trusted", "erroneous") for file in Path(fixture[name]["folder"]).rglob("*")
                if file.is_file()}

    prior_issue_files = issued_files()
    assert len(prior_issue_files) == 30
    request = restore_request(fixture)
    review_dir = tmp_path / "joined transfer"
    review_tool, = [tool for tool in tool_definitions("daily") if tool.name == "sciplot_project_file_transfer_review"]
    Draft202012Validator(review_tool.input_schema).validate({"request": request, "review_dir": str(review_dir)})
    draft = tmp_path / "intake selections.json"
    draft.write_text(json.dumps({**{k: v for k, v in request.items()
                                   if k not in {"recipient", "expected_project_id", "expected_generation"}},
                                "review_dir": str(review_dir)}))

    def fingerprint(path):
        return sha256(path.read_bytes()).hexdigest(), path.stat().st_ino

    before = {path: fingerprint(path) for path in (recipient, *prior_issue_files)}
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(draft), ""))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    page = PaperPages(parent, recipient, request["expected_project_id"])
    page.show()
    errors, native = [], []

    def handoff():
        modal = app.activeModalWidget()
        try:
            assert isinstance(modal, NativePairReview)
            assert modal.choices.count() == 4 and "不发布" in modal.save.text()
            for i in range(modal.choices.count()):
                modal.choices.setCurrentIndex(i)
                item = modal.choices.currentData()
                assert not modal.after.pixmap().isNull()
                detail = modal.detail.toPlainText()
                assert item["label"] in detail
                assert all(text in detail for text in ("科研数据取自历史", "保留兼容的当前样式", "恢复所选历史样式", "不发布或覆盖", "不自动采用恢复后的数据"))
                assert fixture["excluded_sha"] not in detail
                if "before_path" in item:
                    assert not modal.before.pixmap().isNull()
                    native.append((i + 1, item["label"], item["before_sha256"], "before"))
                else:
                    assert modal.before.pixmap().isNull()
                native.append((i + 1, item["label"], item["sha256"], "after"))
            assert len(native) == 8
            assert modal.save.isEnabled() and {path: fingerprint(path) for path in before} == before
            delegate, = [button for button in modal.buttons.buttons() if "AI" in button.text()]
            delegate.click()
        except Exception as error:
            errors.append(error)
            if modal is not None:
                modal.reject()

    timer = QtCore.QTimer(page)
    timer.setSingleShot(True)
    timer.timeout.connect(handoff)
    timer.start(0)
    try:
        page.transfer_in.click()
        assert not errors, errors
        assert "保留原审核" in page.status.text(), page.status.text()
        ticket = json.loads(page.status.text().splitlines()[-1])
        assert {path: fingerprint(path) for path in before} == before
    finally:
        timer.stop()
        page.close()
        page.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    reviewed = monotonic()

    @asynccontextmanager
    async def transport():
        params = _parameters()
        params.args[:] = ["-m", "sciplot_core.cli", "mcp", "--profile", "daily"]
        with (tmp_path / "daily-transfer-stderr.log").open("a") as stderr:
            async with stdio_client(params, errlog=stderr) as streams:
                yield streams

    async def verify_then_restart_and_commit():
        async with Client(transport(), read_timeout_seconds=150) as client:
            pending = await _call(client, "sciplot_project_file_transfer_inspect", {"review_dir": ticket["review_dir"]})
            assert pending["status"] == "needs_review" and pending["review_id"] == ticket["review_id"]
            assert [(entry["position"], entry["label"], entry["sha256"], entry.get("scope", "after"))
                    for entry in pending["preview_resources"]] == native
            for entry in pending["preview_resources"]:
                resource = await client.read_resource(entry["uri"])
                proof, = resource.contents
                assert proof.mime_type == "application/pdf"
                assert sha256(base64.b64decode(proof.blob)).hexdigest() == entry["sha256"]
        async with Client(transport(), read_timeout_seconds=150) as client:
            # Fresh transport. Do not use its result as the authoritative receipt.
            await _call(client, "sciplot_project_file_transfer_approve", ticket)

    anyio.run(verify_then_restart_and_commit)
    approved = monotonic()
    assert fingerprint(recipient) != before[recipient]
    assert issued_files() == prior_issue_files
    assert {path: fingerprint(path) for path in prior_issue_files} == {path: before[path] for path in prior_issue_files}
    moved = recipient.rename(tmp_path / "moved edited recipient.sciplot")
    installed = fingerprint(moved)
    prefix = [sys.executable, "-m", "sciplot_core.cli", "project"]
    options = [ticket["review_dir"], "--recipient", str(moved), "--json"]
    lookup = json.loads(subprocess.check_output([*prefix, "transfer-inspect", *options], text=True))
    replay = json.loads(subprocess.check_output([*prefix, "transfer-approve", *options,
                                                 "--review-id", ticket["review_id"]], text=True))
    assert lookup["review_id"] == replay["review_id"] == ticket["review_id"] and lookup["result"] == replay["result"]
    assert {item["page_token"]["page_id"] for item in lookup["result"]["pages"]} == {"main", "si"}
    assert fingerprint(moved) == installed
    print(json.dumps({"samples": samples, "native_seed_seconds": built-start,
                      "qt_review_seconds": reviewed-built, "daily_restart_approve_seconds": approved-reviewed,
                      "moved_offline_cli_lookup_replay_seconds": monotonic()-approved}))
