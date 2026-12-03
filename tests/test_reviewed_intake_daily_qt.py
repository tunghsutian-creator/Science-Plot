"""Real native original-source approval handed across Qt, Daily and a fresh CLI."""

import base64
from contextlib import asynccontextmanager
from hashlib import sha256
from time import monotonic

import pytest


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples", [2, 8])
def test_intake_review_handoff(tmp_path, samples):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtWidgets

    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_group_review import run_group_review
    from sciplot_core.task_groups import inspect_group
    from test_mcp_stdio import _call, _parameters
    from test_reviewed_paper_intake_native import (
        _cli, _responses, intake_request, measured_fixture, wire,
    )

    fixture = measured_fixture(tmp_path, samples)
    root = fixture["root"]
    archive, group = root / "Reviewed intake.sciplot", root / "Intake receipt"
    request = intake_request(fixture, archive)
    wide_pages = request["archive_review"]["pages"]
    if samples == 8:
        compact = {**wide_pages[1], "rows": 1, "height_mm": 110, "panels": [
            {"item_id": member, "row": 0, "column": i} for i, member in enumerate(("spectrum", "strength", "field"))
        ]}
        request["archive_review"]["pages"] = [wide_pages[0], compact]
    started = monotonic()
    seen, errors = [], []
    original_hashes = [sha256(path.read_bytes()).hexdigest() for path in fixture["originals"]]

    @asynccontextmanager
    async def transport():
        params = _parameters()
        params.args[:] = ["-m", "sciplot_core.cli", "mcp", "--profile", "daily"]
        with (root / "daily-stderr.log").open("a") as stderr:
            async with stdio_client(params, errlog=stderr) as streams:
                yield streams

    async def initiate():
        async with Client(transport(), read_timeout_seconds=700) as client:
            pending = await _call(client, "sciplot_group_start", {"request": request, "group_dir": str(group)})
            assert pending["status"] == "needs_input" and not archive.exists()
            answers = _responses(fixture, pending)
            response = await client.call_tool("sciplot_group_resume", {"group": str(group), "responses": answers})
            proof = response.structured_content
            if samples == 8:
                assert response.is_error and proof["blocker"]["reason_code"] == "figure_display_stack_label_layout"
                assert proof["status"] == "blocked" and not archive.exists()
                assert proof["blocker"]["issues"][0]["panel_id"] == "spectrum"
                revision = {**proof["next_step"]["review_template"], "pages": wide_pages}
                proof = await _call(client, "sciplot_group_resume", {"group": str(group), "review": revision})
            else:
                assert not response.is_error, response.content
            assert proof["status"] == "needs_review" and not archive.exists()
            return proof["review_id"]

    exact_id = anyio.run(initiate)
    staged = monotonic()
    snapshot = inspect_group(group)
    assert snapshot["review_id"] == exact_id
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    host = QtWidgets.QWidget()

    def handoff():
        modal = app.activeModalWidget()
        try:
            assert isinstance(modal, NativePairReview)
            assert modal.choices.count() == 8 and "不发布" in modal.save.text()
            for i in range(modal.choices.count()):
                modal.choices.setCurrentIndex(i)
                item = modal.choices.currentData()
                assert modal.before.pixmap().isNull() and not modal.after.pixmap().isNull()
                text = modal.detail.toPlainText()
                assert item["label"] in text and "嵌入以下 5 个完整原件" in text
                assert str(archive) in text and all(digest in text for digest in original_hashes)
                seen.append((item["kind"], item["label"], item["sha256"]))
            assert modal.save.isEnabled() and not archive.exists()
            button, = [x for x in modal.buttons.buttons() if "AI" in x.text()]
            button.click()
        except Exception as error:
            errors.append(error)
            if modal is not None:
                modal.reject()

    timer = QtCore.QTimer(host)
    timer.setSingleShot(True)
    timer.timeout.connect(handoff)
    timer.start(0)
    try:
        ticket = run_group_review(group, snapshot, host)
        assert not errors, errors
        assert ticket["handoff"]["review"]["review_id"] == exact_id
        assert not ticket["saved"] and not archive.exists()
    finally:
        timer.stop()
        host.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    qt_done = monotonic()

    async def restart_and_save():
        async with Client(transport(), read_timeout_seconds=300) as client:
            pending = await _call(client, "sciplot_group_inspect", {"group": str(group)})
            assert pending["review_id"] == exact_id
            resources = pending["preview_resources"]
            assert [(item["kind"], item["label"], item["sha256"]) for item in resources] == seen
            for item in resources:
                resource = await client.read_resource(item["uri"])
                proof, = resource.contents
                assert proof.mime_type == "application/pdf"
                assert sha256(base64.b64decode(proof.blob)).hexdigest() == item["sha256"]
        async with Client(transport(), read_timeout_seconds=300) as client:
            return await _call(client, "sciplot_group_resume", ticket["handoff"])

    accepted = anyio.run(restart_and_save)
    saved = monotonic()
    assert accepted["status"] == "complete" and accepted["review_id"] == exact_id
    assert len(accepted["result"]["figures"]) == 6 and len(accepted["result"]["pages"]) == 2
    moved = archive.rename(root / "Moved approved intake.sciplot")
    for original in fixture["originals"]:
        original.unlink()
    fingerprint = sha256(moved.read_bytes()).hexdigest(), moved.stat().st_ino
    receipt = _cli("task", "group", "inspect", group, "--recipient", moved)
    replay = _cli("task", "group", "resume", group, "--review",
                  wire(root, "replay-moved", {**ticket["handoff"]["review"], "recipient": str(moved)}))
    assert receipt["status"] == replay["status"] == "complete"
    assert receipt["review_id"] == replay["review_id"] == exact_id
    assert receipt["result"] == replay["result"]
    assert (sha256(moved.read_bytes()).hexdigest(), moved.stat().st_ino) == fingerprint
    assert not archive.exists()
    print(f"intake {samples}: Daily source+native review {staged-started:.2f}s; "
          f"Qt handoff {qt_done-staged:.2f}s; Daily restart+save {saved-qt_done:.2f}s; "
          f"fresh CLI moved proof {monotonic()-saved:.2f}s")
