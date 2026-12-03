"""Adapt full managed compilation to the existing durable transaction interface."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from sciplot_core.foundation.file_hashing import existing_file_sha256, file_sha256
from sciplot_core.native_process import runtime_proof_scope
from sciplot_core.plot_backends.approved_native_audit import edit_inspection_scope, final_edit_inspection, has_edit_inspection
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler, compiler_identity
from sciplot_core.plot_document import validate_document

from sciplot_core.project_lifecycle.errors import EngineError
from .content_store import verify_document_content
from .builtin_history import fingerprint_for_read
from .managed_state import declared_host_files, declared_input_files, prepare_binding, read_canonical, require_inputs, resolved_ir, scientific_binding, seal_export_ir, source_input_path
from .managed_source_groups import physical_path, source_groups
from .storage import read, write
from sciplot_core.project_lifecycle.context import exists


def _input_role(document: dict[str, Any], name: str, host_files: set[str]) -> tuple[str | None, list[dict[str, Any]]]:
    """Match declared literals/host pins before an exact projected-source lookup."""
    from sciplot_core.foundation.source_locations import selected_source_resolver
    from sciplot_core.project_store.runtime import ProjectSourceResolver
    from sciplot_core.project_store.errors import ProjectStoreError

    groups = source_groups(document)
    key = physical_path(name)
    if key in groups:
        return key, groups[key]
    if key in host_files:
        return key, []
    resolver = selected_source_resolver()
    if isinstance(resolver, ProjectSourceResolver):
        try:
            key = physical_path(resolver.literal_path(Path(name)))
        except (OSError, ProjectStoreError):
            return None, []
        if key in groups:
            return key, groups[key]
    return None, []


def fingerprint_input_roles(binding: dict[str, Any], *, input_document: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, set[str], dict[str, str]]:
    """Observe declared roles for one guard; the canonical artifact stays separate."""
    canonical = read_canonical(binding) if "canonical_document" in binding else None
    expected_files: dict[str, str] = fingerprint_for_read(binding)["files"]
    inputs = canonical
    if input_document is not None:
        inputs = validate_document(input_document)
        if (canonical is None or inputs.get("plot_type") != "ManagedPlot"
                or inputs["plot_id"] != canonical["plot_id"]):
            raise EngineError("managed_input_context_conflict", "The observed input roles must exactly match this plot's acknowledged scientific guards.")
    host_files = set(declared_host_files(inputs)) if inputs is not None else set()
    if input_document is not None:
        assert inputs is not None
        roles: dict[str, str] = {}
        for name, sha in expected_files.items():
            key, _sources = _input_role(inputs, name, host_files)
            if key is None or key in roles:
                raise EngineError("managed_input_context_conflict", "The observed inputs lack one exact acknowledged role.")
            roles[key] = sha
        if roles != declared_input_files(inputs):
            raise EngineError("managed_input_context_conflict", "The observed input roles must exactly match this plot's acknowledged scientific guards.")
    return inputs, host_files, expected_files


def native_build_record(ir_hash: str, evidence: dict[str, Any], compile_id: str) -> dict[str, Any]:
    """Seal the exact native artifact observed by the Managed compiler."""
    return {"ir_hash": ir_hash, "document_sha256": evidence["document_sha256"],
            "native_state_hash": evidence["native_state_hash"],
            "compiler_identity": evidence.get("compiler_identity") or compiler_identity(), "compile_id": compile_id}


class _FreshNativeReview(dict[str, Any]):
    """A just-audited native byte seal that is not restored by journal JSON."""
    document_sha256: str | None = None
    selected_ir: dict[str, Any] | None = None


class ManagedBackend:
    def __init__(self) -> None:
        self.compiler = ManagedVeuszCompiler()

    def native_scope(self) -> Any:
        return self.compiler.native_scope()

    def close(self) -> None:
        self.compiler.close()

    def edit_inspection_scope(self) -> Any:
        return edit_inspection_scope(self.compiler)

    def _owned_intent(self, binding: dict[str, Any]) -> dict[str, Any] | None:
        native = Path(binding["document"])
        path, marker = native.parent / "compile-intent.json", native.parent / "build.json"
        if not exists(path):
            return None
        value = read(path)
        compile_id = value.get("compile_id")
        if (value.get("ir_hash") != binding["ir_hash"] or value.get("canonical_sha256") != binding["canonical_sha256"]
                or not isinstance(compile_id, str) or not compile_id):
            return None
        compiler = value.get("compiler_identity")
        if not isinstance(compiler, dict) or not all(isinstance(compiler.get(key), str) and compiler[key]
                                                     for key in ("name", "version", "content_hash")):
            return None
        # A prior renderer identity does not erase an unfinished attempt. This
        # identifies a candidate for fresh inspection, not an audited artifact.
        if exists(marker) and read(marker).get("compile_id") == compile_id:
            return None
        return value

    def fingerprint(self, binding: dict[str, Any], *,
                    input_document: dict[str, Any] | None = None) -> dict[str, Any]:
        from sciplot_core.project_lifecycle.attachment_sources import attached_fingerprint_window

        with attached_fingerprint_window():
            inputs, host_files, expected_files = fingerprint_input_roles(binding, input_document=input_document)
            files = {name: self._source_hash(inputs, name, sha, host_files=host_files)
                     for name, sha in expected_files.items()}
        native = Path(binding["document"])
        expected = binding["ir_hash"]
        if native.exists():
            marker = native.parent / "build.json"
            if not exists(marker):
                expected = binding["ir_hash"] if self._owned_intent(binding) else "untracked_native_artifact"
            else:
                record = read(marker)
                if record.get("ir_hash") != binding["ir_hash"] or record.get("document_sha256") != file_sha256(native):
                    expected = binding["ir_hash"] if self._owned_intent(binding) else "external_native_mutation"
        return {"files": files, "artifacts": {str(native): expected}}

    @staticmethod
    def _source_hash(canonical: dict[str, Any] | None, name: str, sha: str, *,
                     host_files: set[str] | None = None) -> str | None:
        from sciplot_core.foundation.source_locations import selected_source_resolver
        from sciplot_core.project_store.runtime import ProjectSourceResolver, inspect_runtime_source_file
        from sciplot_core.project_store.errors import ProjectStoreError

        sources: list[dict[str, Any]] = []
        resolver = selected_source_resolver()
        if canonical is not None:
            declared = set(declared_host_files(canonical)) if host_files is None else host_files
            key, sources = _input_role(canonical, name, declared)
            if key is None:
                return None
            if not sources:
                return existing_file_sha256(Path(name))
            if any(source['sha256'] != sha for source in sources):
                return None
        if sources and isinstance(resolver, ProjectSourceResolver) and not getattr(resolver, 'pending', ()):
            # Currentness observes an explicitly selected version without
            # materializing its disposable source view. An in-flight declared
            # source still belongs to its original admission/compile path.
            try:
                values = {inspect_runtime_source_file(item['path'], expected_sha256=sha, source_id=item['source_id']).sha256
                          for item in sources}
            except (OSError, ProjectStoreError):
                return None
            if len(values) != 1:
                raise EngineError('managed_source_locator_conflict', 'One sealed source has conflicting observed versions.')
            return next(iter(values))
        original = sources[0]['path'] if sources else name
        return existing_file_sha256(source_input_path(canonical, original, sha) if canonical is not None else Path(name))

    def _bound_ir(self, binding: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        canonical = read_canonical(binding)
        require_inputs(canonical)
        root = Path(binding["root"])
        # Re-resolve IR from canonical state even if all generated files vanished.
        ir = resolved_ir(root, canonical)
        if ir["ir_hash"] != binding["ir_hash"]:
            raise EngineError("managed_ir_conflict", "Canonical state does not reproduce the bound PlotIR identity.")
        ir_path = Path(binding["ir_path"])
        if not exists(ir_path):
            write(ir_path, ir)
        return canonical, ir

    def _ensure(self, binding: dict[str, Any], *, verify_existing: bool = True, preview: bool = True) -> tuple[dict[str, Any], Path]:
        canonical, ir = self._bound_ir(binding)
        native, _ = self._materialize_native(binding, canonical, ir, verify_existing=verify_existing, preview=preview)
        return ir, native

    def _materialize_native(self, binding: dict[str, Any], canonical: dict[str, Any],
                            ir: dict[str, Any], *, verify_existing: bool, preview: bool = True) -> tuple[Path, dict[str, Any] | None]:
        """Materialize or recover; render/export already inspect the existing artifact."""
        native = Path(binding["document"])
        marker = native.parent / "build.json"
        intent = self._owned_intent(binding)
        rebuild = not native.exists()
        built = None
        if native.exists():
            if self.fingerprint(binding) != fingerprint_for_read(binding):
                raise EngineError("managed_external_mutation", "An existing managed artifact changed outside its document.",
                                  action="inspect_external_mutation")
            record = read(marker) if exists(marker) else None
            # A known previous compiler product can be discarded on compiler
            # version change, after its own byte seal excludes manual edits.
            current_compiler = compiler_identity()
            rebuild = bool(record and record.get("compiler_identity") != current_compiler
                           and record.get("document_sha256") == existing_file_sha256(native))
            if intent or (verify_existing and not rebuild):
                inspected = self.compiler.inspect_ir(ir, native)
                exact = inspected["status"] == "unchanged" and inspected["scientific_audit"]["status"] == "passed"
                if not exact and not rebuild:
                    raise EngineError("managed_external_mutation", "Existing native state does not exactly reproduce its canonical PlotIR.")
                if exact:
                    rebuild = False
                if intent and exact:
                    if compiler_identity() != current_compiler:
                        raise EngineError("native_runtime_changed", "The native renderer changed during compile recovery.",
                                          action="restart_local_plot_service")
                    if file_sha256(native) != inspected["document_sha256"]:
                        raise EngineError("managed_external_mutation", "The managed artifact changed after recovery inspection.",
                                          action="inspect_external_mutation")
                    write(marker, native_build_record(
                        ir["ir_hash"], {**inspected, "compiler_identity": current_compiler}, intent["compile_id"]))
        if rebuild:
            intent = {"ir_hash": binding["ir_hash"], "canonical_sha256": binding["canonical_sha256"],
                      "compiler_identity": compiler_identity(), "compile_id": uuid4().hex}
            write(native.parent / "compile-intent.json", intent)
            if native.exists():
                previous = read(marker)
                if previous.get("document_sha256") != file_sha256(native):
                    raise EngineError("managed_external_mutation", "The previous compiler product changed before rebuild.")
                # This exact byte-sealed, obsolete compiler product is disposable.
                # The durable intent makes interruption before or after deletion recoverable.
                native.unlink()
            built = (self.compiler.compile_ir(ir, native.parent) if preview
                     else self.compiler.compile_ir(ir, native.parent, preview=False))
            write(marker, native_build_record(ir["ir_hash"], built, intent["compile_id"]))
        require_inputs(canonical)
        return native, built

    @staticmethod
    def _copy_compiled_preview(native: Path, built: dict[str, Any], destination: Path) -> dict[str, Any]:
        """Copy only the exact preview just compiled from these audited native bytes."""
        image = built["preview"]
        pixels = Path(image["path"]).read_bytes()
        if sha256(pixels).hexdigest() != image["sha256"] or file_sha256(native) != built["document_sha256"]:
            raise EngineError("managed_external_mutation", "The audited managed native document or preview changed before reuse.")
        destination.write_bytes(pixels)
        return {**image, "path": str(destination)}

    def preview(self, document: dict[str, Any], binding: dict[str, Any], new_document: dict[str, Any],
                diff: list[dict[str, Any]], output: Path) -> dict[str, Any]:
        prepared = prepare_binding(Path(binding["root"]), new_document, output=Path(binding["output"]))
        append = any(item["property"] == "source.append" for item in diff)
        replacement = any(item["property"] == "source.sha256" and "replacement_path" in item["after"] for item in diff)
        return self.preview_prepared(document, binding, prepared, output, compare=append or replacement, append=append)

    def preview_prepared(self, document: dict[str, Any], binding: dict[str, Any], prepared: Any,
                         output: Path, *, compare: bool, append: bool = False) -> dict[str, Any]:
        """Audit and render an already bound canonical candidate, without publishing."""
        candidate = prepared.binding
        # Persistence is a fresh observation boundary even within this call.
        # Verify its canonical/CAS bytes without decoding and compiling them a
        # second time; no later operation receives this local IR calculation.
        canonical = read_canonical(candidate)
        verify_document_content(Path(candidate["root"]), canonical)
        if prepared.ir["ir_hash"] != candidate["ir_hash"]:
            raise EngineError("managed_ir_conflict", "The local compilation does not match its prepared binding.")
        # This replaces _ensure's fresh input admission after model/IR writes;
        # the same invocation's pure compilation need not be performed again.
        require_inputs(canonical)
        ir = prepared.ir
        native, built = self._materialize_native(candidate, canonical, ir, verify_existing=False)
        output.mkdir(parents=True, exist_ok=True)
        if built is None:
            preview = self.compiler.render_ir(ir, native, output / "preview.png")
        else:
            # The compiler rendered these exact audited bytes in this invocation.
            # Keep the review image in its transaction directory as before.
            preview = {**built, "preview": self._copy_compiled_preview(native, built, output / "preview.png")}
        review = _FreshNativeReview({"scientific_audit": preview["scientific_audit"], "preview": preview.get("preview", preview),
                  "_managed_binding": candidate,
                  **{key: preview[key] for key in ("native_state_hash", "compiler_identity") if key in preview}})
        review.document_sha256 = built["document_sha256"] if built is not None else None
        if compare:
            # The before-image belongs to the original canonical artifact;
            # the transaction guard observes the admitted candidate sources.
            baseline = scientific_binding(binding, document)
            before_model, before_ir = self._bound_ir(baseline)
            before_native, baseline_built = self._materialize_native(baseline, before_model, before_ir, verify_existing=False)
            if baseline_built is None:
                before = self.compiler.render_ir(before_ir, before_native, output / "before.png")
            else:
                before = {**baseline_built, "preview": self._copy_compiled_preview(before_native, baseline_built, output / "before.png")}
            review["before_preview"] = before["preview"]
            review["clipped_geometry"] = [warning for warning in ir.get("layout_qa", {}).get("soft", [])
                                           if warning["code"] == "geometry_outside_current_domain"]
            review["before_native"] = {"ir_hash": before_ir["ir_hash"], "native_state_hash": before["native_state_hash"],
                                       "scientific_audit": before["scientific_audit"]["status"]}
            if append:
                review["source_append"] = {"before_layer_ids": [layer["id"] for view in before_ir["views"] for layer in view["layers"]],
                    "candidate_layer_ids": [layer["id"] for view in ir["views"] for layer in view["layers"]],
                    "before_scientific_audit": before["scientific_audit"]}
        return review

    def preview_comparison(self, binding: dict[str, Any], document: dict[str, Any],
                           output: Path, selected: dict[str, Any]) -> dict[str, Any]:
        from sciplot_core.project_lifecycle.attachment_sources import attached_fingerprint_window
        from sciplot_core.project_store.runtime import project_read_window
        from .managed_comparison_assets import adopt

        # Binding preparation and exact staged-byte adoption are local to this
        # disposable Store. Only the subsequent independent audit uses a worker.
        with project_read_window(), attached_fingerprint_window():
            prepared = prepare_binding(Path(binding["root"]), document, output=Path(binding["output"]))
            canonical = read_canonical(prepared.binding)
            verify_document_content(Path(prepared.binding["root"]), canonical)
            require_inputs(canonical)
            review = _FreshNativeReview(adopt(prepared.binding, prepared.ir, output, selected))
        review.selected_ir = prepared.ir
        return review

    def apply(self, binding: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
        candidate = review["_managed_binding"]
        if isinstance(review, _FreshNativeReview) and review.document_sha256 is not None:
            native = Path(candidate["document"])
            canonical = read_canonical(candidate)
            require_inputs(canonical)
            if (existing_file_sha256(native) != review.document_sha256
                    or read(native.parent / "build.json") != native_build_record(
                        candidate["ir_hash"], {**review, "document_sha256": review.document_sha256},
                        read(native.parent / "compile-intent.json")["compile_id"])
                    or compiler_identity() != review["compiler_identity"]):
                raise EngineError("comparison_candidate_changed", "The freshly audited native candidate changed before preparation.")
        elif "_selected_native_sha256" in review:
            # The winner has already compiled. Reopen and audit its exact
            # committed candidate bytes; never regenerate an altered/missing one.
            from sciplot_core.project_lifecycle.attachment_sources import attached_fingerprint_window
            from sciplot_core.project_store.runtime import project_read_window

            with project_read_window(), attached_fingerprint_window():
                native = Path(candidate["document"])
                canonical = read_canonical(candidate)
                require_inputs(canonical)
                retained = review.selected_ir if isinstance(review, _FreshNativeReview) else None
                if retained is None:
                    ir = resolved_ir(Path(candidate["root"]), canonical)
                else:
                    # Only an in-process exact adoption can supply this witness.
                    # A restarted journal still reconstructs from canonical state.
                    ir = retained
                    verify_document_content(Path(candidate["root"]), canonical)
                    if read(Path(candidate["ir_path"])) != ir:
                        raise EngineError("comparison_candidate_changed", "The adopted candidate PlotIR changed before its native reopen audit.")
                if (existing_file_sha256(native) != review["_selected_native_sha256"]
                        or compiler_identity() != review["compiler_identity"] or ir["ir_hash"] != candidate["ir_hash"]):
                    raise EngineError("comparison_candidate_changed", "The selected native artifact no longer matches its exact review.")
            observed = self.compiler.inspect_ir(ir, native)
            if (observed["status"] != "unchanged" or observed["scientific_audit"]["status"] != "passed"
                    or observed["document_sha256"] != review["_selected_native_sha256"]
                    or observed["native_state_hash"] != review["native_state_hash"]
                    or compiler_identity() != review["compiler_identity"]):
                raise EngineError("comparison_candidate_changed", "The selected native artifact failed its exact reopen audit.")
        else:
            with final_edit_inspection(self.compiler, candidate):
                self._ensure(candidate)
        return {"status": "adopted_managed_artifact", "_managed_binding": deepcopy(candidate)}

    def refresh_binding(self, binding: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        return dict(result["_managed_binding"])

    def export(self, binding: dict[str, Any]) -> dict[str, Any]:
        ir, native = self._ensure(binding, verify_existing=False)
        result = self.compiler.export_ir(ir, native, native.parent / "exports")
        seal_export_ir(binding, ir, result)
        result["exports"].append({"path": str(native), "format": "vsz", "sha256": file_sha256(native)})
        return result

    def materialize_native_view(self, binding: dict[str, Any]) -> None:
        """Produce the same reopened/audited VSZ, without an unused review image."""
        self._ensure(binding, verify_existing=False, preview=False)

    def render_retained_display(self, ir: dict[str, Any], output: Path, *, tiff: bool,
                                retained: tuple[Path, str] | None = None) -> dict[str, Any]:
        """Use the current native renderer's audited load for a display-only artifact."""
        from sciplot_core.policy.export_formats import export_suffix

        with self.native_scope(), runtime_proof_scope():
            renderer = compiler_identity()
            pdf = output / ("document" + export_suffix("pdf")[0])
            tiff_path = output / ("document" + export_suffix("tiff_300")[0]) if tiff else None
            options = {"tiff_300": tiff_path} if tiff else {}
            if retained is not None:
                options["retained"] = retained
            proof = self.compiler.render_panel_pdf(ir, pdf, **options)
            self.compiler._fence_runtime()
            if compiler_identity() != renderer:
                raise ValueError("The audited display renderer changed during export.")
        return {**proof, "compiler_identity": renderer}

    def export_selected(self, binding: dict[str, Any], output: Path, formats: tuple[str, ...], *,
                        frozen_ir: dict[str, Any] | None = None) -> dict[str, Any]:
        """Audit the exact native bytes; a frozen cold revision uses only private scratch."""
        native = Path(binding["document"])
        if frozen_ir is not None:
            ir = frozen_ir
            if ir["ir_hash"] != binding["ir_hash"]:
                raise EngineError("managed_ir_conflict", "The historical PlotIR does not match the exact saved binding.")
            if not native.exists():
                self.compiler.compile_ir(ir, native.parent, preview=False)
        elif native.exists():
            canonical = read_canonical(binding)
            require_inputs(canonical)
            ir = resolved_ir(Path(binding["root"]), canonical)
        else:
            canonical, ir = self._bound_ir(binding)
            with self.native_scope(), runtime_proof_scope():
                native, built = self._materialize_native(binding, canonical, ir, verify_existing=False, preview=False)
                if built is not None and formats and ir["schema_version"] == 2:
                    result = self.compiler._export_fresh_ir(ir, native, output, formats, built)
                    seal_export_ir(binding, ir, result)
                    return result
        if ir["ir_hash"] != binding["ir_hash"]:
            raise EngineError("managed_ir_conflict", "Canonical state does not reproduce the bound PlotIR identity.")
        retained = frozen_ir is None and has_edit_inspection(self.compiler)
        result = self.compiler.export_ir(ir, native, output, formats=formats,
            **({"edited_canonical_sha256": binding["canonical_sha256"]} if retained else {}))
        seal_export_ir(binding, ir, result)
        return result

    def render(self, binding: dict[str, Any], output: Path) -> dict[str, Any]:
        canonical, ir = self._bound_ir(binding)
        native, built = self._materialize_native(binding, canonical, ir, verify_existing=False)
        output.mkdir(parents=True, exist_ok=True)
        if built is None:
            return self.compiler.render_ir(ir, native, output / "preview.png")

        # The worker just audited the saved VSZ and ran the same PNG painter as
        # render_ir. Preserve its public receipt and output directory, without
        # commissioning a second inspection and painting of the same bytes.
        return {"kind": "sciplot_document_preview", "version": 1, "status": "passed",
                "document": {"path": str(native.resolve()), "sha256": built["document_sha256"]},
                "preview": self._copy_compiled_preview(native, built, output.resolve() / "preview.png"),
                **{key: built[key] for key in ("scientific_audit", "native_state_hash", "compiler_identity", "publication_qa")
                   if key in built}}
