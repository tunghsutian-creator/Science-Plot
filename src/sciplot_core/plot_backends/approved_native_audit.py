"""Hold one independent final edit inspection for this invocation, never for a cold handoff."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256


@dataclass(frozen=True)
class _Target:
    canonical_sha256: str
    ir_hash: str
    document: Path


@dataclass(frozen=True)
class EditAudit:
    target: _Target
    ir_path: Path
    ir_sha256: str
    renderer: dict[str, str]
    inspection: dict[str, Any]

    def matches_bytes(self) -> bool:
        return (file_sha256(self.target.document) == self.inspection["document_sha256"]
                and file_sha256(self.ir_path) == self.ir_sha256)


@dataclass
class _Invocation:
    compiler: object
    target: _Target | None = None
    audit: EditAudit | None = None


_ACTIVE: ContextVar[_Invocation | None] = ContextVar("approved_final_edit_native_audit", default=None)


@contextmanager
def edit_inspection_scope(compiler: object) -> Iterator[None]:
    token = _ACTIVE.set(_Invocation(compiler))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


@contextmanager
def final_edit_inspection(compiler: object, binding: dict[str, Any]) -> Iterator[None]:
    active = _ACTIVE.get()
    if active is None or active.compiler is not compiler:
        yield
        return
    active.audit = None
    active.target = _Target(binding["canonical_sha256"], binding["ir_hash"], Path(binding["document"]).resolve())
    try:
        yield
    except BaseException:
        active.audit = None
        raise
    finally:
        active.target = None


def awaits_edit_inspection(compiler: object) -> bool:
    active = _ACTIVE.get()
    return active is not None and active.compiler is compiler and active.target is not None


def has_edit_inspection(compiler: object) -> bool:
    active = _ACTIVE.get()
    return active is not None and active.compiler is compiler and active.audit is not None


def retain_edit_inspection(compiler: object, ir: dict[str, Any], ir_path: Path, document: Path,
                           inspection: dict[str, Any], renderer: dict[str, str]) -> None:
    active = _ACTIVE.get()
    if active is None or active.compiler is not compiler or active.target is None:
        return
    target = active.target
    if (ir["schema_version"] != 2 or target.ir_hash != ir["ir_hash"] or target.document != document
            or inspection.get("kind") != "sciplot_external_mutation" or inspection.get("status") != "unchanged"
            or inspection.get("document") != str(document) or inspection.get("ir_hash") != target.ir_hash
            or not inspection.get("native_state_hash") or not inspection.get("document_sha256")
            or (inspection.get("scientific_audit") or {}).get("status") != "passed"
            or inspection["scientific_audit"].get("scientific_hash") != ir["scientific_hash"]
            or inspection["scientific_audit"].get("ir_hash") != target.ir_hash
            or (inspection.get("publication_qa") or {}).get("status") != "passed"):
        return
    audit = EditAudit(target, ir_path, canonical_json_sha256(ir, allow_nan=False), renderer, inspection)
    try:
        if audit.matches_bytes():
            active.audit = audit
    except OSError:
        return  # Missing optional evidence still requires ordinary independent export audit.


def take_edit_inspection(compiler: object, *, canonical_sha256: str, ir: dict[str, Any],
                         document: Path, renderer: dict[str, str]) -> EditAudit | None:
    active = _ACTIVE.get()
    if active is None or active.compiler is not compiler or active.audit is None:
        return None
    audit, active.audit = active.audit, None
    if (audit.target != _Target(canonical_sha256, ir["ir_hash"], document.resolve())
            or audit.renderer != renderer):
        return None
    try:
        return audit if audit.matches_bytes() else None
    except OSError:
        return None
