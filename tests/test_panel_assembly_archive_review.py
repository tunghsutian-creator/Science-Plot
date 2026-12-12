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
    from sciplot_core.panel_assembly import archive_render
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
        check.setattr(archive_render, "render_archive_page", cannot_render)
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
        check.setattr(archive_render, "render_archive_page", cannot_render)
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


@pytest.mark.comprehensive
@pytest.mark.parametrize("page_count", (2, 12))
def test_named_fork_preserves_exact_native_pins_layout_crop_and_shared_assets(manuscript, tmp_path, monkeypatch, capsys, page_count):
    from contextlib import closing

    from sciplot_core.panel_assembly import archive, archive_render
    from sciplot_core.panel_assembly.archive_assets import stored_asset_names
    from sciplot_core.panel_assembly.archive_pages import page_member
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_commands import ProjectCommands

    paper, created, photo, _ = manuscript
    second = tmp_path / "Synthetic second diagram.png"
    Image.new("RGB", (60, 72), "#442f8c").save(second)
    project = created["project_id"]
    create = {"op": "create_page", "name": "Main weighted page", "rows": 2, "columns": 2,
              "row_weights": [1.2, .8], "column_weights": [1.3, .7], "gap_x_mm": 3., "gap_y_mm": 4.,
              "width_mm": 208., "height_mm": 158.}
    template = _review(paper, created, photo)["edit"]["operations"]
    asset = {"op": "add_asset", "id": "independent-photo", "row": 1, "column": 1, "label": "C",
             "source": {"kind": "archive_asset_import", "binding": {
                 "path": str(second), "expected_sha256": file_sha256(second), "citation_doi": "10.1039/mock-figure",
             }}}
    ops = [create, {**template[1], "column_span": 2, "label": "A"},
           {**template[2], "row": 1, "column": 0, "label": "B"}, asset]
    def archive_op(page, revision, operations):
        return {"action": "archive-apply", "project_file": str(paper), "expected_project_id": project,
                "page_id": page, "expected_revision": revision, "operations": operations}

    compose(archive_op("main", None, ops))
    compose(archive_op("support", None, [{**create, "name": "Independent SI"}]))
    origin = compose(archive_op("main", 0, [
        {"op": "set_crop", "id": "photo", "crop": [.12, .25, .88, .82]},
    ]))
    assert origin["revision"] == 1 and len(origin["panels"]) == 3
    for number in range(page_count - 2):
        compose(archive_op(f"support-{number}", None, [{**create, "name": f"Other SI {number}"},
            {**asset, "source": origin["panels"][-1]["source"]}]))
    photo.unlink()
    second.unlink()
    paper = paper.rename(tmp_path / "Offline manuscript.sciplot")

    def snapshot():
        with project_file_read_session(paper) as session:
            files = session.store.observe_members(generation=session.opened_generation, projection=False).selected["files"]
            return session.opened_generation, {key: value["sha256"] for key, value in files.items()}

    def inspect(page):
        return compose({"action": "archive-inspect", "project_file": str(paper), "page_id": page})

    generation, previous = snapshot()
    assert len(compose({"action": "archive-list", "project_file": str(paper)})["pages"]) == page_count
    originals = stored_asset_names(origin["panels"])
    assert len(originals) == 2 and originals <= previous.keys()
    main_member, alternate = page_member("main"), page_member("response")
    proof_origin = {"page_id": "main", "revision": 1, "page_sha256": previous[main_member]}

    def fence():
        return file_sha256(paper), paper.stat().st_ino

    def fork(page="response"):
        edit = archive_op(page, None, [{"op": "duplicate_page", "source_page_id": "main",
                                        "source_revision": origin["revision"], "name": "Response to reviewer"}])
        return {"action": "archive-review", "project_file": str(paper), "expected_project_id": project,
                "expected_generation": snapshot()[0], "formats": ["pdf"],
                "edit": {key: value for key, value in edit.items() if key not in {"project_file", "expected_project_id"}}}

    def review_cli(request):
        file = tmp_path / "exact-review.json"
        file.write_text(json.dumps({key: value for key, value in request.items()
                                    if key not in {"action", "project_file"}}))
        code = main(["compose", "archive-review", str(paper), "--request", "@" + str(file), "--json"])
        capture = capsys.readouterr()
        assert code == 0, capture.out + capture.err
        return json.loads(capture.out)

    unchanged = fence()
    command = fork()
    with pytest.raises(AssemblyError) as direct:
        compose({**command["edit"], "project_file": str(paper), "expected_project_id": project})
    assert direct.value.code == "assembly_fork_review_required"

    for patch, expected in (({"source_revision": 0}, "assembly_revision_conflict"),
                            ({"source_page_id": "unknown"}, "assembly_archive_layout_not_found"),
                            ({"name": "   "}, "assembly_request_invalid")):
        bad = fork()
        bad["edit"]["operations"][0].update(patch)
        with pytest.raises(AssemblyError) as rejected:
            compose(bad)
        assert rejected.value.code == expected
    first = review_cli(command)
    assert first["revision"] == 0 and first["forked_from"] == proof_origin
    assert first["panels"] == origin["panels"] and first["layout"] == origin["layout"]
    assert first["resolved_layout"] == origin["resolved_layout"]
    assert fence() == unchanged and snapshot() == (generation, previous)
    assert compose(_confirm(paper, created, first, "cancel"))["status"] == "cancelled"
    assert compose(_confirm(paper, created, first, "lookup"))["status"] == "missing"
    assert fence() == unchanged
    draft = review_cli(command)
    candidate_pdf = Path(draft["preview_pdf"])
    import pymupdf

    with pymupdf.open(candidate_pdf) as pdf:
        assert "Wavenumber" in pdf[0].get_text() and len(pdf[0].get_images()) == 2
        assert tuple(pdf[0].rect)[2:] == pytest.approx((208*72/25.4, 158*72/25.4), abs=.2)
    original_save = ProjectFileSession.save
    attempts = []

    def lose_reply(self, *args, **kwargs):
        saved = original_save(self, *args, **kwargs)
        attempts.append(saved)
        raise ProjectFileSaveUnconfirmed(saved)

    def cannot_render(*_args, **_kwargs):
        pytest.fail("Approving/replaying an exact fork tried to render again.")

    with monkeypatch.context() as fault:
        fault.setattr(archive_render, "render_archive_page", cannot_render)
        fault.setattr(ProjectFileSession, "save", lose_reply)
        with pytest.raises(AssemblyError) as unconfirmed:
            compose(_confirm(paper, created, draft, "apply"))
        assert unconfirmed.value.code == "assembly_archive_save_unconfirmed"
        replay = compose(_confirm(paper, created, draft, "apply"))
        found = compose(_confirm(paper, created, draft, "lookup"))
    assert len(attempts) == 1 and replay == found and replay["status"] == "already_saved"
    assert replay["generation"] == attempts[0].generation and replay["forked_from"] == proof_origin
    current_gen, current = snapshot()
    assert current_gen != generation and fence() != unchanged
    assert current.keys() - previous.keys() == {alternate}
    assert {key: current[key] for key in previous} == previous
    assert inspect("response")["panels"] == inspect("main")["panels"] == origin["panels"]
    with project_file_read_session(paper) as session:
        journal = ProjectCommands(session.store).query(archive.review_key(draft["review_id"]))
        assert journal["result"]["review"]["forked_from"] == proof_origin
        assert journal["metadata"]["write_set"] == [alternate]
        assert journal["metadata"]["read_set"] == {alternate: None, main_member: previous[main_member],
                                                     **{item: previous[item] for item in originals}}

    # A competing named page wins; the stale reviewed duplicate cannot silently
    # update it or reuse its current source under a new generation.
    candidate = review_cli(fork("conflict"))
    compose(archive_op("conflict", None, [{**create, "name": "Competing named variant"}]))
    concurrent = fence()
    with pytest.raises(AssemblyError) as conflict:
        compose(_confirm(paper, created, candidate, "apply"))
    assert conflict.value.code == "assembly_revision_conflict" and fence() == concurrent
    assert inspect("conflict")["name"] == "Competing named variant"

    compose(archive_op("response", 0, [{"op": "remove_panel", "id": "photo"}]))
    assert originals <= snapshot()[1].keys()
    assert inspect("main")["panels"] == origin["panels"]

    # A changed managed figure never silently supplies its new native binding
    # to a fork of the older page. The old page remains separately inspectable.
    with closing(PlotService()) as service:
        before = service.open(paper, created["plot_id"])
        changed = service.intent(paper, {"mode": "apply", "plot_id": created["plot_id"], "base_revision": 0,
            "property": "axis.label", "target_id": "axis:x", "value": "Current figure only",
            "expected_project_id": project, "expected_revision": before["revision_token"],
            "idempotency_key": "selectively-revised-measurement"})
        assert changed["revision"] == 1
    stale = fence()
    with monkeypatch.context() as fault:
        fault.setattr(archive_render, "render_archive_page", cannot_render)
        with pytest.raises(AssemblyError) as refused:
            compose(fork("late-fork"))
    assert refused.value.code == "assembly_archive_source_stale" and fence() == stale
    assert inspect("main")["panels"] == origin["panels"]


@pytest.mark.comprehensive
def test_saved_preview_is_current_native_pdf_and_immutable_daily_image(manuscript, tmp_path, monkeypatch, capsys):
    import base64
    from hashlib import sha256
    from io import BytesIO

    import pymupdf
    from PIL import ImageDraw

    from sciplot_core.panel_assembly import archive_preview
    from sciplot_core.panel_assembly.archive_review_storage import review_root
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler

    paper, result, photo, _ = manuscript
    original = Image.new("RGB", (100, 80), "#ff00ff")
    marks = ImageDraw.Draw(original)
    marks.rectangle((10, 20, 49, 63), fill="#f18629")
    marks.rectangle((50, 20, 89, 63), fill="#189ad6")
    original.save(photo)
    photo_sha = file_sha256(photo)
    crop = [.1, .25, .9, .8]
    project_id = result["project_id"]
    saved = compose({"action": "archive-apply", "project_file": str(paper), "expected_project_id": project_id,
        "page_id": "main", "expected_revision": None, "operations": [
            {"op": "create_page", "name": "Saved paper", "rows": 2, "columns": 2, "width_mm": 208, "height_mm": 158,
             "row_weights": [1.2, .8], "column_weights": [1.3, .7]},
            {"op": "add_figure", "id": "trace", "row": 0, "column": 0, "plot_id": result["plot_id"], "label": "A"},
            {"op": "add_asset", "id": "photo", "row": 0, "column": 1, "label": "B",
             "source": {"kind": "archive_asset_import", "binding": {"path": str(photo), "expected_sha256": photo_sha}}},
            {"op": "set_crop", "id": "photo", "crop": crop},
            {"op": "add_figure", "id": "wide", "row": 1, "column": 0, "column_span": 2,
             "plot_id": result["plot_id"], "label": "C"},
        ]})
    photo.unlink()
    paper = paper.rename(tmp_path / "Moved manuscript.sciplot")
    before = (file_sha256(paper), paper.stat().st_ino)
    common = {"project_file": str(paper), "expected_project_id": project_id,
              "page_id": "main", "expected_revision": saved["revision"]}
    with project_file_read_session(paper, logical=True) as session:
        generation = session.opened_generation
    args = {"action": "archive-preview", "expected_generation": generation, **common}
    renders = []
    native = ManagedVeuszCompiler.render_panel_pdf

    def record_native(self, ir, destination):
        renders.append(destination)
        return native(self, ir, destination)

    monkeypatch.setattr(ManagedVeuszCompiler, "render_panel_pdf", record_native)
    bad = [
        (args | {"out": str(tmp_path / "Never published")}, "assembly_request_invalid"),
        (args | {"review_id": "a" * 64}, "assembly_request_invalid"),
        (args | {"expected_project_id": "a" * 32}, "project_file_identity_conflict"),
        (args | {"expected_generation": "0" * 64}, "assembly_revision_conflict"),
        (args | {"expected_revision": saved["revision"] + 1}, "assembly_revision_conflict"),
    ]
    for request, expected in bad:
        with pytest.raises(AssemblyError) as exc:
            compose(request)
        assert exc.value.code == expected
    assert not renders
    details = compose({"action": "archive-inspect", "project_file": str(paper), "page_id": "main"})
    assert details["panels"] == saved["panels"] and not renders

    assert main(["compose", "archive-preview", str(paper), "--page", "main", "--project-id", project_id,
                 "--expected-generation", generation, "--expected-revision", str(saved["revision"]), "--json"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["source_policy"] == "current" and receipt["generation"] == generation
    assert receipt["status"] == "ready" and receipt["revision"] == saved["revision"]
    assert set(receipt).isdisjoint({"review_id", "apply", "saved", "out"})
    assert len(renders) == 2
    # Same authoritative current export, but no page regeneration or save.
    exported = compose({"action": "archive-export-pdf", **common, "out": str(tmp_path / "reference.pdf")})
    assert len(renders) == 4
    assert exported["panels"] == receipt["native"]["panels"]
    actual_pdf = Path(receipt["preview_pdf"])
    assert file_sha256(actual_pdf) == receipt["pdf_sha256"]

    def same_print(path):
        # Independent Qt processes may assign different font-subset prefixes.
        # Compare the vector page and visible output, not that incidental ID.
        with pymupdf.open(actual_pdf) as saved_pdf, pymupdf.open(path) as other:
            a, b = saved_pdf[0], other[0]
            assert a.rect == b.rect and a.read_contents() == b.read_contents()
            assert a.get_text() == b.get_text() and a.get_drawings() == b.get_drawings()
            assert a.get_pixmap(dpi=300, alpha=False).samples == b.get_pixmap(dpi=300, alpha=False).samples

    same_print(exported["pdf"])
    with pymupdf.open(actual_pdf) as vector:
        page = vector[0]
        assert tuple(round(mm * 25.4 / 72, 3) for mm in (page.rect.width, page.rect.height)) == (208., 158.)
        assert "Wavenumber" in page.get_text() and page.get_drawings()
        (embedded,) = page.get_images()
        with Image.open(BytesIO(vector.extract_image(embedded[0])["image"])) as pixels:
            assert pixels.tobytes() == original.crop((10, 20, 90, 64)).tobytes()
    panel = next(item for item in receipt["native"]["panels"] if item["id"] == "photo")
    assert panel["evidence"]["source"]["sha256"] == photo_sha
    assert panel["evidence"]["crop_box_pixels"] == [10, 20, 90, 64]
    assert max(receipt["preview"]["pixel_dimensions"]) <= 1440
    assert next(item for item in receipt["panels"] if item["id"] == "wide")["column_span"] == 2

    async def official_daily():
        params = _parameters()
        params.args[:] = ["-m", "sciplot_core.cli", "mcp", "--profile", "daily"]
        async with Client(params, read_timeout_seconds=90) as client:
            result = await _call(client, "sciplot_compose", {"request": args | {"source_policy": "exact_saved_bindings"}})
            resource = await client.read_resource(result["preview_resource"])
            assert result["native"]["source_currentness"] == "exact_saved_bindings"
            own_pdf = Path(result["preview_pdf"])
            assert result["pdf_sha256"] == file_sha256(own_pdf)
            same_print(own_pdf)
            blob = base64.b64decode(resource.contents[0].blob)
            assert blob.startswith(b"\x89PNG") and resource.contents[0].mime_type == "image/png"
            assert sha256(blob).hexdigest() == result["preview"]["sha256"] == receipt["preview"]["sha256"]

    with capsys.disabled():
        anyio.run(official_daily)
    assert (file_sha256(paper), paper.stat().st_ino) == before
    assert not (tmp_path / "Never published").exists()
    assert not review_root().exists()  # The read-only result never becomes a candidate for approval.
    preview_root = review_root(family="page-previews")
    staged = sorted(preview_root.iterdir())
    raster = archive_preview._preview_png

    def replaced_archive(raw, path):
        dims = raster(raw, path)
        paper.rename(tmp_path / "Gone.sciplot")
        return dims

    monkeypatch.setattr(archive_preview, "_preview_png", replaced_archive)
    with pytest.raises(AssemblyError) as changed:
        compose(args)
    assert changed.value.code == "assembly_archive_changed"
    assert sorted(preview_root.iterdir()) == staged
    assert len(renders) == 6
