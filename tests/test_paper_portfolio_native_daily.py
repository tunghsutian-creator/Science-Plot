"""Review real current and retained paper proofs in Qt and hand them to Daily."""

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
def test_portfolio_qt_daily_restarted_cli_preserves_exact_archive(tmp_path, samples, capsys, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtWidgets

    from sciplot_core.plot_editor_pages import PaperPages
    from sciplot_core.plot_editor_paper_portfolio import PortfolioReview
    from test_mcp_stdio import _call, _parameters
    from test_paper_portfolio_two_checkpoints import portfolio_request, prepare_portfolio_study

    started = monotonic()
    study = prepare_portfolio_study(tmp_path, samples, capsys)
    prepared = monotonic()
    archive = study["archive"]
    review_dir, out = tmp_path / "paper-review", tmp_path / "release"
    request = portfolio_request(study, out)
    source_before = sha256(archive.read_bytes()).hexdigest()
    draft = tmp_path / "describe selected versions.json"
    draft.write_text(json.dumps({**{k: request[k] for k in ("title", "out", "items")}, "paper_dir": str(review_dir)}))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(draft), ""))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    paper = PaperPages(parent, archive, study["pid"])
    paper.show()
    errors, native, sealed = [], {}, {}

    def handoff():
        dialog = app.activeModalWidget()
        try:
            assert isinstance(dialog, PortfolioReview)
            assert dialog.items.count() == 5 and not dialog.release.isEnabled()
            for i in range(dialog.items.count()):
                dialog.items.setCurrentIndex(i)
                item = request["items"][i]
                assert item["label"] in dialog.fact.text()
                assert not dialog.image.pixmap().isNull()
                for record in dialog.ticket["items"][i]["exports"]:
                    path = Path(record["path"])
                    sealed[path] = (path.stat().st_ino, path.stat().st_mtime_ns, record["sha256"])
                    if record["format"] == "pdf":
                        native[i + 1] = record["sha256"]
            assert dialog.release.isEnabled()
            assert not out.exists() and sha256(archive.read_bytes()).hexdigest() == source_before
            dialog.delegate.click()
        except Exception as error:
            errors.append(error)
            if dialog is not None:
                dialog.reject()

    timer = QtCore.QTimer(paper)
    timer.setSingleShot(True)
    timer.timeout.connect(handoff)
    timer.start(0)
    try:
        paper.review_portfolio.click()
        assert not errors, errors
        assert "保留原审核" in paper.status.text(), paper.status.text()
        approval = json.loads(paper.status.text().splitlines()[-1])
        assert not out.exists() and sha256(archive.read_bytes()).hexdigest() == source_before
    finally:
        timer.stop()
        paper.close()
        paper.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    native_confirmed = monotonic()
    held_before = (review_dir / "paper.json").read_bytes()
    moved = archive.rename(tmp_path / "study-relocated.sciplot")

    @asynccontextmanager
    async def transport():
        params = _parameters()
        params.args[:] = ["-m", "sciplot_core.cli", "mcp", "--profile", "daily"]
        with (tmp_path / "daily-paper-stderr.log").open("a") as stderr:
            async with stdio_client(params, errlog=stderr) as streams:
                yield streams

    async def approve_from_restarted_daily():
        async with Client(transport(), read_timeout_seconds=100) as client:
            original = await _call(client, "sciplot_paper_inspect", {"paper": approval["paper"]})
            assert original["status"] == "blocked" and not original.get("preview_resources")
            wrong = await _call(client, "sciplot_paper_inspect", {"paper": approval["paper"],
                                                               "project_file": str(tmp_path / "not-that-project.sciplot")})
            assert wrong["status"] == "blocked" and not wrong.get("preview_resources")
            result = await _call(client, "sciplot_paper_inspect", {"paper": approval["paper"],
                                                                 "project_file": str(moved)})
            assert result["source_versions_current"] is True
            assert result["next_step"]["project_file"] == str(moved)
            assert (review_dir / "paper.json").read_bytes() == held_before
            assert not out.exists() and sha256(moved.read_bytes()).hexdigest() == source_before
            assert result["review_id"] == approval["review_id"]
            assert len(result["preview_resources"]) == len(native) == 5
            for evidence in result["preview_resources"]:
                resource = await client.read_resource(evidence["uri"])
                blob, = resource.contents
                assert blob.mime_type == "application/pdf"
                assert sha256(base64.b64decode(blob.blob)).hexdigest() == evidence["sha256"] == native[evidence["position"]]
                visual = await client.call_tool("sciplot_read_result", {"uri": evidence["visual_uri"]})
                assert not visual.is_error and any(part.type == "image" for part in visual.content)
                assert visual.structured_content["pdf_sha256"] == evidence["sha256"]
                assert visual.structured_content["occurrence"]["review_id"] == approval["review_id"]
            assert {path: (path.stat().st_ino, path.stat().st_mtime_ns, sha256(path.read_bytes()).hexdigest())
                    for path in sealed} == sealed
        # Restart the real tool before approving; media resources are session-local, the review must not be.
        async with Client(transport(), read_timeout_seconds=100) as client:
            await _call(client, "sciplot_paper_approve", {**approval, "project_file": str(moved)})

    anyio.run(approve_from_restarted_daily)
    adopted = monotonic()
    assert out.is_dir() and sha256(moved.read_bytes()).hexdigest() == source_before
    inventory = {p.relative_to(out): sha256(p.read_bytes()).hexdigest() for p in out.rglob("*") if p.is_file()}
    assert len(inventory) == 15
    observed = subprocess.run([sys.executable, "-m", "sciplot_core.cli", "task", "paper", "inspect",
                               approval["paper"], "--project-file", str(moved), "--json"], check=True, capture_output=True, text=True)
    receipt = json.loads(observed.stdout)
    assert receipt["review_id"] == approval["review_id"]
    assert receipt["status"] in {"published", "complete"}
    assert receipt["source_versions_current"] is True
    replayed = subprocess.run([sys.executable, "-m", "sciplot_core.cli", "task", "paper", "approve",
                               approval["paper"], "--review-id", approval["review_id"], "--project-file",
                               str(moved), "--json"], check=True, capture_output=True, text=True)
    assert json.loads(replayed.stdout)["review_id"] == approval["review_id"]
    print(json.dumps({"samples": samples, "prepare_native_both_checkpoints_seconds": prepared-started,
                      "qt_review_and_handoff_seconds": native_confirmed-prepared,
                      "daily_review_restart_and_adopt_seconds": adopted-native_confirmed,
                      "fresh_cli_lookup_and_replay_seconds": monotonic()-adopted}))
    assert {p.relative_to(out): sha256(p.read_bytes()).hexdigest() for p in out.rglob("*") if p.is_file()} == inventory


def test_portfolio_rejects_wrong_prior_identity_under_same_visible_caption():
    from sciplot_core.plot_editor_paper_portfolio import _origin_text, _require_exact_portfolio

    page = {"project_id": "paper", "page_id": "ms-si", "revision": 2, "generation": "kept",
            "member_sha256": "0" * 64}
    selected = {"kind": "page", "policy": "current", "label": "Response",
                "expected_page": page, "formats": ["pdf", "tiff_300", "source_data"],
                "reuse_from": {"page_id": "ms-si", "prior_label": "ResponseSI"}}
    previous = {"paper_dir": "/synthetic/issue", "review_id": "b" * 64}
    adopted = {**selected, "artifact_origin": {"kind": "prior_issue", "review_id": previous["review_id"],
                                              **selected["reuse_from"]}}
    _require_exact_portfolio([adopted], [selected], previous)
    assert "未重绘" in _origin_text(adopted) and "ms-si" in _origin_text(adopted)
    wrong_page = {**adopted, "expected_page": {**page, "page_id": "ms-main"}}
    wrong_issue = {**adopted, "artifact_origin": {**adopted["artifact_origin"], "review_id": "a" * 64}}
    with pytest.raises(ValueError, match="图序、标识"):
        _require_exact_portfolio([wrong_page], [selected], previous)
    with pytest.raises(ValueError, match="旧交付凭证"):
        _require_exact_portfolio([wrong_issue], [selected], previous)
