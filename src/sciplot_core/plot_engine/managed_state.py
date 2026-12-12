"""Canonical managed snapshots and exact per-plot scientific input closure."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from pathlib import Path
import re
from typing import Any, NamedTuple

from sciplot_core.foundation.file_hashing import existing_file_sha256
from sciplot_core.foundation.source_locations import selected_source_resolver
from sciplot_core.native_process import runtime_proof_scope
from sciplot_core.plot_document import validate_document
from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.plot_transforms import builtin_files, require_builtin

from .content_store import referenced_files, resolve_document_content
from sciplot_core.project_lifecycle.errors import EngineError
from .managed_source_groups import add_input, input_role, source_groups, source_input_path as source_input_path
from .storage import digest, read, write
from sciplot_core.project_lifecycle.context import exists


def is_managed(document: dict[str, Any]) -> bool:
    return document.get("plot_type") == "ManagedPlot"


def _input_files(document: dict[str, Any], *, authenticate: bool, include_sources: bool = True) -> dict[str, str]:
    files: dict[str, str] = {}
    if include_sources:
        for source in document["scientific"]["data_sources"]:
            add_input(files, source["path"], source["sha256"])
    registry = document["scientific"]["provenance"]["managed"].get("executors", {})
    for executor in registry.values():
        add_input(files, executor["executable"], executor["identity"]["executable_sha256"])
        add_input(files, executor["script"], executor["identity"]["script_sha256"])
    builtins = [node for node in document["scientific"]["transforms"] if node["executor"]["kind"] == "builtin"]
    for node in builtins:
        try:
            if authenticate:
                require_builtin(node)
            implementation = builtin_files(node["kind"], node["executor"])
        except (OSError, DocumentError) as exc:
            changed = getattr(exc, "reason_code", None) == "transform_runtime_changed"
            raise EngineError("managed_builtin_executor_changed" if changed else "managed_builtin_executor_unavailable",
                              "Restore the saved immutable builtin version before scientific reconstruction.",
                              action="restore_builtin_executor", targets=["transform:" + node["id"]],
                              automatic_refresh=False, automatic_retry=False) from exc
        for path, sha256 in implementation.items():
            add_input(files, path, sha256)
    return files


def declared_host_files(document: dict[str, Any]) -> dict[str, str]:
    """Expected implementation/executor roles, not evidence of current bytes."""
    return _input_files(document, authenticate=False, include_sources=False)


def declared_input_files(document: dict[str, Any]) -> dict[str, str]:
    """Expected scientific/host roles; this declaration grants no source IO."""
    return _input_files(document, authenticate=False)


def acknowledged_input_roles(canonical: dict[str, Any] | None, expected_files: dict[str, str],
                             input_document: dict[str, Any] | None) -> tuple[dict[str, Any] | None, set[str], dict[str, str]]:
    """Match an observed input document to the exact declared scientific guards."""
    inputs = canonical
    if input_document is not None:
        inputs = validate_document(input_document)
        if (canonical is None or inputs.get("plot_type") != "ManagedPlot"
                or inputs["plot_id"] != canonical["plot_id"]):
            raise EngineError("managed_input_context_conflict", "The observed input roles must exactly match this plot's acknowledged scientific guards.")
    host_files = set(declared_host_files(inputs)) if inputs is not None else set()
    if input_document is not None:
        assert inputs is not None
        groups = source_groups(inputs) if selected_source_resolver() is None else None
        roles: dict[str, str] = {}
        for name, sha in expected_files.items():
            key = input_role(groups if groups is not None else source_groups(inputs), name, host_files)
            if key is None or key in roles:
                raise EngineError("managed_input_context_conflict", "The observed inputs lack one exact acknowledged role.")
            roles[key] = sha
        if roles != declared_input_files(inputs):
            raise EngineError("managed_input_context_conflict", "The observed input roles must exactly match this plot's acknowledged scientific guards.")
    return inputs, host_files, expected_files


def input_files(document: dict[str, Any]) -> dict[str, str]:
    return _input_files(document, authenticate=True)


def require_inputs(document: dict[str, Any], *, observe_bound_sources: bool = False) -> None:
    from sciplot_core.project_store.runtime import inspect_runtime_source_file

    groups = source_groups(document) if observe_bound_sources else {}

    def changed_input(path: str, sha: str) -> bool:
        if path not in groups:
            return existing_file_sha256(source_input_path(document, path, sha)) != sha
        for source in groups[path]:
            fact = inspect_runtime_source_file(source["path"], expected_sha256=sha, source_id=source["source_id"])
            if fact.physical is not None or fact.sha256 != sha:
                return True
        return False

    changed = [path for path, sha in input_files(document).items() if changed_input(path, sha)]
    if changed:
        raise EngineError("managed_inputs_changed", "Only explicitly bound current scientific inputs may be compiled.",
                          action="refresh_scientific_binding", changed=changed)


def resolved_ir(root: Path, document: dict[str, Any]) -> dict[str, Any]:
    from sciplot_core.plot_ir import compile_document

    expanded = resolve_document_content(root, document)
    datasets = expanded["scientific"]["provenance"]["datasets"]
    from sciplot_core.project_lifecycle.context import capability_profile

    return compile_document(document, datasets, capabilities=capability_profile())


class ManagedPreparation(NamedTuple):
    binding: dict[str, Any]
    ir: dict[str, Any]


def prepare_binding(root: Path, document: dict[str, Any], *, output: Path) -> ManagedPreparation:
    """Observe and persist one binding, retaining this invocation's compilation.

    The returned calculation is local data, not a stored or caller-supplied
    currentness certificate. Later operations reconstruct from canonical state.
    """
    from sciplot_core.plot_ir import compile_document
    from sciplot_core.plot_transforms.graph import dependency_graph
    from sciplot_core.project_lifecycle.context import capability_profile

    document = validate_document(document)
    if not is_managed(document):
        raise EngineError("managed_authority_required", "Only an explicit ManagedPlot can own disposable backend artifacts.")
    require_inputs(document)
    expanded = resolve_document_content(root, document)
    datasets = expanded["scientific"]["provenance"]["datasets"]
    ir = compile_document(document, datasets, capabilities=capability_profile())
    canonical_sha256 = digest(document)
    model_path = root / "models" / (canonical_sha256 + ".json")
    ir_path = root / "ir" / (ir["ir_hash"] + ".json")
    for path, value in ((model_path, document), (ir_path, ir)):
        if exists(path) and digest(read(path)) != digest(value):
            raise EngineError("managed_state_corrupt", "An immutable managed state file changed.")
        if not exists(path):
            write(path, value)
    native = output / "artifacts" / ir["ir_hash"] / "document.vsz"
    files = input_files(document)
    binding = {"kind": "sciplot_managed_binding", "version": 1, "root": str(root), "output": str(output),
            "canonical_document": str(model_path), "canonical_sha256": canonical_sha256,
            "ir_path": str(ir_path), "ir_hash": ir["ir_hash"], "document": str(native),
            "scientific_content_files": referenced_files(root, document),
            "fingerprint": {"files": files, "artifacts": {str(native): ir["ir_hash"]}},
            "graph": dependency_graph(document, datasets)}
    return ManagedPreparation(binding, ir)


def read_canonical(binding: dict[str, Any]) -> dict[str, Any]:
    document = validate_document(read(Path(binding["canonical_document"])))
    if digest(document) != binding["canonical_sha256"]:
        raise EngineError("managed_state_corrupt", "The canonical document no longer matches its bound immutable identity.")
    return document


def scientific_binding(binding: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    """Update acknowledged scientific guards while retaining the old native baseline."""
    result = deepcopy(binding)
    result["fingerprint"]["files"] = input_files(document)
    return result


@contextmanager
def first_native_export(binding: dict[str, Any], ir: dict[str, Any],
                        native_scope: Callable[[], AbstractContextManager[None]]) -> Iterator[bool]:
    """Only a new v2 publication may carry its compile proof into the first paint."""
    native = Path(binding["document"])
    if (ir["schema_version"] != 2 or native.exists()
            or any(exists(native.parent / name) for name in ("compile-intent.json", "build.json"))):
        yield False
        return
    with native_scope(), runtime_proof_scope():
        yield True


def seal_export_ir(binding: dict[str, Any], ir: dict[str, Any], result: dict[str, Any], *,
                   compiled: dict[str, Any] | None = None) -> None:
    """Bind the same audited publication to the canonical figure and saved PlotIR bytes."""
    if "native_export_audit" in result:
        import json
        from sciplot_core.source_coverage.file_snapshots import _physical_file_snapshot

        ir_path = Path(binding["ir_path"])
        snapshot = _physical_file_snapshot(ir_path, literal=ir_path, label="Managed published PlotIR")
        if json.loads(snapshot["bytes"]) != ir:
            raise EngineError("managed_ir_conflict", "The saved PlotIR differs from the audited export.")
        result["native_export_audit"].update(canonical_sha256=binding["canonical_sha256"], ir_sha256=snapshot["sha256"])
        result["evidence_files"][str(ir_path)] = snapshot["sha256"]
        # Only this compile can bind the original PNG to the audited native bytes.
        # Reopening a native document does not authenticate an existing sidecar.
        proof = result["native_export_audit"]
        if compiled is not None and (preview := compiled.get("preview")) is not None:
            image = Path(preview["path"])
            if (image.parent != Path(binding["document"]).parent or not re.fullmatch(r"preview(?:-[a-f0-9]{32})?\.png", image.name)
                    or compiled["evidence_files"].get(str(image)) != preview["sha256"]
                    or any(compiled[key] != proof[key] for key in
                           ("ir_hash", "native_state_hash", "document_sha256", "compiler_identity"))):
                raise EngineError("managed_ir_conflict", "The compiled preview and audited publication disagree.")
            proof["compiled_preview_sha256"] = preview["sha256"]
            if image.name != "preview.png":
                proof["compiled_preview_name"] = image.name
