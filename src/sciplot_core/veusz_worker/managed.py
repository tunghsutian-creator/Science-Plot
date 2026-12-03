"""Compile/audit complete PlotIR using fresh native documents, never legacy state."""

from contextlib import contextmanager
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Iterator

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.managed_audit import compare_native_states, native_state, scientific_audit
from sciplot_core.plot_backends.managed_plan import apply_plan, validate_capabilities
from sciplot_core.veusz_worker.document_edit import loaded_native_document, _preview


def _read_ir(path: Path) -> tuple[dict[str, Any], str]:
    from sciplot_core.plot_ir import validate_ir

    payload = path.read_bytes()
    validated = validate_ir(json.loads(payload.decode("utf-8")))
    validate_capabilities(validated)
    return validated, sha256(payload).hexdigest()


@contextmanager
def fresh_document(ir: dict[str, Any]) -> Iterator[Any]:
    from sciplot_core.studio_core.runtime import ensure_veusz_runtime_path
    from sciplot_core.studio_core.qt_compat import ensure_veusz_loader_compat
    from sciplot_core.studio_core.veusz_numeric_persistence import ensure_veusz_numeric_precision
    from sciplot_core.studio_core.veusz_line_joins import ensure_veusz_line_joins

    ensure_veusz_runtime_path()
    ensure_veusz_loader_compat()
    from PyQt6.QtWidgets import QApplication
    import_module("veusz.dataimport")
    import_module("veusz.widgets")
    document = import_module("veusz.document")
    ensure_veusz_numeric_precision()
    ensure_veusz_line_joins()
    existing = QApplication.instance()
    app = existing or QApplication([])
    try:
        loaded = document.Document()
        loaded._sciplot_write_full_precision = True
        loaded._sciplot_exact_scalar_grid = True
        apply_plan(document.CommandInterface(loaded), ir)
        yield loaded
    finally:
        if existing is None:
            app.quit()


@contextmanager
def _audited_candidate(ir: dict[str, Any], candidate: Path) -> Iterator[tuple[Any, dict[str, Any], str]]:
    """Audit the serialized native candidate, not the reference used to create it."""
    with fresh_document(ir) as expected:
        # Snapshot the IR-derived state before Save, so any mutation during
        # serialization cannot also rewrite the reference used for audit.
        reference = native_state(expected)
        import_module("veusz.document").CommandInterface(expected).Save(str(candidate))
    audited_hash = file_sha256(candidate)
    with loaded_native_document(candidate, exact_scalar_grid=True) as loaded:
        result = _inspect_loaded(ir, candidate, reference, loaded, audited_hash)
        if result["status"] != "unchanged" or result["scientific_audit"]["status"] != "passed":
            raise ValueError(f"Saved managed artifact failed native fidelity: {result}")
        if result.get("publication_qa", {}).get("status", "passed") != "passed":
            from sciplot_core.plot_document import DocumentError
            error = DocumentError("publication_qa_failed", "Managed Figure publication QA failed: native text exceeds its resolved layout bounds.",
                                  issues=result["publication_qa"].get("hard", []))
            error.repair = {"action": "correct_layout", "issues": error.issues,
                            "publication_qa": result["publication_qa"], "native_stage": "publication_qa",
                            "save_completed": True, "scientific_audit_status": result["scientific_audit"]["status"],
                            "preview_rendered": False, "canonical_document_published": False}
            raise error
        if file_sha256(candidate) != audited_hash:
            raise ValueError("Managed native document changed after its compilation audit.")
        yield loaded, result, audited_hash


def compile_plot_ir(ir_path: Path, document: Path, preview: Path | None) -> dict[str, Any]:
    if preview is not None and document.resolve() == preview.resolve():
        raise ValueError("A compile preview cannot overwrite its native document.")
    ir, ir_sha256 = _read_ir(ir_path)
    if document.exists():
        raise ValueError("Managed compilation requires a new artifact path; existing native bytes are never replaced.")
    document.parent.mkdir(parents=True, exist_ok=True)
    # A terminated Save or painter must never leave a partial canonical VSZ.
    # The private same-filesystem directory owns this attempt only. Abrupt
    # process death may leave it for diagnosis; a later attempt never adopts
    # or removes unknown old directories or existing canonical bytes.
    with TemporaryDirectory(prefix=".sciplot-compile-", dir=document.parent) as staging:
        candidate = Path(staging) / "document.vsz"
        candidate_preview = Path(staging) / "preview.png"
        audit = _observed_retained if document is not None else _audited_candidate
        with audit(ir, candidate) as (loaded, result, audited_hash):
            image = _preview(loaded, candidate_preview) if preview is not None else None
        if file_sha256(candidate) != audited_hash:
            raise ValueError("Managed native document changed after its compilation audit.")
        with candidate.open("rb") as saved:
            os.fsync(saved.fileno())
        if file_sha256(ir_path) != ir_sha256:
            raise ValueError("Managed IR changed during compilation.")
        # link is an atomic, no-clobber publication of these exact audited
        # bytes. replace would silently overwrite a concurrently created VSZ.
        os.link(candidate, document)
        if file_sha256(document) != audited_hash:
            raise ValueError("Managed native document changed during canonical publication.")
        if preview is not None:
            assert image is not None
            preview.parent.mkdir(parents=True, exist_ok=True)
            os.replace(candidate_preview, preview)
            image = {**image, "path": str(preview)}
    return {"kind": "sciplot_managed_compile", "document": str(document),
            "document_sha256": audited_hash, "ir_path": str(ir_path), "ir_sha256": ir_sha256,
            **({"document_sha256": audited_hash} if document is not None else {}),
            "ir_hash": ir["ir_hash"], "scientific_hash": ir["scientific_hash"],
            "native_state_hash": result["expected_native_state_hash"], "scientific_audit": result["scientific_audit"],
            **({"preview": image} if image is not None else {}),
            **({"publication_qa": result["publication_qa"]} if "publication_qa" in result else {})}


@contextmanager
def _observed_retained(ir: dict[str, Any], document: Path) -> Iterator[tuple[Any, dict[str, Any], str]]:
    before = file_sha256(document)
    with fresh_document(ir) as expected:
        reference = native_state(expected)
        with loaded_native_document(document, exact_scalar_grid=True) as loaded:
            yield loaded, _inspect_loaded(ir, document, reference, loaded, before), before


def render_panel_pdf(ir_path: Path, destination: Path, *, tiff_300: Path | None = None,
                     document: Path | None = None) -> dict[str, Any]:
    """Paint exact native formats from the same audited generated or retained document."""
    from sciplot_core.studio_core.native_export_adapter import paint_native_format

    if destination.suffix.lower() != ".pdf" or destination.exists() or destination.is_symlink():
        raise ValueError("A generated panel requires a new exact PDF path.")
    if tiff_300 is not None and (tiff_300.parent != destination.parent
                                or tiff_300.suffix.lower() != ".tiff"
                                or tiff_300.exists() or tiff_300.is_symlink()):
        raise ValueError("A generated TIFF requires a new exact companion path.")
    ir, ir_sha256 = _read_ir(ir_path)
    if ir["schema_version"] != 2:
        raise ValueError("Generated native formats require a Managed Figure with native layout QA.")
    with TemporaryDirectory(prefix=".sciplot-panel-", dir=destination.parent) as staging:
        candidate = document if document is not None else Path(staging) / "document.vsz"
        targets = {"pdf": destination, **({"tiff_300": tiff_300} if tiff_300 is not None else {})}
        files = {fmt: Path(staging) / ("panel" + target.suffix) for fmt, target in targets.items()}
        audit = _observed_retained if document is not None else _audited_candidate
        with audit(ir, candidate) as (loaded, result, audited_hash):
            if (result["status"] != "unchanged" or result["scientific_audit"]["status"] != "passed"
                    or result["publication_qa"]["status"] != "passed"):
                raise ValueError("The native document failed exact-current fidelity or publication QA.")
            interface = import_module("veusz.document").CommandInterface(loaded)
            for fmt, path in files.items():
                paint_native_format(interface, fmt, path)
        if file_sha256(candidate) != audited_hash or file_sha256(ir_path) != ir_sha256:
            raise ValueError("The generated panel's audited document or IR changed during export.")
        hashes = {fmt: file_sha256(path) for fmt, path in files.items()}
        adopted = []
        try:
            for fmt, target in targets.items():
                os.link(files[fmt], target)
                adopted.append(target)
                if file_sha256(target) != hashes[fmt]:
                    raise ValueError("The generated panel changed during publication.")
        except BaseException:
            for path in adopted:
                path.unlink()
            raise
    return {"kind": "sciplot_generated_panel_pdf", "pdf": str(destination), "pdf_sha256": hashes["pdf"],
            **({"tiff_300": str(tiff_300), "tiff_300_sha256": hashes["tiff_300"]} if tiff_300 is not None else {}),
            **({"document_sha256": audited_hash} if document is not None else {}),
            "ir_hash": ir["ir_hash"], "scientific_hash": ir["scientific_hash"],
            "native_state_hash": result["expected_native_state_hash"], "scientific_audit": result["scientific_audit"],
            "publication_qa": result["publication_qa"]}


def inspect_plot_ir(ir_path: Path, document: Path, *, preview: Path | None = None) -> dict[str, Any]:
    if preview is not None:
        destination = preview.resolve()
        if destination in {ir_path.resolve(), document.resolve()}:
            raise ValueError("A managed preview cannot replace its source document or IR.")
        if destination.suffix.lower() != ".png":
            raise ValueError("The preview output must be a PNG file.")
    ir, ir_sha256 = _read_ir(ir_path)
    with _observed_retained(ir, document) as (actual, result, before):
        if (preview is None or result["status"] != "unchanged" or result["scientific_audit"]["status"] != "passed"
                or result.get("publication_qa", {}).get("status", "passed") != "passed"):
            return result
        preview.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".sciplot-preview-", dir=preview.parent) as staging:
            candidate = Path(staging) / "preview.png"
            image = _preview(actual, candidate)
            if file_sha256(document) != before or file_sha256(ir_path) != ir_sha256:
                raise ValueError("Managed native document or IR changed during audited preview.")
            os.replace(candidate, preview)
        return {**result, "preview": {**image, "path": str(preview)}}


def _inspect_loaded(ir: dict[str, Any], document: Path, reference: dict[str, Any],
                    actual: Any, before: str) -> dict[str, Any]:
    qa: dict[str, Any] | None = None
    comparison = compare_native_states(ir, reference, native_state(actual))
    try:
        audit = scientific_audit(ir, actual)
    except (ValueError, KeyError) as exc:
        audit = {"status": "failed", "reason": str(exc)}
    if ir.get("schema_version") == 2:
        from sciplot_core.plot_backends.figure_qa import native_publication_qa
        qa = native_publication_qa(ir, actual)
    if file_sha256(document) != before:
        raise ValueError("Managed native document changed during inspection.")
    return {"kind": "sciplot_external_mutation", **comparison, "scientific_audit": audit,
            "document": str(document), "document_sha256": before, "ir_hash": ir["ir_hash"],
            **({"publication_qa": qa} if qa is not None else {})}
