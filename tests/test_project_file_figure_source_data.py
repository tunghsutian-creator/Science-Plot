"""An isolated archived figure can deliver exact native files and only its traced points."""

import csv
import json
import os
from pathlib import Path
import signal
from zipfile import ZipFile

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_document.schema import figure_handoff_schema


def test_source_data_is_one_closed_standalone_pdf_bundle():
    from jsonschema import Draft202012Validator

    archive = Draft202012Validator(figure_handoff_schema())
    folder = Draft202012Validator(figure_handoff_schema(standalone=False))
    selection = {"output_dir": "/unused/transient", "plot_id": "plot:1", "revision": 0}
    for formats in (["pdf", "source_data"], ["pdf", "tiff_300", "source_data"]):
        assert archive.is_valid({**selection, "formats": formats})
        assert not folder.is_valid({**selection, "formats": formats})
    for formats in (["source_data"], ["tiff_300", "source_data"], ["pdf", "source_data", "tiff_300"],
                    ["pdf", "tiff_300", "source_data", "plotted_csv"], ["pdf", "source_data", "source_data"]):
        assert not archive.is_valid({**selection, "formats": formats})
    assert all(archive.is_valid({**selection, "formats": [fmt]}) for fmt in ("pdf", "plotted_csv", "tiff_300"))


@pytest.mark.comprehensive
def test_exact_native_pdf_and_selected_hidden_workbook_rows_through_cli_and_mcp(tmp_path, capfd, monkeypatch):
    import anyio
    import pymupdf
    from mcp import Client
    from openpyxl import Workbook
    from PIL import Image
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _parameters

    from sciplot_core.cli import main
    from sciplot_core.panel_assembly.schema import ARCHIVE_FIGURE_FIELDS
    from sciplot_core.plot_protocol.paths import read_owner
    from sciplot_core.native_process import PersistentWorker

    def cli(*args, expected=0):
        status = main([*map(str, args), "--json"])
        captured = capfd.readouterr()
        assert status == expected, captured.out + captured.err
        return json.loads(captured.out)

    def store(name, value):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value))
        return path

    source_dir = tmp_path / "UNPUBLISHED-HOST-LOCATION"
    source_dir.mkdir()
    workbook = source_dir / "instrument-original.xlsx"
    dsc = source_dir / "other-figure.csv"
    book = Workbook()
    sheet = book.active
    sheet.title = "Observed spectra"
    for physical in [
        ("Wavenumber", "Absorbance", "Wavenumber", "Absorbance", "Wavenumber", "Absorbance"),
        ("cm^-1", "a.u.", "cm^-1", "a.u.", "cm^-1", "a.u."),
        ("E3", "E3", "E2", "E2", "UNRELEASED-BLOCK", "UNRELEASED-BLOCK"),
        (3800, 0.2, 3900, 0.1, 3600, 81539417),
        (2800, 0.85, 2900, 0.55, 2600, 81539418),
        (1500, 0.32, 1600, 0.30, 1600, 81539419),
    ]:
        sheet.append(physical)
    secret = book.create_sheet("UNRELEASED-HIDDEN-SHEET")
    secret.sheet_state = "hidden"
    secret.append(("UNRELEASED-HIDDEN-MEASUREMENT", 91873451))
    book.save(workbook)
    book.close()
    original_workbook = workbook.read_bytes()
    workbook_sha = file_sha256(workbook)
    dsc.write_text("Temperature,Heat Flow\nC,W/g\nUNRELEASED-OTHER-FIGURE,UNRELEASED-OTHER-FIGURE\n66,-.025\n61,.008\n61,\n53,-.016\n")

    archive = tmp_path / "Original figures.sciplot"
    ftir = cli("task", "create", workbook, "--rule", "ftir_spectrum", "--x", "wavenumber", "--x-direction", "descending",
               "--y", "absorbance", "--source-block", "source:0/table:0/block:0", "--source-block", "source:0/table:0/block:1",
               "--project-file", archive, "--task-dir", tmp_path / "ftir-task", "--full")["result"]
    cooling = cli("task", "create", dsc, "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
                  "--append-to", archive, "--expected-generation", ftir["generation"],
                  "--task-dir", tmp_path / "dsc-task", "--full")["result"]
    assert ftir["project_id"] == cooling["project_id"] and ftir["plot_id"] != cooling["plot_id"]

    moved = archive.rename(tmp_path / "Moved for paper.sciplot")
    workbook.unlink()
    dsc.unlink()
    source_dir.rmdir()
    frozen = moved.read_bytes()
    with ZipFile(moved) as complete:
        assert any(complete.read(entry) == original_workbook for entry in complete.infolist()
                   if entry.file_size == len(original_workbook))

    def head(record):
        return cli("plot", "open", moved, "--figure", record["plot_id"], "--direct")

    def args(record, output):
        return ["plot", "export", moved, "--plot-id", record["plot_id"], "--revision", record["revision"],
                "--project-id", record["project_id"], "--revision-token", store("selection-token", record["revision_token"]),
                "--output-dir", output, "--direct"]

    before_pages = cli("compose", "archive-list", moved)
    assert before_pages["pages"] == []
    selected = cli(*args(ftir, tmp_path / "FTIR evidence"), "--source-data")
    events = []

    real_run = PersistentWorker.run

    def observed(worker, command, **kwargs):
        events.append(command[3])
        return real_run(worker, command, **kwargs)

    with monkeypatch.context() as record:
        record.setattr(PersistentWorker, "run", observed)
        legacy = cli(*args(ftir, tmp_path / "native-only"), "--tiff")
        original_calls = tuple(events)
        events.clear()
        grouped = cli(*args(ftir, tmp_path / "three verified formats"), "--source-data", "--tiff")
        assert tuple(events) == original_calls == ("compile-plot-ir", "export-document")
        events.clear()
        plotted = cli(*args(ftir, tmp_path / "plotted columns"), "--plotted-csv")
        assert events == [] and plotted["data_authority"] == "sealed_plot_ir"
    assert len(plotted["exports"]) == 2
    for data in plotted["exports"]:
        with Path(data["path"]).open(newline="") as handle:
            reader = csv.DictReader(handle)
            assert reader.fieldnames == ["Wavenumber", "Absorbance"] and len(list(reader)) == 3

    refusal = tmp_path / "refused output"
    no_guard = cli("plot", "export", moved, "--plot-id", ftir["plot_id"], "--revision", 0,
                   "--output-dir", refusal, "--source-data", "--direct", expected=1)
    assert no_guard["reason_code"] == "figure_handoff_source_data_selection_required" and not refusal.exists()
    old_output = cli(*args(ftir, tmp_path / "FTIR evidence"), "--source-data", expected=1)
    assert old_output["reason_code"] == "figure_handoff_destination_exists"

    def delivered(receipt, *, tiff=False):
        by_format = {item["format"]: Path(item["path"]) for item in receipt["exports"]}
        assert set(by_format) == ({"pdf", "source_data", "tiff_300"} if tiff else {"pdf", "source_data"})
        assert set(Path(receipt["output_dir"]).iterdir()) == set(by_format.values())
        assert all(file_sha256(Path(row["path"])) == row["sha256"] for row in receipt["exports"])
        with by_format["source_data"].open(newline="") as handle:
            reader = csv.DictReader(handle)
            assert not {"page_id", "page_revision", "panel_id", "panel_label"} & set(reader.fieldnames)
            rows = list(reader)
        assert len(rows) == receipt["data_rows"]
        assert {row["pdf_sha256"] for row in rows} == {file_sha256(by_format["pdf"])} == {receipt["pdf_sha256"]}
        assert {row["plot_id"] for row in rows} == {receipt["plot_id"]}
        assert {row["scientific_hash"] for row in rows} == {receipt["scientific_hash"]}
        return by_format, rows

    files, rows = delivered(selected)
    grouped_files, grouped_rows = delivered(grouped, tiff=True)
    assert grouped_rows == [{**row, "pdf_sha256": grouped["pdf_sha256"]} for row in rows]
    assert len(rows) == 12 and {row["sample"] for row in rows} == {"E3", "E2"}
    assert {row["row_0"] for row in rows} == {"3", "4", "5"} and {row["column_0"] for row in rows} == {"0", "1", "2", "3"}
    assert {row["source_sha256"] for row in rows} == {workbook_sha}
    assert {row["sheet"] for row in rows} == {"Observed spectra"}
    assert [float(row["raw_value"]) for row in rows if row["quantity"] == "x"] == [3800, 2800, 1500, 3900, 2900, 1600]
    assert all(row["raw_value"] == row["mapped_value"] == row["plotted_value"] for row in rows)
    old = {item["format"]: item["path"] for item in legacy["exports"]}
    with pymupdf.open(files["pdf"]) as actual, pymupdf.open(old["pdf"]) as reference:
        ap, rp = actual[0], reference[0]
        assert ap.rect == rp.rect and ap.get_drawings() == rp.get_drawings() and not ap.get_images()
        assert ap.get_text() == rp.get_text() and ap.get_pixmap().samples == rp.get_pixmap().samples
        assert not actual.embfile_names()
        doc_text = ap.get_text()
        assert ap.get_drawings() and "Wavenumber" in doc_text
        pdf_objects = b" ".join((actual.xref_stream(xref) or b"") for xref in range(1, actual.xref_length()))
    with pymupdf.open(grouped_files["pdf"]) as actual, pymupdf.open(old["pdf"]) as reference:
        ap, rp = actual[0], reference[0]
        assert ap.rect == rp.rect and ap.get_drawings() == rp.get_drawings() and not ap.get_images()
        assert ap.get_text() == rp.get_text() and ap.get_pixmap().samples == rp.get_pixmap().samples
        assert not actual.embfile_names()
    with Image.open(old["tiff_300"]) as tiff, Image.open(grouped_files["tiff_300"]) as grouped_tiff:
        assert tiff.size == grouped_tiff.size == (708, 649)
        assert tiff.info["dpi"] == grouped_tiff.info["dpi"] == (300., 300.)
        assert tiff.tobytes() == grouped_tiff.tobytes()
    output = files["source_data"].read_text() + doc_text
    for marker in ("UNPUBLISHED-HOST-LOCATION", "instrument-original.xlsx", "UNRELEASED", "91873451", "81539417"):
        assert marker not in output and marker.encode() not in pdf_objects
    assert str(source_dir) not in json.dumps(selected)

    # The old page workflow remains available, but it gets a separate disposable copy.
    comparison = tmp_path / "Page baseline.sciplot"
    comparison.write_bytes(frozen)
    resolved = head(ftir)
    binding = {key: resolved[key] for key in ARCHIVE_FIGURE_FIELDS}
    page = {"grid": {"rows": 1, "columns": 1, "width_mm": 80, "height_mm": 70},
            "panels": [{"id": "panel:reference", "row": 0, "column": 0,
                        "source": {"kind": "archive_figure", "binding": binding}}]}
    saved = cli("compose", "archive-save", comparison, "--spec", json.dumps(page))
    assert saved["status"] == "saved"
    pair = cli("compose", "archive-export-source-data", comparison, "--expected-revision", 0,
               "--out", tmp_path / "Old page route")
    with Path(pair["source_data"]).open(newline="") as handle:
        baseline = [{key: value for key, value in row.items() if key not in
                    {"page_id", "page_revision", "panel_id", "panel_label", "pdf_sha256"}} for row in csv.DictReader(handle)]
    assert baseline == [{key: value for key, value in row.items() if key != "pdf_sha256"} for row in rows]
    assert cli("compose", "archive-list", moved) == before_pages and moved.read_bytes() == frozen

    async def actual_mcp(socket):
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), "SCIPLOT_ENGINE_SOCKET": str(socket)}
        destination = tmp_path / "DSC evidence"
        async with Client(parameters, read_timeout_seconds=90) as client:
            reply = await client.call_tool("sciplot_plot_export", {"plot": str(moved), "handoff": {
                "output_dir": str(destination), "plot_id": cooling["plot_id"], "revision": cooling["revision"],
                "expected_project_id": cooling["project_id"], "expected_revision": cooling["revision_token"],
                "formats": ["pdf", "tiff_300", "source_data"]}})
            assert not reply.is_error, reply.structured_content
            return reply.structured_content

    with socket_directory(prefix="sp-src-proof-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        try:
            result = anyio.run(actual_mcp, socket)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    cooling_files, cooling_rows = delivered(result, tiff=True)
    with Image.open(cooling_files["tiff_300"]) as tiff:
        assert tiff.size == (708, 649) and tiff.info["dpi"] == (300., 300.)
    assert [float(row["raw_value"]) for row in cooling_rows if row["quantity"] == "x"] == [66, 61, 61, 53]
    assert [row["raw_value"] for row in cooling_rows if row["quantity"] == "y"] == ["-0.025", "0.008", "", "-0.016"]
    assert moved.read_bytes() == frozen and not list(tmp_path.glob(".sciplot-figure-*"))


@pytest.mark.comprehensive
def test_historical_source_data_receipt_and_no_partial_publish_on_drift_or_output_race(tmp_path, capfd, monkeypatch):
    from contextlib import closing
    from shutil import copy2

    from sciplot_core.cli import main
    from sciplot_core.native_process import NativeRuntimeChanged
    from sciplot_core.panel_assembly import archive_source_data
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle import figure_handoff
    from sciplot_core.project_lifecycle.errors import EngineError

    def cli(*args, status=0):
        code = main([*map(str, args), "--json"])
        actual = capfd.readouterr()
        assert code == status, actual.out + actual.err
        return json.loads(actual.out)

    def store(filename, content):
        path = tmp_path / filename
        path.write_text(json.dumps(content))
        return path

    source, archive = tmp_path / "cycles.csv", tmp_path / "proof.sciplot"
    source.write_text("Temperature,Heat Flow\nC,W/g\nDSC,DSC\n20,-0.02\n30,-0.01\n40,-0.002\n")
    created = cli("task", "create", source, "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
                  "--project-file", archive, "--task-dir", tmp_path / "task", "--full")["result"]
    plot_id = created["plot_id"]
    summary = cli("plot", "open", archive, "--figure", plot_id, "--direct")
    layer, = (identifier for identifier, value in summary["edit_targets"].items() if value["kind"] == "layer")
    saved = []
    for rev, alias in enumerate(("First reviewed label", "Current different label")):
        plan = cli("plot", "intent", archive, "--request", store(f"plan-{rev}.json", {
            "mode": "plan", "plot_id": plot_id, "base_revision": rev, "idempotency_key": f"rename-{rev}",
            "property": "series.display_label", "target_id": layer, "value": alias}), "--direct")
        receipt = cli("plot", "intent", archive, "--request", store(f"apply-{rev}.json", plan["apply_request"]), "--direct")
        assert receipt["saved"] and receipt["revision"] == rev + 1
        saved.append(receipt)
    source.unlink()
    unchanged = archive.read_bytes()
    previous = cli("plot", "export", archive, "--saved-receipt", store("r1.json", saved[0]),
                   "--source-data", "--tiff", "--output-dir", tmp_path / "confirmed old figure", "--direct")
    assert previous["saved_revision"] and previous["revision"] == 1 and previous["current_revision"] == 2
    assert previous["revision_token"] == saved[0]["revision_token"]
    assert [record["format"] for record in previous["exports"]] == ["pdf", "tiff_300", "source_data"]
    with Path(previous["exports"][-1]["path"]).open(newline="") as handle:
        old_points = list(csv.DictReader(handle))
    assert {row["series_label"] for row in old_points} == {"First reviewed label"}
    assert {row["plot_revision"] for row in old_points} == {"1"} and len(old_points) == 6
    assert archive.read_bytes() == unchanged

    current = saved[1]
    handoff = {"plot_id": plot_id, "revision": 2, "expected_project_id": current["project_id"],
               "expected_revision": current["revision_token"], "formats": ["pdf", "tiff_300", "source_data"]}
    original_write = archive_source_data.write_figure_source_data
    real_install = figure_handoff.install_new_delivery

    def all_staged(path):
        items = {file.name for file in path.parent.iterdir()}
        assert items == {"document.pdf", "document_300dpi.tiff", "Source Data.csv"} and path.is_file()

    with closing(PlotService()) as service:
        def export(destination, changes=None):
            return service.export(archive, handoff={**handoff, **(changes or {}), "output_dir": str(destination)})

        stale = tmp_path / "stale current token"
        with pytest.raises(EngineError, match="exact current") as stale_error:
            export(stale, {"revision": 1, "expected_revision": saved[0]["revision_token"]})
        assert stale_error.value.reason_code == "figure_handoff_revision_conflict" and not stale.exists()
        partial = tmp_path / "no partial delivery"

        def csv_failure(path, digest, **kwargs):
            original_write(path, digest, **kwargs)
            all_staged(path)
            raise EngineError("figure_handoff_source_data_unready", "Synthetic late source evidence failure.")

        with monkeypatch.context() as inject:
            inject.setattr(archive_source_data, "write_figure_source_data", csv_failure)
            with pytest.raises(EngineError) as failed:
                export(partial)
        assert failed.value.reason_code == "figure_handoff_source_data_unready" and not partial.exists()

        changed_csv = tmp_path / "modified staged evidence"
        publication = figure_handoff._publication
        staged_csv = None

        def observe_csv(path, digest, **kwargs):
            nonlocal staged_csv
            count = original_write(path, digest, **kwargs)
            staged_csv = path
            return count

        def change_after_sealing(*args, **kwargs):
            value = publication(*args, **kwargs)
            if staged_csv is not None:
                staged_csv.write_text("not the sealed source evidence")
            return value

        with monkeypatch.context() as inject:
            inject.setattr(archive_source_data, "write_figure_source_data", observe_csv)
            inject.setattr(figure_handoff, "_publication", change_after_sealing)
            with pytest.raises(EngineError) as changed_evidence:
                export(changed_csv)
        assert changed_evidence.value.reason_code == "figure_handoff_publication_changed" and not changed_csv.exists()

        expired_native = tmp_path / "invalid runtime proof"
        original_export = ManagedVeuszCompiler.export_ir

        def expires_after_physical_render(compiler, *args, **kwargs):
            value = original_export(compiler, *args, **kwargs)
            assert {record["format"] for record in value["exports"]} == {"pdf", "tiff_300"}
            raise NativeRuntimeChanged("The native runtime changed before accepting its response.")

        with monkeypatch.context() as inject:
            inject.setattr(ManagedVeuszCompiler, "export_ir", expires_after_physical_render)
            with pytest.raises(NativeRuntimeChanged):
                export(expired_native)
        assert not expired_native.exists()

        occupied = tmp_path / "competitor"
        winner = occupied / "Other output.txt"

        def install_collision(staged, destination):
            assert destination == occupied
            all_staged(staged / "Source Data.csv")
            destination.mkdir()
            winner.write_bytes(b"owned by concurrent request")
            return real_install(staged, destination)

        with monkeypatch.context() as inject:
            inject.setattr(figure_handoff, "install_new_delivery", install_collision)
            with pytest.raises(EngineError) as exists:
                export(occupied)
        assert exists.value.reason_code == "figure_handoff_destination_exists"
        assert list(occupied.iterdir()) == [winner] and winner.read_bytes() == b"owned by concurrent request"
        assert archive.read_bytes() == unchanged

        clone = tmp_path / "different snapshot.sciplot"
        copy2(archive, clone)
        assert clone.read_bytes() == unchanged and archive.stat().st_ino != clone.stat().st_ino
        changed_delivery = tmp_path / "drift output"

        def project_drift(path, digest, **kwargs):
            count = original_write(path, digest, **kwargs)
            all_staged(path)
            clone.replace(archive)
            return count

        with monkeypatch.context() as inject:
            inject.setattr(archive_source_data, "write_figure_source_data", project_drift)
            with pytest.raises(EngineError) as drift:
                export(changed_delivery)
        assert drift.value.reason_code == "figure_handoff_archive_changed" and not changed_delivery.exists()
        assert archive.read_bytes() == unchanged and not clone.exists()

    assert not list(tmp_path.glob(".sciplot-figure-*")) and not list(tmp_path.glob(".sciplot-render-*"))


@pytest.mark.comprehensive
@pytest.mark.parametrize("x_unit", ["°C", "K"])
def test_semantic_ordinary_source_data_preserves_literal_units_after_archive_move(tmp_path, capfd, x_unit):
    from sciplot_core.cli import main

    def cli(*args, expected=0):
        code = main([*map(str, args), "--json"])
        output = capfd.readouterr()
        assert code == expected, output.out + output.err
        return json.loads(output.out)

    original = tmp_path / "instrument.csv"
    original.write_text("Temperature,Crystallinity,Temperature,Crystallinity\n"
                        "C,%,C,%\nE4,E4,Control,Control\n30,14,30.25,12\n40,19.41,40.25,16\n50,21,50.25,18\n")
    digest = file_sha256(original)
    file = tmp_path / "original.sciplot"
    created = cli("task", "create", original, "--rule", "ordinary_xy", "--x", "temperature", "--x-unit", x_unit,
                  "--y", "crystallinity", "--y-unit", "%", "--project-file", file,
                  "--task-dir", tmp_path / "create")["result"]
    moved = file.rename(tmp_path / "moved.sciplot")
    original.unlink()
    archive_digest = file_sha256(moved)
    token = tmp_path / "exact-revision.json"
    token.write_text(json.dumps(created["revision_token"]))
    out = tmp_path / "selected"
    delivery = cli("plot", "export", moved, "--direct", "--plot-id", created["plot_id"],
                   "--project-id", created["project_id"], "--revision", created["revision"],
                   "--revision-token", token, "--source-data", "--output-dir", out,
                   expected=int(x_unit == "K"))
    assert file_sha256(moved) == archive_digest
    if x_unit == "K":
        assert delivery["reason_code"] == "figure_handoff_source_data_unsupported" and not out.exists()
    else:
        files = {row["format"]: Path(row["path"]) for row in delivery["exports"]}
        assert set(files) == {"pdf", "source_data"}
        with files["source_data"].open(newline="") as csv_file:
            rows = list(csv.DictReader(csv_file))
        assert len(rows) == 12
        assert {row["source_sha256"] for row in rows} == {digest}
        assert {row["pdf_sha256"] for row in rows} == {file_sha256(files["pdf"])}
        assert {(r["raw_unit"], r["mapped_unit"]) for r in rows if r["quantity"] == "x"} == {("C", "°C")}
        assert {(r["row_0"], r["column_0"], r["raw_value"]) for r in rows if r["quantity"] == "y"} == {
            ("3", "1", "14.0"), ("4", "1", "19.41"), ("5", "1", "21.0"),
            ("3", "3", "12.0"), ("4", "3", "16.0"), ("5", "3", "18.0"),
        }
        assert all(r["raw_value"] == r["mapped_value"] for r in rows)
