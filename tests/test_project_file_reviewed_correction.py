"""A real shared scientific candidate can be reviewed and published only once."""
import base64
from contextlib import closing
import json
from pathlib import Path

import anyio
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle import project_file, project_file_source_correction
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store.repository import FileProjectStore
from test_mcp_stdio import Client, _call, _parameters
from test_project_file_append import _coordinates
from test_project_file_source_correction import _request, _workbook


@pytest.mark.comprehensive
def test_reviewed_shared_source_saves_audited_overlay_without_repeating_science(tmp_path, capsys, monkeypatch):
    root = tmp_path.resolve()
    home = root / "private-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    old, new, unrelated = [root / key / "study.xlsx" for key in ("old", "new", "other")]
    _workbook(old)
    _workbook(new, modulus=13, reference=17)
    _workbook(unrelated, modulus=7)
    building = root / "build"
    building.mkdir()
    store = FileProjectStore(building)
    store.snapshot(import_legacy=True)
    ids = {}
    with closing(PlotService()) as service:
        for key, source, two in (("A", old, True), ("B", old, False), ("C", unrelated, False)):
            folder = root / key
            folder.mkdir()
            made = service.create(_request(folder, source, key, two=two), project=building)
            assert made["ready_to_use"], made
            ids[key] = made["plot_id"]
    archive = root / "article.sciplot"
    project_file.create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
    old_sha, new_sha = file_sha256(old), file_sha256(new)
    old.unlink()

    def cli(*argv, success=True):
        code = main([*map(str, argv), "--json"])
        data = json.loads(capsys.readouterr().out)
        assert (code == 0) is success, data
        return data

    def correction(value, success=True):
        request = root / "correction.json"
        request.write_text(json.dumps(value))
        return cli("plot", "replace-series-source", archive, "--request", request, "--direct", success=success)

    page = [{"op": "create_page", "name": "Current", "rows": 1, "columns": 1, "width_mm": 120, "height_mm": 75},
            {"op": "add_figure", "id": "a", "plot_id": ids["A"], "row": 0, "column": 0}]
    cli("compose", "archive-apply", archive, "--page", "main", "--operations", json.dumps(page))
    originals = cli("project", "sources", archive)
    selected, = [source for source in originals["sources"] if source["sha256"] == old_sha]
    request = {"mode": "review", "shared_source": {key: selected[key] for key in ("source_id", "sha256")},
               "source": str(new), "expected_project_id": originals["project_id"],
               "expected_generation": originals["generation"], "idempotency_key": "paper source evidence"}
    before_bytes = archive.read_bytes()
    baseline = file_sha256(archive)
    events: list[str] = []
    native = ManagedVeuszCompiler._run

    def watch(self, arguments):
        events.append(arguments[0])
        return native(self, arguments)

    monkeypatch.setattr(ManagedVeuszCompiler, "_run", watch)
    review = correction(request)
    assert len(events) == 4 and events.count("compile-plot-ir") >= 2
    assert review["status"] == "needs_review" and file_sha256(archive) == baseline
    assert set(row["plot_id"] for row in review["images"]) == {ids["A"], ids["B"]}
    assert review["page_bindings"][0]["status"] == "current"
    for image in review["images"]:
        assert image["scientific_audit"] == image["before_native"]["scientific_audit"] == "passed"
        for role in ("before_preview", "preview"):
            assert Path(image[role]["path"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            assert file_sha256(Path(image[role]["path"])) == image[role]["sha256"]
        assert image["before_preview"]["sha256"] != image["preview"]["sha256"]
        assert image["before_revision"]["revision"] == 0 and image["after_revision"]["revision"] == 1
        assert image["before_revision"]["presentation_hash"] == image["after_revision"]["presentation_hash"]
    approval = review["apply_request"]

    async def read_mcp_review():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=65) as client:
            result = await _call(client, "sciplot_project_file_replace_series_source", {
                "target": str(archive), "request": {**approval, "mode": "review_preview"}})
            assert result["review_id"] == review["review_id"]
            assert len(result["preview_resources"]) == 4
            wanted = {(row["plot_id"], scope): Path(row[role]["path"]).read_bytes()
                      for row in review["images"] for role, scope in (("before_preview", "before"), ("preview", "after"))}
            for item in result["preview_resources"]:
                read = await client.call_tool("sciplot_read_result", {"uri": item["uri"]})
                preview, = [part for part in read.content if part.type == "image"]
                assert base64.b64decode(preview.data) == wanted[item["plot_id"], item["scope"]]

    from socket_fixture_helpers import socket_directory
    from sciplot_core.plot_protocol.paths import read_owner
    from contextlib import suppress
    import os
    import signal

    with socket_directory(prefix="sp-r12-", endpoints=("e.sock",)) as socket_dir:
        socket = Path(socket_dir) / "e.sock"
        monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
        try:
            anyio.run(read_mcp_review)
        finally:
            with suppress(OSError, TypeError, KeyError):
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    assert len(events) == 4 and events.count("compile-plot-ir") >= 2 and file_sha256(archive) == baseline

    assert correction({**approval, "mode": "cancel"})["status"] == "cancelled"
    assert correction({**approval, "mode": "lookup"})["status"] == "missing"
    assert correction(approval, success=False)["reason_code"] == "project_file_correction_review_missing"
    assert file_sha256(archive) == baseline

    prepared = correction(request)
    approval = prepared["apply_request"]
    changed_path = Path(prepared["images"][0]["preview"]["path"])
    exact_png = changed_path.read_bytes()
    changed_path.write_bytes(b"changed")
    assert correction(approval, success=False)["reason_code"] == "project_file_correction_review_changed"
    changed_path.write_bytes(exact_png)
    original_new = new.read_bytes()
    _workbook(new, modulus=14, reference=17)
    assert correction(approval, success=False)["reason_code"] == "project_file_shared_source_changed"
    new.write_bytes(original_new)
    assert file_sha256(archive) == baseline

    # Competing editions invalidate the exact reviewed generation without a native rerun.
    rival = root / "other edition.sciplot"
    rival.write_bytes(archive.read_bytes())
    cli("compose", "archive-apply", rival, "--page", "main", "--operations",
        json.dumps([{"op": "set_label", "id": "a", "label": "(B)"}]))
    rival_bytes = rival.read_bytes()
    archive.write_bytes(rival_bytes)
    assert correction(approval, success=False)["reason_code"] == "project_file_generation_conflict"
    assert archive.read_bytes() == rival_bytes
    # Restoring this exact snapshot restores the saved input, not the proposed correction.
    archive.write_bytes(before_bytes)
    assert file_sha256(archive) == baseline
    events.clear()

    def no_rediscovery(*_args):
        pytest.fail("Approving a real reviewed correction must not reparse or rediscover source dependencies.")

    monkeypatch.setattr(project_file_source_correction, "_patches", no_rediscovery)
    save = project_file.ProjectFileSession.save
    saves = []

    def lose_reply(session, **kwargs):
        saves.append(session.path)
        result = save(session, **kwargs)
        raise project_file.ProjectFileSaveUnconfirmed(result)

    monkeypatch.setattr(project_file.ProjectFileSession, "save", lose_reply)
    rejected = correction(approval, success=False)
    assert rejected["reason_code"] == "project_file_save_unconfirmed"
    saved = file_sha256(archive)
    assert saves == [archive] and not events and saved != baseline
    new.unlink()
    receipt = correction({**approval, "mode": "lookup"})
    assert receipt["status"] == correction(approval)["status"] == "already_saved"
    assert receipt["page_bindings"][0]["status"] == "historical"
    assert saves == [archive] and not events and file_sha256(archive) == saved
    assert {token["plot_id"] for token in receipt["modified"]} == {ids["A"], ids["B"]}
    for key, identity in ids.items():
        with project_file_figure(archive, identity) as (session, owner, head):
            assert head["revision"] == (0 if key == "C" else 1)
            assert _coordinates(owner, head) == {"x": [0., 5., 5., 10.],
                                                "y": [7. if key == "C" else 13., 5., None, 15.]}
            if key != "C":
                before = owner.load_revision(owner.attachment.root, 0)["document"]
                assert _coordinates(owner, before)["y"] == [11., 5., None, 15.]
                assert before["presentation_hash"] == head["presentation_hash"]
                sources = session.store.snapshot()["sources"]
                new_id, = [source_id for source_id, versions in sources.items() if new_sha in versions]
                assert session.store.resolve_source(new_id, new_sha).read_bytes() == original_new
