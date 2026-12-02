"""Detached verified native candidate shared by archive edits and restore."""

from base64 import b64decode, b64encode
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.panel_assembly.archive_review_storage import (
    _directory as _private_directory,
    expire_reviews,
    held_review,
    read_review_file,
    review_digest,
    review_root,
)
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.studio_core.source_update_files import reject_symlink_path

from .errors import EngineError

if TYPE_CHECKING:
    from .project_file import ProjectFileSession


_FAMILY = "figure-reviews"
_KIND = "sciplot_private_archive_native_review"
_PREVIEW_LIMIT = 512 * 1024


def review_native_candidate(ir: dict[str, Any], *, compiler: ManagedVeuszCompiler | None = None,
                            directory: Path | None = None) -> dict[str, Any]:
    """Compile and verify preview bytes without retaining a journal or native candidate."""
    lifetime = closing(ManagedVeuszCompiler()) if compiler is None else nullcontext(compiler)
    owner = TemporaryDirectory(prefix="sciplot-native-review-") if directory is None else nullcontext(str(directory))
    with owner as scratch, lifetime as renderer:
        reviewed = renderer.compile_ir(ir, Path(scratch))
        if (reviewed.get("scientific_audit") or {}).get("status") != "passed":
            raise EngineError("document_scientific_audit_failed", "The candidate did not pass native scientific review.")
        preview = reviewed["preview"]
        with Path(preview["path"]).open("rb") as stream:
            bitmap = stream.read(_PREVIEW_LIMIT + 1)
        if len(bitmap) > _PREVIEW_LIMIT:
            raise EngineError("project_file_review_preview_size", "The native preview exceeds the inline review size.")
        if sha256(bitmap).hexdigest() != preview["sha256"]:
            raise EngineError("project_file_review_preview_changed", "The native review image no longer matches its verified bytes.")
    retained = ({"assets": {"files": {Path(key).name: sha for key, sha in reviewed["evidence_files"].items()},
                            "preview": {"sha256": preview["sha256"], "file_name": Path(preview["path"]).name},
                            "scientific_audit": reviewed["scientific_audit"]}} if directory is not None else {})
    return {**retained, "preview": _inline_preview(bitmap, preview["sha256"]),
            "review": {"ir_hash": ir["ir_hash"], "native_state_hash": reviewed["native_state_hash"],
                       "compiler_identity": reviewed["compiler_identity"]}}


def _inline_preview(bitmap: bytes, digest: str) -> dict[str, str]:
    return {"mime_type": "image/png", "sha256": digest, "base64": b64encode(bitmap).decode("ascii")}


def _unavailable() -> EngineError:
    return EngineError("project_file_native_review_unavailable",
                       "The exact native review is unavailable. Review the current figure again.",
                       action="review_again")


def _changed() -> EngineError:
    return EngineError("project_file_native_review_changed",
                       "The exact reviewed native candidate or image changed. Review the current figure again.",
                       action="review_again")


def archive_review_scope(session: "ProjectFileSession", operation: str, command: dict[str, Any]) -> dict[str, Any]:
    """Bind the operation's own exact original request to this archive receipt."""
    return {"operation": operation, "path": str(session.path), "project": session.project_id,
            "archive_sha256": session.opened_sha256, "generation": session.opened_generation,
            "command_sha256": review_digest(command)}


@contextmanager
def stage_native_review(*, family: str = _FAMILY) -> Iterator[Path]:
    """Use existing finite private custody; staging never writes to the archive."""
    try:
        cache = review_root(create=True, family=family)
        expire_reviews(cache)
    except (OSError, ValueError) as exc:
        raise _unavailable() from exc
    with TemporaryDirectory(dir=cache, prefix=".review-") as scratch:
        yield Path(scratch)


def store_native_review(stage: Path, record: dict[str, Any], *, kind: str = _KIND) -> str:
    """Seal an operation manifest only after all exact native files are ready."""
    record = {**record, "kind": kind, "nonce": uuid4().hex}
    review_id = review_digest(record)
    atomic_write_json(stage / "review.json", record)
    stage.rename(stage.parent / review_id)
    return review_id


@contextmanager
def hold_native_review(review_id: str, *, family: str = _FAMILY,
                       kind: str = _KIND) -> Iterator[tuple[Path, dict[str, Any]]]:
    """Lease one unchanged exact receipt for read/adopt; do not repaint on failure."""
    if not isinstance(review_id, str) or not re.fullmatch(r"[a-f0-9]{64}", review_id):
        raise _unavailable()
    with ExitStack() as stack:
        try:
            held = stack.enter_context(held_review(review_id, family=family, kind=kind))
        except AssemblyError as exc:
            error = _changed if exc.reason_code == "assembly_review_changed" else _unavailable
            raise error() from exc
        except (OSError, ValueError) as exc:
            raise _unavailable() from exc
        assert held is not None
        yield held


def discard_native_review(review_id: str, *, family: str = _FAMILY, kind: str = _KIND) -> None:
    """Best-effort cancel/cleanup of exactly one temporary native review."""
    try:
        with hold_native_review(review_id, family=family, kind=kind) as (stage, _record):
            shutil.rmtree(stage, ignore_errors=True)
    except EngineError:
        # An expired or currently held stage is not safe to remove on cancel.
        return


def _asset_path(stage: Path, file_name: str) -> Path:
    if not file_name or file_name in {".", ".."} or Path(file_name).name != file_name:
        raise _changed()
    return stage / file_name


def store_review_preview(stage: Path, file_name: str, preview: dict[str, Any]) -> dict[str, str]:
    """Retain only the verified inline image, not the unselected native scene."""
    path = _asset_path(stage, file_name)
    bitmap = b64decode(preview["base64"], validate=True)
    if len(bitmap) > _PREVIEW_LIMIT or sha256(bitmap).hexdigest() != preview["sha256"]:
        raise _changed()
    with path.open("xb") as stream:
        stream.write(bitmap)
    return {"file_name": file_name, "sha256": preview["sha256"]}


def read_review_preview(stage: Path, asset: dict[str, Any]) -> dict[str, str]:
    """Return the image from this leased review, not a newly rendered substitute."""
    try:
        reject_symlink_path(stage)
        _private_directory(stage)
        bitmap = read_review_file(_asset_path(stage, asset["file_name"]), expected=asset["sha256"], contents=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise _changed() from exc
    assert bitmap is not None
    if len(bitmap) > _PREVIEW_LIMIT:
        raise _changed()
    return _inline_preview(bitmap, asset["sha256"])


def verify_review_assets(stage: Path, assets: dict[str, Any], *, review: dict[str, Any],
                         check_hashes: bool = False) -> Path:
    """Check the exact file set in the held private stage before it can be used."""
    try:
        reject_symlink_path(stage)
        _private_directory(stage)
        preview = assets["preview"]
        preview_path = _asset_path(stage, preview["file_name"])
        checks = assets["files"]
        if (set(checks) != {"document.vsz", f"plot-ir-{review['ir_hash']}.json", preview_path.name}
                or checks[preview_path.name] != preview["sha256"]):
            raise _changed()
        for name, sha in checks.items():
            read_review_file(_asset_path(stage, name), expected=sha if check_hashes else None)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise _changed() from exc
    return preview_path


def reviewed_comparison(stage: Path, assets: dict[str, Any], *, baseline: dict[str, Any],
                        review: dict[str, Any], operation_id: str) -> dict[str, Any]:
    """Bind held files for the existing Managed adopter and independent audit."""
    # Exact hashes and IR content are rechecked while copying, at time of use.
    preview_path = verify_review_assets(stage, assets, review=review)
    return {**review, "baseline": baseline, "export": False, "changed": True,
            "operation_id": operation_id,
            "assets": {**assets, "directory": str(stage),
                       "preview": {"path": str(preview_path), "sha256": assets["preview"]["sha256"]}}}


def without_review_locations(transaction: dict[str, Any]) -> dict[str, Any]:
    """Keep approved receipt proofs, not transient pre-save custody paths."""
    if transaction.get("phase") != "complete":
        return transaction
    selection = transaction.get("comparison_selection", {})
    assets = selection.get("assets")
    if assets is None:
        return transaction
    retained = {key: value for key, value in assets.items() if key != "directory"}
    retained["preview"] = {key: value for key, value in assets["preview"].items() if key != "path"}
    return {**transaction, "comparison_selection": {**selection, "assets": retained}}
