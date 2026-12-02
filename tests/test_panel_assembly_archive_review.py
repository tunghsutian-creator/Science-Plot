"""The page approved in one process is the page saved and delivered by the others."""

import csv
import json
from pathlib import Path

import anyio
from mcp import Client
from PIL import Image
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.service import compose
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from test_mcp_stdio import _call, _parameters


@pytest.fixture
def manuscript(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "fake home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "fake cache"))
    measured = tmp_path / "Synthetic FTIR.csv"
    measured.write_text("Wavenumber,Absorbance\ncm^-1,a.u.\nSynthetic,Synthetic\n1500,0.2\n400,0.3\n1000,0.4\n")
    paper = tmp_path / "Manuscript.sciplot"
    status = main(["task", "create", str(measured), "--rule", "ftir_spectrum", "--x", "wavenumber",
                   "--x-direction", "descending", "--y", "absorbance", "--curve-display", "raw_overlay",
                   "--project-file", str(paper), "--task-dir", str(tmp_path / "Seed scientific task"), "--full", "--json"])
    assert status == 0
    result = json.loads(capsys.readouterr().out)["result"]
    assert result["status"] == "saved"
    measured_sha = file_sha256(measured)
    measured.unlink()
    photo = tmp_path / "Synthetic micrograph.png"
    Image.new("RGB", (80, 55), "#4e9a84").save(photo)
    return paper, result, photo, measured_sha


def _review(paper, result, photo, *, width=180, height=90, page="paper-page"):
    return {"action": "archive-review", "project_file": str(paper), "expected_project_id": result["project_id"],
            "expected_generation": result["generation"], "formats": ["pdf", "tiff_300", "source_data"],
            "edit": {"action": "archive-apply", "page_id": page, "expected_revision": None, "operations": [
                {"op": "create_page", "name": "Measured and image controls", "rows": 1, "columns": 2,
                 "width_mm": width, "height_mm": height},
                {"op": "add_figure", "id": "measured-ftir", "row": 0, "column": 0, "plot_id": result["plot_id"]},
                {"op": "add_asset", "id": "photo", "row": 0, "column": 1,
                 "source": {"kind": "archive_asset_import", "binding":
                            {"path": str(photo), "expected_sha256": file_sha256(photo)}}}]}}


def _confirm(paper, result, proof, mode, **options):
    return {"action": "archive-confirm", "project_file": str(paper), "expected_project_id": result["project_id"],
            "review_id": proof["review_id"], "mode": mode, **options}


@pytest.mark.comprehensive
def test_native_review_cross_process_exact_publish_after_lost_archive_response(manuscript, tmp_path, monkeypatch, capsys):
    import pymupdf

    from sciplot_core.delivery import native_snapshot
    from sciplot_core.panel_assembly import archive
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler

    paper, result, photo, measured_sha = manuscript
    before = paper.read_bytes()
    original_photo = photo.read_bytes()
    request = _review(paper, result, photo)
    draft = tmp_path / "draft.json"
    draft.write_text(json.dumps({key: val for key, val in request.items() if key not in {"action", "project_file"}}))
    calls = []
    native = ManagedVeuszCompiler._run

    def observe_native(self, args):
        calls.append(args[0])
        return native(self, args)

    monkeypatch.setattr(ManagedVeuszCompiler, "_run", observe_native)
    assert main(["compose", "archive-review", str(paper), "--request", "@" + str(draft), "--json"]) == 0
    proof = json.loads(capsys.readouterr().out)
    assert calls == ["render-panel-pdf"] and proof["status"] == "reviewed" and paper.read_bytes() == before
    pdf = Path(proof["preview_pdf"])
    pdf_bytes = pdf.read_bytes()
    assert pdf.is_absolute() and proof["pdf_sha256"] == file_sha256(pdf)
    assert not compose({"action": "archive-list", "project_file": str(paper)})["pages"]
    photo.unlink()  # The exact confirmed original bytes, not a rediscovered filename, are authoritative.
    original_save = ProjectFileSession.save

    def lose_response(self, *args, **kwargs):
        confirmation = original_save(self, *args, **kwargs)
        raise ProjectFileSaveUnconfirmed(confirmation)

    def cannot_render(*_args, **_options):
        pytest.fail("Approving or delivering an audited candidate attempted a second native render.")

    output = tmp_path / "Published paper"
    with monkeypatch.context() as check:
        check.setattr(archive, "_export", cannot_render)
        check.setattr(ProjectFileSession, "save", lose_response)
        with pytest.raises(AssemblyError, match="could not be confirmed") as unconfirmed:
            compose(_confirm(paper, result, proof, "apply", out=str(output)))
        assert unconfirmed.value.code == "assembly_archive_save_unconfirmed"
    assert not output.exists() and paper.read_bytes() != before
    committed = paper.read_bytes()
    assert not photo.exists()
    with project_file_read_session(paper) as session:
        _, = [item for name, item in session.store.observe_members(generation=session.opened_generation,
                projection=False).selected["files"].items() if name.endswith(file_sha256_from_bytes(original_photo))]
        assert _["size"] == len(original_photo)

    async def recover():
        # The in-process CLI here uses the test bundle's direct Python runtime.
        # Start the real MCP stdio peer with the identical runtime environment;
        # the macOS checkout shell would clear this fixture's injected DYLD env.
        parameters = _parameters()
        parameters.args[:] = ["-m", "sciplot_core.cli", "mcp", "--profile", "daily"]
        async with Client(parameters, read_timeout_seconds=90) as client:
            assert "sciplot_plot_create" not in {tool.name for tool in (await client.list_tools()).tools}
            changed = await client.call_tool("sciplot_compose", {"request":
                _confirm(paper, result, proof, "apply", preview_pdf=str(pdf))})
            assert changed.is_error and changed.structured_content["error"]["code"] == "invalid_arguments"
            status = await _call(client, "sciplot_compose", {"request": _confirm(paper, result, proof, "lookup")})
            assert status["saved"] and status["status"] == "already_saved" and status["revision"] == 0
            assert status["page_id"] == "paper-page" and "delivery" not in status
            return await _call(client, "sciplot_compose", {"request": _confirm(paper, result, proof, "publish", out=str(output))})

    with capsys.disabled():
        published = anyio.run(recover)
    assert "delivery_error" not in published, published.get("delivery_error")
    assert published["status"] == "published" and published["saved"], published
    delivery = published["delivery"]
    assert sorted(file.name for file in output.iterdir()) == ["Figure.pdf", "Figure_300dpi.tiff", "Source Data.csv"]
    assert (output / "Figure.pdf").read_bytes() == pdf_bytes
    assert delivery["pdf_sha256"] == delivery["tiff_source_pdf_sha256"] == proof["pdf_sha256"]
    with pymupdf.open(delivery["pdf"]) as vector:
        assert vector[0].get_drawings() and len(vector[0].get_images()) == 1
        assert "Wavenumber" in vector[0].get_text()
    with Image.open(delivery["tiff"]) as tiff:
        assert tiff.info["dpi"] == (300.0, 300.0)
    with Path(delivery["source_data"]).open(newline="") as handle:
        all_rows = list(csv.DictReader(handle))
        measure = [row for row in all_rows if row["record"] == "coordinate"]
    assert {row["pdf_sha256"] for row in all_rows} == {proof["pdf_sha256"]}
    assert {row["source_sha256"] for row in measure} == {measured_sha}
    assert [float(row["raw_value"]) for row in measure if row["quantity"] == "x"] == [1500, 400, 1000]
    with monkeypatch.context() as check:
        check.setattr(archive, "_export", cannot_render)
        check.setattr(native_snapshot.install, "install_new_delivery", cannot_render)
        retry = compose(_confirm(paper, result, proof, "apply", out=str(tmp_path / "Never overwritten")))
        assert retry["status"] == "already_saved"
        assert compose(_confirm(paper, result, proof, "publish", out=str(output)))["delivery"] == delivery
    assert not (tmp_path / "Never overwritten").exists() and paper.read_bytes() == committed


def file_sha256_from_bytes(data):
    import hashlib

    return hashlib.sha256(data).hexdigest()


@pytest.mark.comprehensive
def test_review_refuses_native_unfit_and_tampering_and_concurrent_edit_without_save(manuscript, tmp_path, monkeypatch):
    from sciplot_core.panel_assembly.archive_review_storage import review_root

    paper, result, photo, _ = manuscript
    before = paper.read_bytes()
    thin = _review(paper, result, photo, width=48, height=28)
    with pytest.raises(AssemblyError) as unfit:
        compose(thin)
    assert unfit.value.code == "assembly_native_export_failed"
    assert unfit.value.issues[0]["panel_id"] == "measured-ftir"
    assert paper.read_bytes() == before and not list(review_root().iterdir())

    proof = compose(_review(paper, result, photo))
    pdf = Path(proof["preview_pdf"])
    result_wrong = {**result, "project_id": "different"}
    with pytest.raises(AssemblyError) as mismatch:
        compose(_confirm(paper, result_wrong, proof, "apply"))
    assert mismatch.value.code == "project_file_identity_conflict" and paper.read_bytes() == before
    with pytest.raises(AssemblyError) as unapproved:
        compose(_confirm(paper, result, proof, "publish", out=str(tmp_path / "Not approved")))
    assert unapproved.value.code == "assembly_review_unapproved" and not (tmp_path / "Not approved").exists()
    pdf.write_bytes(pdf.read_bytes() + b"\nChanged")
    with pytest.raises(AssemblyError) as tamper:
        compose(_confirm(paper, result, proof, "apply", out=str(tmp_path / "Must not publish")))
    assert tamper.value.code == "assembly_review_changed"
    assert paper.read_bytes() == before and not (tmp_path / "Must not publish").exists()
    cancelled = compose(_confirm(paper, result, proof, "cancel"))
    assert cancelled["status"] == "cancelled" and not pdf.parent.exists()
    assert compose(_confirm(paper, result, proof, "lookup"))["status"] == "missing"

    proof = compose(_review(paper, result, photo))
    competitor = _review(paper, result, photo, page="Independent".lower())["edit"]
    saved = compose({**competitor, "project_file": str(paper), "expected_project_id": result["project_id"]})
    assert saved["status"] == "saved"
    foreign = paper.read_bytes()
    with pytest.raises(AssemblyError) as changed:
        compose(_confirm(paper, result, proof, "apply"))
    assert changed.value.code == "assembly_revision_conflict" and paper.read_bytes() == foreign
    assert compose(_confirm(paper, result, proof, "cancel"))["status"] == "cancelled"


@pytest.mark.comprehensive
def test_reviewed_full_default_save_and_delivery_failure_remain_distinct(manuscript, tmp_path):
    paper, result, photo, _ = manuscript
    request = _review(paper, result, photo)
    operations = request["edit"]["operations"]
    selected = [{"id": "photo", "row": 0, "column": 0, "source": operations[2]["source"]}]
    summary = compose({"action": "archive-save", "project_file": str(paper), "expected_revision": None, "plan_only": True,
                       "grid": {key: operations[0][key] for key in ("rows", "columns", "width_mm", "height_mm")},
                       "panels": selected})
    assert summary["status"] == "planned"
    request["edit"] = {"action": "archive-save", "expected_revision": None, "grid": summary["layout"],
                       "panels": selected}
    request["formats"] = ["pdf"]
    proof = compose(request)
    before = paper.read_bytes()
    occupied = tmp_path / "Existing folder"
    occupied.mkdir()
    original = occupied / "unrelated"
    original.write_bytes(b"Preserve me")
    receipt = compose(_confirm(paper, result, proof, "apply", out=str(occupied)))
    assert receipt["saved"] and receipt["status"] == "saved" and receipt["page_id"] == "default"
    assert receipt["delivery_error"]["code"] == "assembly_output_exists"
    assert original.read_bytes() == b"Preserve me" and paper.read_bytes() != before
    delivered = compose(_confirm(paper, result, proof, "publish", out=str(tmp_path / "New folder")))
    assert delivered["status"] == "published"
    assert file_sha256(Path(delivered["delivery"]["pdf"])) == proof["pdf_sha256"]
    assert compose(_confirm(paper, result, proof, "cancel"))["saved"]
    assert compose(_confirm(paper, result, proof, "lookup"))["saved"]
