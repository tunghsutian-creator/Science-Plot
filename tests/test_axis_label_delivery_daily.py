"""Real existing CLI and Daily share the exact optional selected delivery."""

from contextlib import suppress
import csv
import json
import os
from pathlib import Path
import signal
import sys

import pytest
from socket_fixture_helpers import audited_socket_directory  # noqa: F401


@pytest.mark.comprehensive
def test_current_axis_label_selected_finish_through_official_daily(tmp_path, monkeypatch, audited_socket_directory):  # noqa: F811
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    import pymupdf

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
    from sciplot_core.plot_protocol.paths import read_owner
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    socket = audited_socket_directory / "engine.sock"
    monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    raw = tmp_path / "Measured.csv"
    raw_rows = [(i, (i % 5) + 1) for i in range(60)]
    raw.write_text("Time,Stress\ns,Pa\nS1,S1\n" + "".join(f"{x},{y}\n" for x, y in raw_rows))
    original_sha = file_sha256(raw)
    archive, destination = tmp_path / "Study.sciplot", tmp_path / "Selected"

    def request(name, value):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value))
        return path

    created, _ = _run("task", "create", raw, "--rule", "ordinary_xy", "--x", "time", "--y", "stress",
                      "--project-file", archive, "--task-dir", tmp_path / "task", "--full")
    current = created["result"]
    target, = [key for key, row in current["edit_targets"].items()
               if row["kind"] == "axis" and row["label"].startswith("Time")]
    original = archive.read_bytes(), archive.stat().st_ino
    plan, _ = _run("plot", "intent", archive, "--direct", "--request", request("plan", {
        "mode": "plan", "plot_id": current["plot_id"], "base_revision": current["revision"],
        "expected_project_id": current["project_id"], "expected_revision": current["revision_token"],
        "idempotency_key": "physical-axis-delivery", "property": "axis.label", "target_id": target,
        "value": "Calibrated elapsed time", "delivery": {"output_dir": str(destination),
                                                      "formats": ["pdf", "tiff_300", "source_data"]}}))
    assert plan["status"] == "ready"
    assert not destination.exists() and (archive.read_bytes(), archive.stat().st_ino) == original
    approval = plan["apply_request"]
    raw.unlink()

    async def apply():
        async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                          read_timeout_seconds=75) as peer:
            return await _call(peer, "sciplot_plot_intent", {"plot": str(archive), "request": approval})

    try:
        saved = anyio.run(apply)
    finally:
        with suppress(OSError, TypeError, KeyError):
            os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    assert saved["status"] == "saved" and saved["revision"] == current["revision"] + 1
    assert saved["scientific_hash"] == current["scientific_hash"]
    delivery = saved["delivery"]
    assert delivery["status"] == "exported" and delivery["ready_to_use"]
    outputs = {item["format"]: Path(item["path"]) for item in delivery["exports"]}
    assert set(outputs) == {"pdf", "tiff_300", "source_data"}
    assert set(destination.iterdir()) == set(outputs.values())
    assert file_sha256(outputs["pdf"]) == delivery["pdf_sha256"]
    with outputs["source_data"].open() as table:
        rows = list(csv.DictReader(table))
    assert len(rows) == 120
    assert {row["source_sha256"] for row in rows} == {original_sha}
    assert {row["pdf_sha256"] for row in rows} == {delivery["pdf_sha256"]}
    for row in rows:
        assert float(row["raw_value"]) == raw_rows[int(row["row_0"]) - 3][int(row["column_0"])]
    with pymupdf.open(outputs["pdf"]) as pdf:
        [page] = pdf
        assert "Calibrated elapsed time" in page.get_text() and not page.get_images()
    frozen = archive.read_bytes(), archive.stat().st_ino
    lookup, _ = _run("plot", "resume", archive, "--request", request("lookup", archive_intent_lookup_request(approval)),
                     "--direct")
    assert lookup["revision_token"] == saved["revision_token"]
    assert lookup["delivery"]["pdf_sha256"] == delivery["pdf_sha256"]
    assert (archive.read_bytes(), archive.stat().st_ino) == frozen
