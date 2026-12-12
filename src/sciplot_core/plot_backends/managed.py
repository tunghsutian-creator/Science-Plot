"""Backend compiler: complete neutral PlotIR to disposable Veusz artifacts."""

from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
import sys
from typing import Any
from uuid import uuid4

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import (
    PersistentWorker, run_worker, runtime_proof_identity, runtime_proof_scope,
)
from sciplot_core.native_process.session import fence_cold_runtime
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_backends.managed_plan import validate_capabilities
from sciplot_core.studio_core.export_execution import export_studio_document, optional_export_arguments
from sciplot_core.source_coverage.native_file_snapshots import observed_native_document
from sciplot_core.veusz_runtime import veusz_worker_environment
from .approved_native_audit import (
    awaits_edit_inspection, retain_edit_inspection, take_edit_inspection,
)
from .managed_artifacts import artifact_scope


def _domain_failure(stderr: str | bytes | None) -> DocumentError | None:
    text = stderr.decode(errors="replace") if isinstance(stderr, bytes) else stderr
    for line in reversed((text or "").splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if (not isinstance(value, dict) or value.get("kind") != "sciplot_worker_failure"
                or value.get("version") != 1 or not isinstance(value.get("reason_code"), str)
                or not isinstance(value.get("message"), str) or not isinstance(value.get("issues"), list)
                or not all(isinstance(issue, dict) for issue in value["issues"])
                or not isinstance(value.get("repair"), dict)):
            continue
        error = DocumentError(value["reason_code"], value["message"], issues=value["issues"])
        error.repair = value["repair"]
        return error
    return None


def compiler_identity() -> dict[str, str]:
    # Reuse the native runtime's byte identity, including shared helpers,
    # vendored Veusz, interpreter/packages and relevant renderer environment.
    # It is build metadata, never part of scientific or PlotIR identity.
    return {"name": "sciplot.veusz.plot_ir", "version": "2", "content_hash": runtime_proof_identity()}


class ManagedVeuszCompiler:
    """Own native process lifetime; data/semantic compilation is outside this boundary."""

    def __init__(self, *, warm: bool = True) -> None:
        self._worker = PersistentWorker() if warm else None

    def close(self) -> None:
        if self._worker is not None:
            self._worker.close()

    def native_scope(self) -> Any:
        return self._worker.activate() if self._worker else nullcontext()

    def _run(self, arguments: list[str]) -> dict[str, Any]:
        try:
            with self.native_scope():
                result = run_worker([sys.executable, "-m", "sciplot_core.veusz_worker", *arguments],
                                    text=True, capture_output=True, check=True, timeout=120,
                                    env=veusz_worker_environment(), cold_runner=subprocess.run)
        except subprocess.CalledProcessError as exc:
            # The full original streams remain on the subprocess cause. Only a
            # closed worker-domain envelope is promoted to a corrective reply.
            error = _domain_failure(exc.stderr)
            if error is not None:
                raise error from exc
            raise
        payload: dict[str, Any] = json.loads(result.stdout)
        return payload

    def _write_ir(self, ir: dict[str, Any], output: Path) -> Path:
        from sciplot_core.plot_ir import validate_ir

        validate_ir(ir)
        validate_capabilities(ir)
        output.mkdir(parents=True, exist_ok=True)
        path = output / f"plot-ir-{ir['ir_hash']}.json"
        encoded = json.dumps(ir, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if path.exists() and path.read_bytes() != encoded:
            raise ValueError("Managed IR evidence file has changed.")
        if not path.exists():
            path.write_bytes(encoded)
        return path

    def compile_ir(self, ir: dict[str, Any], output: Path, *, preview: bool = True) -> dict[str, Any]:
        output = output.expanduser().resolve()
        ir_path = self._write_ir(ir, output)
        document = output / "document.vsz"
        arguments = ["compile-plot-ir", str(ir_path), str(document)]
        artifacts = {"document": document}
        if preview:
            thumbnail = output / "preview.png"
            if thumbnail.exists():
                thumbnail = output / ("preview-" + uuid4().hex + ".png")
            arguments.extend(("--preview", str(thumbnail)))
            artifacts["preview"] = thumbnail
        with artifact_scope(arguments, inputs={"ir": ir_path}, outputs=artifacts):
            result = self._run(arguments)
        if result["ir_hash"] != ir["ir_hash"] or result["scientific_hash"] != ir["scientific_hash"]:
            raise ValueError("Managed compiler response does not match its requested IR identity.")
        result["compiler_identity"] = compiler_identity()
        if (result["ir_path"] != str(ir_path) or result["document"] != str(document)
                or file_sha256(ir_path) != result["ir_sha256"]):
            raise ValueError("Managed compiler response does not match its saved IR evidence.")
        result["evidence_files"] = {str(ir_path): result["ir_sha256"], str(document): result["document_sha256"]}
        if preview:
            result["evidence_files"][result["preview"]["path"]] = result["preview"]["sha256"]
        return result

    def render_panel_pdf(self, ir: dict[str, Any], destination: Path, *, tiff_300: Path | None = None,
                         retained: tuple[Path, str] | None = None) -> dict[str, Any]:
        """Paint a new audited native PDF and optional TIFF without adopting a VSZ."""
        destination = destination.parent.resolve() / destination.name
        ir_path = self._write_ir(ir, destination.parent)
        arguments = ["render-panel-pdf", str(ir_path), str(destination)]
        outputs = {"pdf": destination}
        if tiff_300 is not None:
            tiff_300 = tiff_300.parent.resolve() / tiff_300.name
            arguments.extend(("--tiff-300", str(tiff_300)))
            outputs["tiff"] = tiff_300
        inputs = {"ir": ir_path}
        if retained is not None:
            document, expected_sha = retained
            arguments.extend(("--document", str(document)))
            inputs["document"] = document
            if file_sha256(document) != expected_sha:
                raise ValueError("The retained native bytes changed before display export.")
        with artifact_scope(arguments, inputs=inputs, outputs=outputs):
            result = self._run(arguments)
        if (result["kind"] != "sciplot_generated_panel_pdf" or result["pdf"] != str(destination)
                or result["ir_hash"] != ir["ir_hash"] or result["scientific_hash"] != ir["scientific_hash"]
                or result["scientific_audit"]["status"] != "passed" or result["publication_qa"]["status"] != "passed"
                or file_sha256(destination) != result["pdf_sha256"]):
            raise ValueError("The generated panel PDF does not match its audited PlotIR or export bytes.")
        if tiff_300 is not None and (result.get("tiff_300") != str(tiff_300)
                                     or file_sha256(tiff_300) != result.get("tiff_300_sha256")):
            raise ValueError("The generated TIFF does not match the audited figure.")
        if retained is not None and (result.get("document_sha256") != expected_sha
                                     or file_sha256(document) != expected_sha):
            raise ValueError("The retained native bytes changed during display export.")
        return result

    def inspect_ir(self, ir: dict[str, Any], document: Path, *, preview: Path | None = None) -> dict[str, Any]:
        document = document.expanduser().resolve()
        ir_path = self._write_ir(ir, document.parent)
        arguments = ["inspect-plot-ir", str(ir_path), str(document)]
        if preview is not None:
            arguments.extend(("--preview", str(preview)))
        retain = preview is None and awaits_edit_inspection(self)
        with (self.native_scope() if retain else nullcontext()), (runtime_proof_scope() if retain else nullcontext()):
            renderer = compiler_identity() if retain else None
            with artifact_scope(arguments, inputs={"ir": ir_path, "document": document},
                                outputs={"preview": preview} if preview is not None else None):
                result = self._run(arguments)
            if result["ir_hash"] != ir["ir_hash"]:
                raise ValueError("Managed inspection response does not match its requested IR identity.")
            if renderer is not None:
                self._fence_runtime()
                retain_edit_inspection(self, ir, ir_path, document, result, renderer)
        return result

    def _require_exact(self, ir: dict[str, Any], document: Path, *, preview: Path | None = None) -> dict[str, Any]:
        result = self.inspect_ir(ir, document, preview=preview)
        if result["status"] != "unchanged" or result["scientific_audit"]["status"] != "passed":
            error = DocumentError("external_mutation", "Managed native artifact differs from its canonical PlotIR.")
            error.repair = {"action": "inspect_external_mutation", "opaque_native_change": result["opaque_native_change"]}
            raise error
        if result.get("publication_qa", {}).get("status", "passed") != "passed":
            raise DocumentError("publication_qa_failed", "Managed Figure fails deterministic native publication QA.",
                                issues=result["publication_qa"].get("hard", []))
        return result

    def export_ir(self, ir: dict[str, Any], document: Path, output: Path, *,
                  formats: tuple[str, ...] = ("pdf", "tiff_300"),
                  edited_canonical_sha256: str | None = None) -> dict[str, Any]:
        renderer = compiler_identity()
        audit = (take_edit_inspection(self, canonical_sha256=edited_canonical_sha256, ir=ir,
                                     document=document, renderer=renderer)
                 if edited_canonical_sha256 is not None and formats else None)
        if audit is None:
            before = self._require_exact(ir, document)
            return self._export_audited_ir(ir, document, output, formats, before, renderer)
        with self.native_scope(), runtime_proof_scope():
            self._fence_runtime()
            if compiler_identity() != audit.renderer:
                before = self._require_exact(ir, document)
                return self._export_audited_ir(ir, document, output, formats, before, compiler_identity())
            result = self._export_audited_ir(ir, document, output, formats, audit.inspection, audit.renderer)
            if not audit.matches_bytes():
                raise ValueError("The independently inspected Managed IR or native document changed during export.")
            self._fence_runtime()
            return result

    def _export_fresh_ir(self, ir: dict[str, Any], document: Path, output: Path, formats: tuple[str, ...],
                         built: dict[str, Any]) -> dict[str, Any]:
        """Use this call's Save/reopen audit, not a saved or reconstructed receipt."""
        document = document.resolve(strict=True)
        ir_path = document.parent / f"plot-ir-{ir['ir_hash']}.json"
        renderer = compiler_identity()
        if (built["kind"] != "sciplot_managed_compile" or built["document"] != str(document)
                or built["compiler_identity"] != renderer or built["ir_path"] != str(ir_path)
                or built["ir_hash"] != ir["ir_hash"] or built["scientific_hash"] != ir["scientific_hash"]
                or built["scientific_audit"]["status"] != "passed" or built["publication_qa"]["status"] != "passed"
                or not built["native_state_hash"] or file_sha256(document) != built["document_sha256"]
                or file_sha256(ir_path) != built["ir_sha256"]):
            raise ValueError("The newly audited Managed artifact or its exact IR evidence changed.")
        result = self._export_audited_ir(ir, document, output, formats, built, renderer)
        if file_sha256(ir_path) != built["ir_sha256"]:
            raise ValueError("The audited Managed IR changed during export.")
        self._fence_runtime()
        return result

    def _fence_runtime(self) -> None:
        if self._worker is not None:
            self._worker.require_current_runtime()
        else:
            fence_cold_runtime()

    def _export_audited_ir(self, ir: dict[str, Any], document: Path, output: Path, formats: tuple[str, ...],
                           before: dict[str, Any], renderer: dict[str, str]) -> dict[str, Any]:
        output = output.expanduser().resolve()
        if formats:
            arguments = ["export-document", str(document), "--formats", ",".join(formats), "--out", str(output)]
            scalar_grid = bool(ir.get("scalar_grids"))
            if scalar_grid:
                arguments.append("--exact-scalar-grid")
            with self.native_scope(), observed_native_document(arguments, document, expected_sha256=before["document_sha256"]):
                result = export_studio_document(document, formats=list(formats), output_dir=output,
                    **optional_export_arguments(exact_scalar_grid=scalar_grid))
        else:
            # A data or editable-source handoff needs the exact native audit,
            # not raster/vector companions. Seal the native document itself.
            result = {"exports": [{"path": str(document), "format": "vsz", "sha256": before["document_sha256"]}]}
        if file_sha256(document) != before["document_sha256"]:
            raise ValueError("Managed native artifact changed during export.")
        evidence = {str(document): before["document_sha256"]}
        evidence.update({record["path"]: record["sha256"] for record in result["exports"]})
        # Reuse is optional; older or incomplete audits still require a live native inspection.
        proof = ({"native_export_audit": {key: before[key] for key in ("native_state_hash", "document_sha256", "ir_hash")}
                  | {"compiler_identity": renderer}}
                 if all(key in before for key in ("native_state_hash", "document_sha256", "ir_hash"))
                 and compiler_identity() == renderer else {})
        return {**result, **proof, "status": "exported", "ready_to_use": True, "evidence_files": evidence,
                "scientific_audit": before["scientific_audit"], "ir_hash": ir["ir_hash"],
                **({"publication_qa": before["publication_qa"]} if "publication_qa" in before else {})}

    def render_ir(self, ir: dict[str, Any], document: Path, output: Path) -> dict[str, Any]:
        document, output = document.expanduser().resolve(), output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        audited = self._require_exact(ir, document, preview=output)
        if file_sha256(document) != audited["document_sha256"]:
            raise ValueError("Managed native artifact changed during audited preview.")
        return {"kind": "sciplot_document_preview", "version": 1, "status": "passed",
                "document": {"path": str(document), "sha256": audited["document_sha256"]},
                "preview": audited["preview"], "scientific_audit": audited["scientific_audit"],
                **({"native_state_hash": audited["native_state_hash"], "compiler_identity": compiler_identity()}
                   if "native_state_hash" in audited else {}),
                **({"publication_qa": audited["publication_qa"]} if "publication_qa" in audited else {})}
