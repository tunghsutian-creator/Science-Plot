"""Reopen one selected multi-donor transfer across actual Qt, Daily and fresh CLI."""

import base64
from contextlib import asynccontextmanager
from hashlib import sha256
import json
import subprocess
import sys
from time import monotonic

import pytest


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples", [2, 8])
def test_qt_donor_proof_daily_approval_and_cli_after_offline_move(tmp_path, capfd, monkeypatch, samples):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtWidgets

    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_pages import PaperPages
    from test_archive_historical_page_publication import _triplet
    from test_mcp_stdio import _call, _parameters
    from test_project_transfer_native_portfolio import transfer_fixture

    start = monotonic()
    fixture = transfer_fixture(tmp_path, samples, capfd)
    built = monotonic()
    recipient, donor_a, donor_b = (fixture[name] for name in ("recv", "a", "b"))
    request = fixture["request"]
    review_dir = tmp_path / "joined transfer"
    draft = tmp_path / "intake selections.json"
    draft.write_text(json.dumps({**{k: request[k] for k in ("transfer_key", "include_whole_originals", "donors")},
                                "review_dir": str(review_dir)}))

    def fingerprint(path):
        return sha256(path.read_bytes()).hexdigest(), path.stat().st_ino

    before = {path: fingerprint(path) for path in (recipient, donor_a, donor_b)}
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
            assert modal.choices.count() >= 3
            for i in range(modal.choices.count()):
                modal.choices.setCurrentIndex(i)
                item = modal.choices.currentData()
                assert not modal.after.pixmap().isNull()
                assert item["label"] in modal.detail.toPlainText() and fixture["art_sha"] in modal.detail.toPlainText()
                assert fixture["excluded_sha"] not in modal.detail.toPlainText()
                native.append((item["label"], item["sha256"]))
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
            assert [(entry["label"], entry["sha256"]) for entry in pending["preview_resources"]] == native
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
    assert [fingerprint(path) for path in (donor_a, donor_b)] == [before[donor_a], before[donor_b]]
    moved = recipient.rename(tmp_path / "moved edited recipient.sciplot")
    for donor in (donor_a, donor_b):
        donor.rename(donor.with_name("offline-" + donor.name))
    installed = fingerprint(moved)
    prefix = [sys.executable, "-m", "sciplot_core.cli", "project"]
    options = [ticket["review_dir"], "--recipient", str(moved), "--json"]
    lookup = json.loads(subprocess.check_output([*prefix, "transfer-inspect", *options], text=True))
    replay = json.loads(subprocess.check_output([*prefix, "transfer-approve", *options,
                                                 "--review-id", ticket["review_id"]], text=True))
    assert lookup["review_id"] == replay["review_id"] == ticket["review_id"] and lookup["result"] == replay["result"]
    assert {item["page_token"]["page_id"] for item in lookup["result"]["pages"]} == {"main-a", "main-b"}
    assert len(lookup["result"]["figures"]) == 4 and fingerprint(moved) == installed
    selected, = [row["page_token"] for row in lookup["result"]["pages"] if row["page_token"]["page_id"] == "main-b"]
    published = fixture["page_export"](moved, selected, tmp_path / "selected-offline-b")
    rows, scene = _triplet(published)
    original_rows, original_scene = _triplet(fixture["b_baseline"])
    assert scene == original_scene
    fields = ("record", "source_sha256", "sheet", "row_0", "column_0", "raw_value", "raw_unit")
    assert [tuple(r[k] for k in fields) for r in rows] == [tuple(r[k] for k in fields) for r in original_rows]
    assert {r["source_sha256"] for r in rows if r["record"] == "replicate"} == {fixture["sb"]}
    assert fingerprint(moved) == installed
    print(json.dumps({"samples": samples, "native_seed_seconds": built-start,
                      "qt_review_seconds": reviewed-built, "daily_restart_approve_seconds": approved-reviewed,
                      "moved_offline_cli_lookup_replay_seconds": monotonic()-approved}))
