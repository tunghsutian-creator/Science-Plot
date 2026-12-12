"""A relocated standalone project hands off only its exact selected files."""

from contextlib import closing
import csv
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_protocol.paths import read_owner
from sciplot_core.project_lifecycle.attachment_index import Attachment, read_index
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import create_project_file
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.veusz_runtime import veusz_worker_environment


@pytest.mark.comprehensive
def test_relocated_project_file_selected_handoff_through_cli_and_daily_mcp(tmp_path, monkeypatch, isolated_qt_runtime):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PIL import Image
    from socket_fixture_helpers import socket_directory
    from test_figure_document import request_for_figure
    from test_mcp_stdio import _parameters
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    root = tmp_path.resolve()
    original = root / "old workspace"
    project = original / "project"
    project.mkdir(parents=True)
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    with closing(PlotService()) as service:
        create = request_for_figure(original)
        original_source, = create["data_binding"]["data_sources"]
        created = service.create(create, project=project)
        assert created["ready_to_use"], created
        saved = service.patch(Path(created["plot"]), {"plot_id": created["plot_id"], "base_revision": 0,
            "idempotency_key": "current-frequency-label", "intent_class": "presentation",
            "changes": [{"op": "set", "target": ["axis:xb"], "property": "axis.label",
                         "value": "Current frequency display"}]})
        assert saved["ready_to_use"] and saved["revision"] == 1, saved
    [entry] = read_index(store)["attachments"].values()
    assert entry["plot_id"] == saved["plot_id"] != entry["figure_id"]
    generation = store.snapshot()["generation"]
    warm = root / "warm.sciplot"
    warm_saved = create_project_file(warm, store, expected_generation=generation)
    cache = Attachment(store, entry).cache
    cache_path = cache / "state" / "export-cache.json"
    failure = json.loads(cache_path.read_text())
    failure["export"]["publication_qa"]["status"] = "failed"
    cache_path.write_text(json.dumps(failure))
    unready = root / "failed-qa.sciplot"
    unready_saved = create_project_file(unready, store, expected_generation=generation)
    # A bundle can retain derivatives. Remove only this fixture's disposable
    # tree to make sure the cold archive cannot reuse a built publication.
    shutil.rmtree(cache)
    archive = original / "原图.sciplot"
    archive_receipt = create_project_file(archive, store, expected_generation=generation)
    destination = root / "论文 (冷启动)"
    destination.mkdir()
    moved = archive.rename(destination / "频率数据.sciplot")
    shutil.rmtree(original)
    with project_file_figure(moved, saved["plot_id"]) as (_session, owner, document):
        assert document["revision"] == saved["revision"]
        assert not owner.exists(owner.attachment.root / "export-cache.json")

    sentinel = destination / "keep.txt"
    sentinel.write_text("unrelated file")
    alias = destination / "别名.sciplot"
    alias.symlink_to(moved)
    scratch = root / "scratch"
    scratch.mkdir()
    env = {**veusz_worker_environment(), "TMPDIR": str(scratch), "SCIPLOT_PYTHON": sys.executable,
           "MPLCONFIGDIR": str(root / "mpl")}
    plot_id, revision = saved["plot_id"], saved["revision"]

    def cli(output, *, target=moved, plot=plot_id, rev=revision, flags=(), failure=None):
        execution = subprocess.run(
            [str(REPO_ROOT / "skill/scripts/sciplot"), "plot", "export", str(target.relative_to(root)),
             "--output-dir", str(output), "--plot-id", plot, "--revision", str(rev), "--direct", "--json", *flags],
            env={**env, **({"SCIPLOT_VEUSZ_ROOT": str(root / "no-renderer")} if failure else {})},
            cwd=root, capture_output=True, text=True, timeout=90, check=False,
        )
        assert execution.returncode == int(failure is not None), execution.stdout + execution.stderr
        assert str(scratch) not in execution.stdout and str(original) not in execution.stdout
        assert not list(scratch.iterdir())
        result = json.loads(execution.stdout)
        if failure:
            assert result["reason_code"] == failure, result
        return result

    def verify(result, output, formats):
        assert result["kind"] == "sciplot_figure_handoff" and result["ready_to_use"] is True
        assert {key: result[key] for key in ("plot", "project_file", "project_id", "plot_id", "revision",
                "scientific_hash", "presentation_hash", "output_dir")} == {
            "plot": str(moved), "project_file": str(moved), "project_id": archive_receipt.project_id,
            "plot_id": plot_id, "revision": revision, "scientific_hash": saved["scientific_hash"],
            "presentation_hash": saved["presentation_hash"], "output_dir": str(output),
        }
        files = {item["format"]: Path(item["path"]) for item in result["exports"]}
        assert files.keys() == set(formats) and set(output.iterdir()) == set(files.values())
        assert all(file_sha256(Path(row["path"])) == row["sha256"] for row in result["exports"])
        if "pdf" in files:
            assert files["pdf"].read_bytes().startswith(b"%PDF-")
        if "tiff_300" in files:
            with Image.open(files["tiff_300"]) as raster:
                assert raster.format == "TIFF" and raster.info["dpi"] == pytest.approx((300, 300), abs=.1)
        return files

    occupied = destination / "occupied"
    occupied.mkdir()
    marker = occupied / "keep.txt"
    marker.write_bytes(b"do not replace")
    refused = destination / "not created"
    cli(occupied, failure="figure_handoff_destination_exists")
    cli(refused, plot="plot:unknown", failure="project_file_figure_not_found")
    cli(refused, plot=entry["figure_id"], failure="project_file_figure_not_found")
    cli(refused, rev=revision - 1, failure="figure_handoff_revision_conflict")
    for flag in ("--plotted-csv", "--editable-vsz"):
        cli(refused, rev=revision - 1, flags=(flag,), failure="figure_handoff_revision_conflict")
    cli(refused, target=alias, failure="project_file_invalid")
    assert not refused.exists() and list(occupied.iterdir()) == [marker] and marker.read_bytes() == b"do not replace"

    with closing(PlotService()) as service:
        selected_revision = service.open(moved, plot_id)["revision_token"]
    token_file = root / "selected-revision.json"
    token_file.write_text(json.dumps(selected_revision))
    pdf = destination / "just PDF"
    verify(cli(pdf, flags=("--revision-token", str(token_file))), pdf, ["pdf"])
    tiff = destination / "just TIFF"
    verify(cli(tiff, flags=("--tiff-only",)), tiff, ["tiff_300"])
    vsz = destination / "just editable VSZ"
    result = cli(vsz, flags=("--editable-vsz",))
    editable = verify(result, vsz, ["editable_vsz"])["editable_vsz"]
    assert editable.name == "figure.vsz" and result["managed_project_included"] is False
    assert result["mode"] == "independent_native_snapshot"
    assert "Current frequency display" in editable.read_text(encoding="utf-8")
    with loaded_native_document(editable) as reopened:
        assert sorted(dataset.data.tolist() for dataset in reopened.data.values()) == [[0., 5., 10.], [1., 5., 15.]]

    # The cold source handoff still audits the actual native file, but must
    # not invoke the document renderer to manufacture PDF/TIFF evidence.
    from sciplot_core.plot_backends import managed
    with monkeypatch.context() as selected:
        selected.setattr(managed, "export_studio_document", lambda *_args, **_kwargs:
                          pytest.fail("A selected source handoff rendered an unrequested image."))
        with closing(PlotService()) as service:
            for format in ("plotted_csv", "editable_vsz"):
                output = root / ("no ancillary render " + format)
                result = service.export(moved, handoff={"output_dir": str(output), "plot_id": plot_id,
                    "revision": revision, "formats": [format]})
                verify(result, output, [format])
        assert file_sha256(moved) == archive_receipt.sha256

    both = destination / "PDF and TIFF"
    data = destination / "just plotted CSV"
    with socket_directory(prefix="sp-file-handoff-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), **env, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def mcp_export():
            async with Client(stdio_client(parameters, errlog=sys.__stderr__), read_timeout_seconds=90) as mcp:
                async def selected(output, formats):
                    fields = {"output_dir": str(output), "plot_id": plot_id, "revision": revision,
                              "expected_revision": selected_revision, "formats": formats}
                    reply = await mcp.call_tool("sciplot_plot_export", {"plot": str(moved), "handoff": fields})
                    assert not reply.is_error, reply.structured_content
                    assert str(scratch) not in str(reply.structured_content) and str(original) not in str(reply.structured_content)
                    return reply.structured_content

                verify(await selected(both, ["tiff_300", "pdf"]), both, ["pdf", "tiff_300"])
                result = await selected(data, ["plotted_csv"])
                table = verify(result, data, ["plotted_csv"])["plotted_csv"]
                with table.open(newline="", encoding="utf-8") as stream:
                    headers, *values = csv.reader(stream)
                assert headers == ["Frequency", "Modulus"]
                assert [list(map(float, row)) for row in values] == [[0., 1.], [5., 5.], [10., 15.]]
                record, = result["exports"]
                assert result["coordinate_space"] == "scientific_layer_inputs"
                assert [column["unit"] for column in record["columns"]] == ["Hz", "Pa"]
                assert record["layers"][0]["sample"] == "Modulus"
                [provenance] = record["provenance"]["sources"]
                assert {key: provenance[key] for key in ("source_id", "sha256", "table_selection")} == {
                    key: original_source[key] for key in ("source_id", "sha256", "table_selection")}

        try:
            anyio.run(mcp_export)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)

    assert not original.exists() and not list(scratch.glob("sciplot-open-*"))
    assert file_sha256(moved) == archive_receipt.sha256 and sentinel.read_text() == "unrelated file"
    assert set(destination.iterdir()) == {moved, occupied, sentinel, alias, pdf, tiff, both, vsz, data}

    def never_build(*_args, **_kwargs):
        pytest.fail("An archive with an existing export cache must not rebuild it.")

    with closing(PlotService()) as service:
        monkeypatch.setattr(service, "_export", never_build)
        monkeypatch.setattr(service.backend, "export_selected", never_build)
        warm_out, blocked = root / "warm PDF", root / "no PDF after failed QA"
        handoff = {"output_dir": str(warm_out), "plot_id": plot_id, "revision": revision, "formats": ["pdf"]}
        warm_export = service.export(warm, handoff=handoff)
        [warm_pdf] = warm_export["exports"]
        assert warm_pdf["sha256"] == next(item["sha256"] for item in saved["exports"] if item["format"] == "pdf")
        warm_tiff = root / "warm TIFF"
        [cached_tiff] = service.export(warm, handoff={**handoff, "output_dir": str(warm_tiff), "formats": ["tiff_300"]})["exports"]
        assert cached_tiff["sha256"] == next(item["sha256"] for item in saved["exports"] if item["format"] == "tiff_300")
        for formats in (["pdf"], ["tiff_300"], ["plotted_csv"], ["editable_vsz"]):
            with pytest.raises(EngineError, match="handoff does not rebuild") as error:
                service.export(unready, handoff={**handoff, "output_dir": str(blocked), "formats": formats})
            assert error.value.reason_code == "figure_handoff_publication_unready" and not blocked.exists()
    assert file_sha256(warm) == warm_saved.sha256 and file_sha256(unready) == unready_saved.sha256

    def native_error(binding, output, formats):
        private_root = binding["root"]
        raise EngineError("native_error", f"Failed to open {private_root} from the old binding {original}",
                          evidence=str(private_root))

    with closing(PlotService()) as service:
        monkeypatch.setattr(service.backend, "export_selected", native_error)
        with pytest.raises(EngineError) as failed:
            service.export(moved, handoff={**handoff, "output_dir": str(refused)})
    assert failed.value.reason_code == "figure_handoff_publication_unready"
    assert "sciplot-open-" not in str(failed.value) and str(original) not in str(failed.value)
    assert failed.value.repair == {"action": "inspect_project_file_handoff", "project_file": str(moved),
                                   "project_id": archive_receipt.project_id}
    assert not refused.exists() and file_sha256(moved) == archive_receipt.sha256

    from sciplot_core.native_process import NativeRuntimeChanged

    def changed_runtime(*_):
        raise NativeRuntimeChanged("Native implementation or runtime changed.")

    with closing(PlotService()) as service:
        monkeypatch.setattr(service.backend, "export_selected", changed_runtime)
        with pytest.raises(NativeRuntimeChanged) as changed:
            service.export(moved, handoff={**handoff, "output_dir": str(refused)})
    assert changed.value.repair == {"action": "restart_local_plot_service", "automatic_retry": False}
    assert not refused.exists() and file_sha256(moved) == archive_receipt.sha256


def test_historical_fallback_only_allows_the_owned_completed_current_series_edit(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from copy import deepcopy
    from types import SimpleNamespace

    from sciplot_core.project_lifecycle import project_file_handoff as owner_module
    from sciplot_core.project_lifecycle.context import digest, transaction_path
    from sciplot_core.project_lifecycle.contracts import NormalizedCommand, RevisionToken

    def document(revision, science):
        return {"plot_id": "plot:selected", "plot_type": "ManagedPlot", "revision": revision,
                "scientific_hash": science * 64, "presentation_hash": "c" * 64}

    root = tmp_path / "selected namespace"
    runtime = tmp_path / "runtime-cache"
    prior = {"document": document(0, "a"), "binding": {"ir_hash": "prior"}}
    cache = root / "export-cache.json"
    current = document(1, "b")

    def install_transaction(kind, key, operation, *, phase="complete", value=None):
        request = {"idempotency_key": key, "intent_class": "scientific",
                   "plot_id": "plot:selected", "base_revision": 0,
                   "changes": [{"op": "set", "target": ["view:main"], "property": operation, "value": value or {}}]}
        command = NormalizedCommand.create(kind, request, expected_revision=RevisionToken.of(prior["document"]))
        journal = transaction_path(root, key)
        tx = {"normalized_command": command.to_payload(), "request": request, "phase": phase,
              "id": digest(key), "export_deferred": True, "document": deepcopy(current), "before": prior["document"]}
        head.update(transaction=tx["id"])
        records.clear()
        records.update({journal: tx, cache: {"export": {"ir_hash": "prior"}}})
        return tx

    head = {"document": current}
    records = {}
    owner = SimpleNamespace(runtime_path=lambda _: runtime, query_scope=lambda _: nullcontext(),
                            load_head=lambda _: head, exists=lambda path: path in records,
                            read=records.__getitem__, load_revision=lambda _, revision: prior)
    good = {"ready_to_use": True}
    monkeypatch.setattr(owner_module, "sealed_publication", lambda path, revision: good if path == root and revision == prior else None)
    series_key = "archive-series:" + "d" * 64
    install_transaction("patch", series_key, "source.append")
    assert owner_module._has_deferred_export(owner, root)
    # An invalid local cache remains evidence: it must not mask failure.
    runtime.write_text("damaged current cache")
    assert not owner_module._has_deferred_export(owner, root)
    runtime.unlink()

    install_transaction("patch", "manual-patch", "source.append")
    assert not owner_module._has_deferred_export(owner, root)
    install_transaction("patch", series_key, "series.display_label")
    assert not owner_module._has_deferred_export(owner, root)
    install_transaction("patch", series_key, "source.sha256")
    assert not owner_module._has_deferred_export(owner, root)
    install_transaction("patch", series_key, "source.sha256", value={"replacement_path": str(tmp_path / "selected.csv")})
    assert owner_module._has_deferred_export(owner, root)
    install_transaction("patch", series_key, "source.append", phase="prepared")
    assert not owner_module._has_deferred_export(owner, root)
    install_transaction("patch", series_key, "source.append")["document"]["scientific_hash"] = "f" * 64
    assert not owner_module._has_deferred_export(owner, root)
    install_transaction("patch", series_key, "source.append")
    good["ready_to_use"] = False
    assert not owner_module._has_deferred_export(owner, root)


@pytest.mark.comprehensive
def test_saved_receipt_delivers_previous_revision_without_replaying_edit(tmp_path, monkeypatch, capfd):
    import pymupdf
    from PyQt6 import QtWidgets
    from sciplot_core.cli import main
    from sciplot_core.plot_editor import PlotEditor

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    project, source = tmp_path / "Study.sciplot", tmp_path / "measured.csv"
    source.write_text("Time,Stress\ns,Pa\n0,0.1\n1,0.2\n")

    def cli(*args, expected=0):
        assert main([*map(str, args), "--json"]) == expected
        return json.loads(capfd.readouterr().out)

    created = cli("task", "create", source, "--x", "time", "--y", "stress", "--project-file", project)["result"]
    plot_id, project_id = created["plot_id"], created["project_id"]
    original = None
    for revision, title in enumerate(["Reviewed axis", "Newest axis"]):
        intent = {"mode": "plan", "plot_id": plot_id, "base_revision": revision, "idempotency_key": f"saved-{revision}",
                  "property": "axis.label", "target_id": "axis:x", "value": title}
        request = tmp_path / f"edit-{revision}.json"
        request.write_text(json.dumps(intent))
        plan = cli("plot", "intent", project, "--request", request, "--direct")
        request.write_text(json.dumps(plan["apply_request"]))
        saved = cli("plot", "intent", project, "--request", request, "--direct")
        assert saved["saved"] and saved["revision"] == revision + 1
        if revision == 0:
            original = plan["apply_request"]
        else:
            head = saved

    assert original is not None
    source.unlink()
    archive = project.rename(tmp_path / "moved.sciplot")
    archive_hash = file_sha256(archive)
    from sciplot_core.plot_engine.contracts import archive_intent_lookup_request

    lookup = tmp_path / "resume.json"
    lookup.write_text(json.dumps(archive_intent_lookup_request(original)))
    receipt = cli("plot", "resume", archive, "--request", lookup, "--direct")
    assert receipt["current_revision"] == 2 and receipt["revision"] == 1 and receipt["saved"]
    assert receipt["presentation_hash"] != head["presentation_hash"]
    assert file_sha256(archive) == archive_hash

    receipt_path, token_path = tmp_path / "receipt.json", tmp_path / "token.json"
    receipt_path.write_text(json.dumps(receipt))
    token_path.write_text(json.dumps(receipt["revision_token"]))
    delivery = tmp_path / "release"
    blocked = cli("plot", "export", archive, "--plot-id", plot_id, "--revision", 1, "--revision-token", token_path,
                  "--output-dir", delivery, "--direct", expected=1)
    assert not delivery.exists() and blocked["reason_code"] == "figure_handoff_revision_conflict"

    def export_to(root, *, expected=0, witness=receipt_path):
        return cli("plot", "export", archive, "--saved-receipt", witness, "--output-dir", root, "--direct", expected=expected)

    def check_pdf(path):
        with pymupdf.open(path) as pdf:
            assert pdf[0].get_drawings() and not pdf[0].get_images()
            labels = pdf[0].get_text()
            assert "Reviewed axis" in labels and "Newest axis" not in labels

    output = export_to(delivery)
    assert output["saved_revision"] and output["revision_token"] == receipt["revision_token"]
    assert output["current_revision"] == 2 and output["project_id"] == project_id
    [record] = output["exports"]
    check_pdf(record["path"])
    assert record["sha256"] == file_sha256(Path(record["path"]))
    assert export_to(delivery, expected=1)["reason_code"] == "figure_handoff_destination_exists"

    wrong = tmp_path / "foreign.json"
    for wrong_fields, reason in (
        ({"project_id": "foreign-project"}, "project_file_identity_conflict"),
        ({"revision_token": {**receipt["revision_token"], "presentation_hash": "e" * 64}}, "figure_handoff_revision_conflict"),
        ({"saved": False}, "figure_handoff_saved_receipt_required"),
    ):
        wrong.write_text(json.dumps({**receipt, **wrong_fields}))
        refused = tmp_path / "never-written"
        assert export_to(refused, expected=1, witness=wrong)["reason_code"] == reason
        assert not refused.exists()

    # Desktop checks the original operation (no reapply) and uses the same historical delivery.
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, figure_id=plot_id, socket_path=None, timeout=2)
    try:
        menu = window.menuBar().actions()[0].menu()
        assert window.summary["revision"] == 2 and not window.export_saved.isEnabled()
        pdf, tiff, dual, source_data = menu.actions()
        assert [pdf, tiff] == [window.export_pdf, window.export_tiff]
        assert "PDF + 300 dpi TIFF" in dual.text()
        assert window.summary["supports_figure_source_data"] and source_data.isEnabled()
        assert source_data.text() == "导出当前图 PDF + 本图原始行到新文件夹…"
        window._show_archive_unconfirmed(original)
        assert menu.actions() == [pdf, tiff, dual] and not any(action.isEnabled() for action in menu.actions())
        window._confirm_archive()
        assert window.summary["revision"] == 2 and window.export_saved.isEnabled()
        assert menu.actions() == [pdf, tiff, dual, window.export_saved, source_data]
        assert window.export_saved.data()["revision_token"] == receipt["revision_token"]
        assert source_data.isEnabled()
        qt_pdf = tmp_path / "native-recovered.pdf"
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(qt_pdf), ""))
        window.export_saved.trigger()
        assert qt_pdf.is_file(), window.status.text()
        check_pdf(qt_pdf)
    finally:
        window.close()
        app.processEvents()

    # The published MCP tool uses the same typed handoff after a real stdio process restart.
    from importlib.util import find_spec
    if find_spec("mcp") is not None:
        import anyio
        from socket_fixture_helpers import socket_directory
        from mcp.client.stdio import stdio_client
        from test_mcp_stdio import Client, _call, _parameters

        with socket_directory(prefix="sp-saved-receipt-", dir="/tmp") as directory:
            socket = Path(directory) / "engine.sock"
            params = _parameters(cli=True, profile="daily")
            params.env = {**(params.env or {}), "SCIPLOT_ENGINE_SOCKET": str(socket)}

            async def via_mcp():
                destination = tmp_path / "mcp-delivered"
                async with Client(stdio_client(params, errlog=sys.__stderr__), read_timeout_seconds=60) as client:
                    result = await _call(client, "sciplot_plot_export", {"plot": str(archive), "handoff": {
                        "saved_revision": True, "expected_project_id": project_id, "expected_revision": receipt["revision_token"],
                        "plot_id": plot_id, "revision": 1, "formats": ["pdf"], "output_dir": str(destination)}})
                assert result["revision_token"] == receipt["revision_token"]
                check_pdf(result["exports"][0]["path"])

            try:
                anyio.run(via_mcp)
            finally:
                if socket.exists():
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    assert file_sha256(archive) == archive_hash and not source.exists()


@pytest.mark.comprehensive
def test_cold_historical_science_exports_exact_native_formats_without_writing_archive(tmp_path, capfd):
    import pymupdf
    from PIL import Image
    from sciplot_core.cli import main
    from sciplot_core.plot_engine import managed_state
    from test_project_file_add_series import _replacement_request, _two_curve_archive, invoke

    archive, initial, old_source, other_source, replacement = _two_curve_archive(tmp_path)
    plot_id = initial["plot_id"]
    with closing(PlotService()) as service:
        old = service.open(archive, plot_id)
        plan = invoke(service, "project.file-replace-series-source", {"target": str(archive), "request": {
            **_replacement_request(old, replacement), "sheet": "Measured", "y_column": 2,
        }})
        edited = invoke(service, "project.file-replace-series-source", {"target": str(archive), "request": plan["apply_request"]})
        assert edited["scientific_hash"] != old["scientific_hash"]
    old_sha, replacement_sha = file_sha256(old_source), file_sha256(replacement)
    for source in (old_source, other_source, replacement):
        source.unlink()

    # A disposable fixture copy models an archive that did not retain the
    # optional historical VSZ/exports, while the original IR remains sealed.
    cold, no_ir = tmp_path / "cold.sciplot", tmp_path / "no-historical-ir.sciplot"
    tampered = tmp_path / "wrong-present-ir.sciplot"
    no_authority = tmp_path / "no-historical-envelope.sciplot"
    with project_file_figure(archive, plot_id) as (session, owner, _):
        with owner.query_scope(owner.attachment.root):
            binding = owner.load_revision(owner.attachment.root, old["revision"])["binding"]
            current = owner.load_head(owner.attachment.root)["binding"]
        native, ir = Path(binding["document"]), Path(binding["ir_path"])
        assert ir.is_file() and native != Path(current["document"])
        if native.parent.is_dir():
            shutil.rmtree(native.parent)
        assert not native.exists()
        create_project_file(cold, session.store, expected_generation=session.opened_generation)
        # Preserve the valid archive container and give the old cache slot the
        # actual current IR. Its bytes cannot authorize a historical release.
        ir.write_bytes(Path(current["ir_path"]).read_bytes())
        create_project_file(tampered, session.store, expected_generation=session.opened_generation)
        ir.unlink()
        create_project_file(no_ir, session.store, expected_generation=session.opened_generation)

        member = owner.attachment.logical(owner.attachment.root / "revisions" / f"{old['revision']:08d}.json")
        observed = session.store.observe_members((member,), generation=session.opened_generation, projection=False)
        scope = {member: observed.selected["files"][member]["sha256"]}
        session.store.reserve("remove-selected-envelope", "fixture", expected_generation=session.opened_generation,
                              read_set=scope, write_set=[member])
        session.store.publish("remove-selected-envelope", "fixture", writes={member: None}, result={})
        create_project_file(no_authority, session.store, expected_generation=session.store.snapshot()["generation"])

    baseline = {path: (file_sha256(path), path.stat().st_ino) for path in (cold, no_ir, tampered, no_authority)}

    def export(path, target, token, *, exact=True, success=True):
        token_path = tmp_path / "exact-token.json"
        token_path.write_text(json.dumps(token))
        command = ["plot", "export", str(path), "--plot-id", plot_id, "--revision", str(token["revision"]),
                   "--project-id", old["project_id"], "--revision-token", str(token_path), "--output-dir", str(target),
                   "--tiff", "--source-data", "--direct", "--json"]
        code = main(command + (["--saved-revision"] if exact else []))
        result = json.loads(capfd.readouterr().out)
        assert code == (0 if success else 1), result
        return result

    def native_output(result):
        outputs = {record["format"]: Path(record["path"]) for record in result["exports"]}
        assert outputs.keys() == {"pdf", "tiff_300", "source_data"}
        assert set(outputs.values()) == set(Path(result["output_dir"]).iterdir())
        assert all(file_sha256(Path(record["path"])) == record["sha256"] for record in result["exports"])
        with pymupdf.open(outputs["pdf"]) as pdf:
            page = pdf[0]
            assert page.get_drawings() and not page.get_images()
            picture = page.get_pixmap().samples
        with Image.open(outputs["tiff_300"]) as image:
            assert image.format == "TIFF" and image.info["dpi"] == pytest.approx((300, 300), abs=.1)
            raster = (image.size, image.mode, image.tobytes())
        with outputs["source_data"].open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert rows and {row["pdf_sha256"] for row in rows} == {file_sha256(outputs["pdf"])}
        assert all(row["plot_id"] == plot_id and row["plot_revision"] == str(result["revision"]) for row in rows)
        return picture, raster, [{k: v for k, v in row.items() if k != "pdf_sha256"} for row in rows]

    destination = tmp_path / "historical native"
    saved = export(cold, destination, old["revision_token"])
    head = export(cold, tmp_path / "current native", edited["revision_token"], exact=False)
    assert saved["revision_token"] == old["revision_token"] and saved["current_revision"] == edited["revision"]
    assert saved["ir_sha256"] and saved["scientific_hash"] == old["scientific_hash"]
    rebuilt = export(no_ir, tmp_path / "reconstructed native", old["revision_token"])
    assert rebuilt["revision_token"] == saved["revision_token"]
    old_pixels, old_raster, old_rows = native_output(saved)
    assert native_output(rebuilt) == (old_pixels, old_raster, old_rows)
    current_pixels, current_raster, current_rows = native_output(head)
    assert old_pixels != current_pixels and old_raster != current_raster
    for rows, digest, first_y, last_y in ((old_rows, old_sha, .1, .3),
                                          (current_rows, replacement_sha, 5.1, 5.3)):
        selected = [row for row in rows if row["source_sha256"] == digest and row["quantity"] == "y"]
        assert [row["sheet"] for row in selected] == ["Measured"] * 3
        assert [row["row_0"] for row in selected] == ["3", "4", "5"]
        assert {row["column_0"] for row in selected} == {"2"}
        assert selected[1]["raw_value"] == ""
        assert [float(selected[i]["raw_value"]) for i in (0, 2)] == [first_y, last_y]
    assert export(cold, destination, old["revision_token"], success=False)["reason_code"] == "figure_handoff_destination_exists"
    rejected = tmp_path / "refused delivery"
    wrong = {**old["revision_token"], "scientific_hash": "e" * 64}
    assert export(cold, rejected, wrong, success=False)["reason_code"] == "figure_handoff_revision_conflict"
    assert not rejected.exists() and not list(tmp_path.glob(".sciplot-figure-*"))
    assert export(no_ir, rejected, wrong, success=False)["reason_code"] == "figure_handoff_revision_conflict"
    assert not rejected.exists() and not list(tmp_path.glob(".sciplot-figure-*"))
    # The request and historical envelope still agree. Refuse an inconsistent
    # scientific result from the reconstruction provider before publication.
    resolve_ir = managed_state.resolved_ir
    checked = []

    def mismatched_science(root, document):
        ir = resolve_ir(root, document)
        checked.append(ir["scientific_hash"])
        return {**ir, "scientific_hash": edited["scientific_hash"]}

    with pytest.MonkeyPatch.context() as provider:
        provider.setattr(managed_state, "resolved_ir", mismatched_science)
        failure = export(no_ir, rejected, old["revision_token"], success=False)
    assert checked == [old["scientific_hash"]]
    assert failure["reason_code"] == "figure_handoff_historical_ir_unavailable"
    assert not rejected.exists() and not list(tmp_path.glob(".sciplot-figure-*"))
    assert export(tampered, rejected, old["revision_token"], success=False)["reason_code"] == "figure_handoff_historical_ir_unavailable"
    assert not rejected.exists() and not list(tmp_path.glob(".sciplot-figure-*"))
    assert export(no_authority, rejected, old["revision_token"], success=False)["reason_code"] == "figure_handoff_revision_conflict"
    assert not rejected.exists() and not list(tmp_path.glob(".sciplot-figure-*"))
    assert {path: (file_sha256(path), path.stat().st_ino) for path in baseline} == baseline


@pytest.mark.comprehensive
def test_current_archive_handoff_refuses_new_revision_after_native_staging(tmp_path, capfd, monkeypatch):
    import pymupdf
    from PIL import Image
    from sciplot_core.cli import main
    from sciplot_core.delivery import native_snapshot

    source, archive = tmp_path / "cooling.csv", tmp_path / "Project.sciplot"
    source.write_text("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n20,-.02\n30,-.01\n40,-.002\n50,.001\n")

    def cli(*args):
        status = main([*map(str, args), "--json"])
        result = capfd.readouterr()
        assert status == 0, result.out + result.err
        return json.loads(result.out)

    made = cli("task", "create", source, "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
               "--project-file", archive, "--task-dir", tmp_path / "task", "--full")["result"]
    plot = made["plot_id"]
    project_id = made["project_id"]
    stable_marker = "Later saved descriptor"
    real_copy = native_snapshot.copy_sealed_file
    real_snapshot = native_snapshot.stage_standalone_native
    with closing(PlotService()) as service:
        initial = service.open(archive, plot)
        old_bytes = archive.read_bytes()
        revised = service.intent(archive, {"mode": "apply", "plot_id": plot, "base_revision": 0,
            "property": "axis.label", "target_id": "axis:y", "value": stable_marker,
            "idempotency_key": "late archive replacement control"})
        assert revised["saved"] and revised["revision"] == 1
        assert revised["scientific_hash"] == initial["scientific_hash"]
        assert revised["presentation_hash"] != initial["presentation_hash"]
        new_bytes = archive.read_bytes()
        source.unlink()

        for label, formats in (("pdf", ["pdf"]), ("tiff", ["tiff_300"]), ("editable", ["editable_vsz"]),
                               ("unchanged-source-data-guard", ["pdf", "source_data"])):
            archive.write_bytes(old_bytes)
            proposed = tmp_path / "competitor.sciplot"
            proposed.write_bytes(new_bytes)
            output = tmp_path / ("failed-" + label)
            copied = []

            def replace_after(original, copied, proposed):
                def schedule(input, artifact, *args, **kwargs):
                    result = original(input, artifact, *args, **kwargs)
                    if not copied:
                        assert artifact.is_file() and artifact.stat().st_size > 0
                        copied.append(file_sha256(artifact))
                        os.replace(proposed, archive)
                    return result
                return schedule

            with monkeypatch.context() as change:
                if formats == ["editable_vsz"]:
                    change.setattr(native_snapshot, "stage_standalone_native", replace_after(real_snapshot, copied, proposed))
                else:
                    change.setattr(native_snapshot, "copy_sealed_file", replace_after(real_copy, copied, proposed))
                with pytest.raises(EngineError) as stale:
                    service.export(archive, handoff={"output_dir": str(output), "plot_id": plot, "revision": 0,
                        "expected_project_id": project_id, "expected_revision": initial["revision_token"], "formats": formats})
                assert stale.value.reason_code == "figure_handoff_archive_changed"
            assert len(copied) == 1 and not proposed.exists()
            assert not output.exists() and archive.read_bytes() == new_bytes
            assert service.open(archive, plot)["revision"] == 1
            assert not list(tmp_path.glob(".sciplot-figure-*"))

    def delivery(label, revision, flags):
        token = tmp_path / "exact-revision.json"
        token.write_text(json.dumps(revision["revision_token"]))
        result = cli("plot", "export", archive, "--plot-id", plot, "--project-id", project_id,
                     "--revision", revision["revision"], "--revision-token", token, "--output-dir", tmp_path / label,
                     "--direct", *flags)
        assert result["ready_to_use"] and result["revision"] == revision["revision"] and result["plot_id"] == plot
        assert result["presentation_hash"] == revision["presentation_hash"]
        files = {row["format"]: Path(row["path"]) for row in result["exports"]}
        assert all(file_sha256(Path(row["path"])) == row["sha256"] for row in result["exports"])
        assert archive.read_bytes() == new_bytes
        return result, files

    latest, current = delivery("stable-current", revised, ("--tiff",))
    prior, historical = delivery("exact-history", initial, ("--saved-revision", "--tiff"))
    assert not latest.get("saved_revision") and prior["saved_revision"] and prior["current_revision"] == 1
    for files, current_title in ((current, True), (historical, False)):
        assert set(files) == {"pdf", "tiff_300"}
        with pymupdf.open(files["pdf"]) as pdf:
            assert pdf[0].get_drawings() and not pdf[0].get_images()
            assert (stable_marker in pdf[0].get_text()) is current_title
        with Image.open(files["tiff_300"]) as image:
            assert image.format == "TIFF" and image.info["dpi"] == pytest.approx((300, 300), abs=.1)
    _, editable = delivery("stable-editable", revised, ("--editable-vsz",))
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    with loaded_native_document(editable["editable_vsz"]) as native:
        assert any(values.data.tolist() == [20., 30., 40., 50.] for values in native.data.values())
