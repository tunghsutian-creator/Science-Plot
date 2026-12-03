"""Compare real independent physical acquisitions with the existing Qt/Daily review."""

from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from time import monotonic
import base64

import pytest


@pytest.mark.comprehensive
@pytest.mark.parametrize(("samples", "visit"), [(2, "B"), (8, "C")])
def test_reference_repeat_native_review_handoff(tmp_path, samples, visit):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtWidgets

    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_group_review import run_group_review
    from sciplot_core.task_groups import inspect_group
    from test_experimental_repeat_native import (
        independent_cohort, reference_fixture_native, repeat_answers, repeat_request,
    )
    from test_mcp_stdio import _call, _parameters
    from test_reviewed_paper_intake_native import _cli, wire

    baseline, archive, first = reference_fixture_native(tmp_path, samples)
    observed = independent_cohort(tmp_path, samples, visit=visit)
    group = tmp_path / "Repeated experiment review"
    request = repeat_request(observed, archive, first, first)
    prefix = visit.lower()
    old = (sha256(archive.read_bytes()).hexdigest(), archive.stat().st_ino)
    started = monotonic()
    seen, errors = [], []

    @asynccontextmanager
    async def transport():
        params = _parameters()
        params.args[:] = ["-m", "sciplot_core.cli", "mcp", "--profile", "daily"]
        with (tmp_path / "repeat-daily-stderr.log").open("a") as stderr:
            async with stdio_client(params, errlog=stderr) as streams:
                yield streams

    async def prepare():
        async with Client(transport(), read_timeout_seconds=500) as client:
            pending = await _call(client, "sciplot_group_start", {"request": request, "group_dir": str(group)})
            actual = pending["reference_protocol"]
            assert actual["generation"] == first["generation"]
            assert len(actual["items"]) == 6
            for plan in actual["items"].values():
                assert plan["recipe"]["rule_id"] and plan["expected_revision"]
            assert (sha256(archive.read_bytes()).hexdigest(), archive.stat().st_ino) == old
            if pending["status"] == "needs_input":
                pending = await _call(client, "sciplot_group_resume",
                                      {"group": str(group), "responses": repeat_answers(observed, pending)})
            assert pending["status"] == "needs_review"
            return pending["review_id"]

    exact_id = anyio.run(prepare)
    staged = monotonic()
    snapshot = inspect_group(group)
    assert snapshot["review_id"] == exact_id
    comparisons = {row["item_id"]: row for row in snapshot["result"]["comparisons"]}
    comparable = {item for item, row in comparisons.items() if row["status"] == "comparable"}
    assert comparable == {prefix+"-"+role for role in (("modulus", "strength", "field") if visit == "B" else ("strength", "field"))}

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    host = QtWidgets.QWidget()

    def handoff():
        modal = app.activeModalWidget()
        try:
            assert isinstance(modal, NativePairReview)
            assert "独立复测" in modal.windowTitle() and "不发布" in modal.save.text()
            explicit_separation = False
            for i in range(modal.choices.count()):
                modal.choices.setCurrentIndex(i)
                row = modal.choices.currentData()
                assert not modal.after.pixmap().isNull()
                text = modal.detail.toPlainText()
                assert row["label"] in text and "参照实验保存版本" in text
                assert first["generation"] in text and "沿用测量规则" in text
                if row.get("role") == "comparison":
                    evidence = comparisons[row["item_id"]]
                    assert f"共同观测：{evidence['counts']['matched']}" in text
                    assert "未匹配（参照／本次）" in text
                if row.get("item_id") == prefix+"-modulus" and visit == "C" and row.get("role") == "cohort":
                    assert all(fragment in text for fragment in ("17 mm", "21 mm", "不计算差值"))
                    explicit_separation = True
                seen.append((row["kind"], row["label"], row["sha256"], row.get("role"), row.get("item_id")))
            assert sum(row[3] == "comparison" for row in seen) == len(comparable)
            if visit == "C":
                assert explicit_separation
            assert modal.save.isEnabled()
            assert (sha256(archive.read_bytes()).hexdigest(), archive.stat().st_ino) == old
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
        assert not ticket["saved"]
    finally:
        timer.stop()
        host.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    reviewed = monotonic()

    async def restart_and_approve():
        async with Client(transport(), read_timeout_seconds=300) as client:
            pending = await _call(client, "sciplot_group_inspect", {"group": str(group)})
            resources = pending["preview_resources"]
            assert [(item["kind"], item["label"], item["sha256"], item.get("role"), item.get("item_id"))
                    for item in resources] == seen
            assert pending["result"]["comparisons"] == snapshot["result"]["comparisons"]
            for item in resources:
                resource = await client.read_resource(item["uri"])
                proof, = resource.contents
                assert proof.mime_type == "application/pdf"
                assert sha256(base64.b64decode(proof.blob)).hexdigest() == item["sha256"]
        async with Client(transport(), read_timeout_seconds=300) as client:
            return await _call(client, "sciplot_group_resume", ticket["handoff"])

    accepted = anyio.run(restart_and_approve)
    saved = monotonic()
    assert accepted["status"] == "complete" and accepted["review_id"] == exact_id
    assert accepted["result"]["generation"] != first["generation"]
    moved = archive.rename(tmp_path / "Moved exact repeated experiment.sciplot")
    for original in (*baseline["originals"], *observed["originals"]):
        Path(original).unlink()
    immutable = (sha256(moved.read_bytes()).hexdigest(), moved.stat().st_ino)
    recovered = _cli("task", "group", "inspect", group, "--recipient", moved)
    replay = _cli("task", "group", "resume", group, "--review",
                  wire(tmp_path, "replay-independent-experiment",
                       {**ticket["handoff"]["review"], "recipient": str(moved)}))
    assert replay["status"] == recovered["status"] == "complete"
    assert replay["review_id"] == recovered["review_id"] == exact_id
    assert replay["result"] == recovered["result"]
    assert replay["result"]["comparisons"] == accepted["result"]["comparisons"]
    assert (sha256(moved.read_bytes()).hexdigest(), moved.stat().st_ino) == immutable
    print(f"repeat {samples}/{visit}: Daily verified intake+native {staged-started:.2f}s; "
          f"Qt {reviewed-staged:.2f}s; restarted Daily {saved-reviewed:.2f}s; "
          f"offline moved CLI {monotonic()-saved:.2f}s")
