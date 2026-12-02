"""Publish only a complete audited native Save, without replacing unknown bytes."""

from contextlib import nullcontext
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.veusz_worker import managed
from test_managed_backend import managed_ir


def test_compile_preview_cannot_alias_canonical_document(tmp_path, monkeypatch):
    monkeypatch.setattr(managed, "_read_ir", lambda _: pytest.fail("Must reject before reading IR"))
    native = tmp_path / "document.vsz"
    with pytest.raises(ValueError, match="cannot overwrite"):
        managed.compile_plot_ir(tmp_path / "ir.json", native, native)
    assert not native.exists()


@pytest.mark.parametrize("failure", [None, "save", "save_mutates_native", "audit", "preview", "concurrent_native"])
def test_managed_compile_stages_native_until_audited_and_rendered(tmp_path, monkeypatch, failure):
    native, preview = tmp_path / "document.vsz", tmp_path / "preview.png"
    source = tmp_path / "source.csv"
    source.write_bytes(b"original user bytes\n")
    ir = managed_ir()
    ir_path = tmp_path / "ir.json"
    ir_path.write_text(json.dumps(ir), encoding="utf-8")
    staged = []
    read = managed._read_ir
    snapshots = []
    expected, builds = {"value": 1}, []

    def read_once(path):
        assert path == ir_path and not snapshots
        result = read(path)
        snapshots.append(result[0])
        return result

    def save(path):
        path = Path(path)
        staged.append(path)
        assert path != native and path.parent.parent == tmp_path
        assert not native.exists()
        if failure == "save_mutates_native":
            expected["value"] = 2
        path.write_bytes(b"complete native Save")
        if failure == "save":
            raise RuntimeError("interrupted Save")

    def fresh(validated):
        assert validated is snapshots[0]
        builds.append(validated)
        return nullcontext(expected)

    reopened = object()
    loads = []

    def load(candidate, *, exact_scalar_grid):
        assert exact_scalar_grid is True
        loads.append(candidate)
        assert len(loads) == 1
        return nullcontext(reopened)

    def inspect(validated, candidate, reference, loaded, before):
        assert loaded is reopened and before == file_sha256(candidate)
        assert validated is snapshots[0]
        assert reference == {"value": 1}
        assert not native.exists()
        return {"status": "unchanged" if reference == expected else "external_mutation",
                "document_sha256": file_sha256(candidate), "expected_native_state_hash": "audited reference",
                "scientific_audit": {"status": "passed"},
                "publication_qa": {"status": "failed" if failure == "audit" else "passed"}}

    def render(_loaded, path):
        assert _loaded is reopened
        assert not native.exists()
        if failure == "preview":
            raise RuntimeError("interrupted painter")
        path.write_bytes(b"complete preview")
        if failure == "concurrent_native":
            native.write_bytes(b"unknown external native")
        return {"path": str(path), "sha256": file_sha256(path)}

    monkeypatch.setattr(managed, "_read_ir", read_once)
    monkeypatch.setattr(managed, "fresh_document", fresh)
    monkeypatch.setattr(managed, "import_module", lambda _: SimpleNamespace(
        CommandInterface=lambda _: SimpleNamespace(Save=save)))
    monkeypatch.setattr(managed, "native_state", dict)
    monkeypatch.setattr(managed, "_inspect_loaded", inspect)
    monkeypatch.setattr(managed, "loaded_native_document", load)
    monkeypatch.setattr(managed, "_preview", render)
    if failure:
        with pytest.raises((RuntimeError, ValueError, FileExistsError)):
            managed.compile_plot_ir(ir_path, native, preview)
        assert not preview.exists()
        if failure == "concurrent_native":
            assert native.read_bytes() == b"unknown external native"
        else:
            assert not native.exists()
    else:
        result = managed.compile_plot_ir(ir_path, native, preview)
        assert result["document"] == str(native)
        assert result["document_sha256"] == file_sha256(native)
        assert result["native_state_hash"] == "audited reference"
        assert result["preview"]["path"] == str(preview)
        assert result["preview"]["sha256"] == file_sha256(preview)
        assert native.read_bytes() == b"complete native Save"
    assert snapshots == [ir] and builds == [ir]
    assert source.read_bytes() == b"original user bytes\n"
    assert staged and not staged[0].exists()


@pytest.mark.parametrize("failure", [None, "save", "scientific", "layout", "paint", "ir_drift", "native_drift", "occupied"])
def test_generated_panel_paints_only_the_audited_reloaded_native(tmp_path, monkeypatch, failure):
    from sciplot_core.studio_core import native_export_adapter

    final = tmp_path / "panel.pdf"
    ir_path = tmp_path / "sealed-ir.json"
    ir_path.write_bytes(b"sealed IR")
    ir = {"schema_version": 2, "scientific_hash": "immutable science", "ir_hash": "exact IR"}
    original = b"actual Save"
    events, saves = [], []
    expected, reopened = object(), object()
    monkeypatch.setattr(managed, "_read_ir", lambda _: (ir, file_sha256(ir_path)))
    monkeypatch.setattr(managed, "fresh_document", lambda _: nullcontext(expected))
    monkeypatch.setattr(managed, "native_state", lambda model: {"reference": model})
    monkeypatch.setattr(managed, "_preview", lambda *_: pytest.fail("A PDF-only panel must not paint a PNG"))

    def save(path):
        assert not final.exists()
        candidate = Path(path)
        saves.append(candidate)
        events.append("save")
        candidate.write_bytes(original)
        if failure == "save":
            raise RuntimeError("interrupted Save")

    def load(candidate, *, exact_scalar_grid):
        assert exact_scalar_grid and candidate.read_bytes() == original
        events.append("reload")
        return nullcontext(reopened)

    def inspect(validated, candidate, reference, loaded, before):
        assert validated == ir and reference == {"reference": expected}
        assert loaded is reopened and before == file_sha256(candidate)
        events.append("audit")
        return {"status": "unchanged", "expected_native_state_hash": "exact native",
                "scientific_audit": {"status": "failed" if failure == "scientific" else "passed"},
                "publication_qa": {"status": "failed" if failure == "layout" else "passed"}}

    def paint(model, fmt, path):
        assert model is reopened and fmt == "pdf" and not final.exists()
        events.append("paint")
        path.write_bytes(b"complete PDF")
        if failure == "paint":
            raise RuntimeError("renderer terminated")
        if failure == "ir_drift":
            ir_path.write_bytes(b"changed IR")
        if failure == "native_drift":
            saves[0].write_bytes(b"changed native")
        if failure == "occupied":
            final.write_bytes(b"outside producer")

    monkeypatch.setattr(managed, "import_module", lambda _: SimpleNamespace(
        CommandInterface=lambda model: SimpleNamespace(Save=save) if model is expected else model))
    monkeypatch.setattr(managed, "loaded_native_document", load)
    monkeypatch.setattr(managed, "_inspect_loaded", inspect)
    monkeypatch.setattr(native_export_adapter, "paint_native_format", paint)

    if failure:
        with pytest.raises((RuntimeError, ValueError, FileExistsError)):
            managed.render_panel_pdf(ir_path, final)
        if failure == "occupied":
            assert final.read_bytes() == b"outside producer"
        else:
            assert not final.exists()
        if failure in {"scientific", "layout"}:
            assert events == ["save", "reload", "audit"]
    else:
        reply = managed.render_panel_pdf(ir_path, final)
        assert events == ["save", "reload", "audit", "paint"]
        assert reply["scientific_hash"] == ir["scientific_hash"] and reply["ir_hash"] == ir["ir_hash"]
        assert reply["pdf_sha256"] == file_sha256(final) and reply["native_state_hash"] == "exact native"
    assert len(saves) == 1 and not list(tmp_path.glob(".sciplot-panel-*"))
