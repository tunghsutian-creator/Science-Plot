"""One actual native inspection may serve this exact approved edit and its output only."""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process.session import PersistentWorker
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.head_observation import observe_plot_head
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store.runtime import project_runtime


def _physical(result):
    from PIL import Image
    import pymupdf

    files = {item["format"]: Path(item["path"]) for item in result["exports"]}
    assert set(files) == {"pdf", "tiff_300"} and result["ready_to_use"]
    with pymupdf.open(files["pdf"]) as pdf:
        page = pdf[0]
        assert "Verified pulling force" in page.get_text()
        assert len(page.get_drawings()) > 60 and not page.get_images()
        dimensions = tuple(page.rect)
        pixels = [page.get_pixmap(dpi=dpi).samples for dpi in (120, 300)]
    with Image.open(files["tiff_300"]) as raster:
        assert raster.info["dpi"] == (300, 300)
        return dimensions, pixels, raster.size, raster.tobytes()


@pytest.mark.comprehensive
def test_final_edit_inspection_is_consumed_only_by_exact_same_owned_native_output(tmp_path, capsys, monkeypatch):
    source = tmp_path / "generated 60 measurements.csv"
    source.write_text("Time,Force\ns,N\nSelected run,Selected run\n" + "".join(
        f"{index if index != 8 else 7},{(index % 14) + 1 if index != 23 else ''}\n" for index in range(60)))
    target = tmp_path / "Selected figure.sciplot"
    assert main(["task", "create", str(source), "--x", "time", "--y", "force",
                 "--project-file", str(target), "--json"]) == 0
    created = json.loads(capsys.readouterr().out)["result"]
    source.unlink()
    archive_sha, inode = file_sha256(target), target.stat().st_ino

    observed = Counter()
    run = PersistentWorker.run

    def worker(self, command, **kwargs):
        observed[command[3]] += 1
        return run(self, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", worker)
    with closing(PlotService()) as app, project_file_figure(target, created["plot_id"]) as (session, selected, original):
        root = selected.attachment.root
        with project_runtime(session.store), repository_scope(app.repository, capabilities=app.capabilities):
            owner = app.repository.select(selected.attachment)

            def revise(base, value):
                with owner.storage_batch(root):
                    reply = app._apply_intent(root, {"mode": "apply", "plot_id": created["plot_id"],
                        "base_revision": base, "idempotency_key": "new-label-" + str(base),
                        "property": "axis.label", "target_id": "axis:y", "value": value}, defer_export=True)
                assert reply["status"] == "complete" and reply["revision"] == base + 1
                assert reply["scientific_hash"] == original["scientific_hash"]
                return observe_plot_head(root, owner=owner)["binding"]

            def deliver(binding, name):
                with owner.lease(root):
                    return app.backend.export_selected(binding, tmp_path / name, ("pdf", "tiff_300"))

            with app.backend.edit_inspection_scope():
                binding = revise(0, "Verified pulling force")
                assert observed == {"compile-plot-ir": 1, "inspect-plot-ir": 1}
                approved = deliver(binding, "same-owned-invocation")
                assert observed == {"compile-plot-ir": 1, "inspect-plot-ir": 1, "export-document": 1}
            outside = deliver(binding, "later-independent")
            assert observed["inspect-plot-ir"] == 2 and observed["export-document"] == 2
            assert _physical(approved) == _physical(outside)
            for item in ("scientific_audit", "publication_qa"):
                assert approved[item] == outside[item]
            assert approved["native_export_audit"] == outside["native_export_audit"]

            with app.backend.edit_inspection_scope():
                other = revise(1, "Genuine second force legend")
                checkpoint = observed.copy()
                altered = Path(other["document"])
                observed_text = altered.read_text()
                tampered = observed_text.replace("Genuine second force legend", "Altered second force legend")
                assert tampered != observed_text
                altered.write_text(tampered)
                with pytest.raises(DocumentError) as refused:
                    deliver(other, "must-not-publish")
                assert refused.value.reason_code == "external_mutation"
                assert observed - checkpoint == {"inspect-plot-ir": 1}
                assert not (tmp_path / "must-not-publish").exists()
    assert file_sha256(target) == archive_sha and target.stat().st_ino == inode


@pytest.mark.focused
def test_transient_inspection_requires_same_proof_owner_identity_bytes_and_lifetime(tmp_path):
    from sciplot_core.plot_backends.approved_native_audit import (
        edit_inspection_scope, final_edit_inspection, has_edit_inspection, retain_edit_inspection, take_edit_inspection,
    )

    ir, compiler = {"schema_version": 2, "ir_hash": "1" * 64, "scientific_hash": "2" * 64}, object()
    native, ir_path = tmp_path / "document.vsz", tmp_path / "plot-ir.json"
    native.write_text("selected exact bytes")
    raw_ir = json.dumps(ir, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    ir_path.write_text(raw_ir)
    canonical = "3" * 64
    renderer = {"name": "owned-identity", "version": "2", "content_hash": "4" * 64}
    approved = {"kind": "sciplot_external_mutation", "status": "unchanged", "document": str(native),
                "document_sha256": file_sha256(native), "native_state_hash": "5" * 64, "ir_hash": ir["ir_hash"],
                "publication_qa": {"status": "passed"}, "scientific_audit": {"status": "passed",
                    "ir_hash": ir["ir_hash"], "scientific_hash": ir["scientific_hash"]}}
    binding = {"canonical_sha256": canonical, "ir_hash": ir["ir_hash"], "document": str(native)}
    call = {"canonical_sha256": canonical, "ir": ir, "document": native, "renderer": renderer}

    def retain(payload=approved):
        with final_edit_inspection(compiler, binding):
            retain_edit_inspection(compiler, ir, ir_path, native, payload, renderer)

    retain()
    assert not has_edit_inspection(compiler)
    with edit_inspection_scope(compiler):
        retain({**approved, "publication_qa": {}})
        assert not has_edit_inspection(compiler)
        for wrong in ({"canonical_sha256": "6" * 64},
                      {"ir": {**ir, "ir_hash": "7" * 64}},
                      {"renderer": {**renderer, "content_hash": "8" * 64}}):
            retain()
            assert has_edit_inspection(compiler)
            assert take_edit_inspection(compiler, **{**call, **wrong}) is None
            assert not has_edit_inspection(compiler)
        retain()
        ir_path.write_text(raw_ir + " ")
        assert take_edit_inspection(compiler, **call) is None
        ir_path.write_text(raw_ir)
        retain()
        assert take_edit_inspection(object(), **call) is None
        assert take_edit_inspection(compiler, **call) is not None
        assert take_edit_inspection(compiler, **call) is None
        retain()
    assert take_edit_inspection(compiler, **call) is None
