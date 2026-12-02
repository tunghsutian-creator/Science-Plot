"""Historical native edit evidence for standalone archive Save As."""

from pathlib import Path
import re
from typing import Any, NamedTuple

from sciplot_core.foundation.json_io import read_json_object
from sciplot_core.plot_engine.typed_intent import intent_edits
from sciplot_core.plot_ir import validate_ir

from .attached_repository import AttachedProjectRepository
from .context import transaction_path
from .contracts import RevisionToken
from .journal_identity import is_archive_series_command, saved_command
from .project_file import ProjectFileSession
from .project_file_summary import PROJECT_FILE_EDIT_PROPERTIES


class _RecordedEdit(NamedTuple):
    preview: str
    preview_sha256: str
    artifact: str
    binding: dict[str, Any]
    review: dict[str, Any] | None


def _recorded_edit(entry: dict[str, Any], name: str, record: dict[str, Any]) -> _RecordedEdit | None:
    """Identify the exact native products owned by one completed standalone edit."""
    if record["phase"] != "complete" or record.get("export_deferred") is not True:
        return None
    review = record.get("review")
    if not isinstance(review, dict):
        return None
    preview, audit = review.get("preview"), review.get("scientific_audit")
    if (not isinstance(preview, dict) or not isinstance(audit, dict)
            or not isinstance(preview.get("path"), str) or not isinstance(preview.get("sha256"), str)):
        return None
    command = saved_command(record)
    if command is None:
        return None
    if command.kind == "intent":
        request = command.original_payload
        edits = intent_edits(request)
        if request.get("mode") != "apply" or not isinstance(edits, list) or not edits or not all(
            isinstance(edit, dict) and edit.get("property") in PROJECT_FILE_EDIT_PROPERTIES for edit in edits
        ):
            return None
    elif not is_archive_series_command(command):
        return None
    origin = Path(entry["origin_root"])
    transaction = transaction_path(origin, command.idempotency_key)
    image = Path(preview["path"])
    binding = record["binding"]
    identity = binding.get("ir_hash")
    if (transaction != origin / name or image.parent.parent != transaction.parent or image.name != "preview.png"
            or not re.fullmatch(r"preview-[a-f0-9]{32}", image.parent.name)
            or audit.get("status") != "passed" or audit.get("scientific_hash") != record["document"]["scientific_hash"]
            or not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{64}", identity)
            or audit.get("ir_hash") != identity):
        return None
    cache = f"semantic-derived/{entry['id']}"
    return _RecordedEdit(f"{cache}/state/{image.relative_to(origin).as_posix()}", preview["sha256"],
                         f"{cache}/output/artifacts/{identity}", binding, review)


def _recorded_before_edit(owner: AttachedProjectRepository, entry: dict[str, Any], record: dict[str, Any],
                          edit: _RecordedEdit) -> _RecordedEdit | None:
    # A standalone source patch renders the committed base as well as its
    # candidate. Reuse the sealed base binding, not a recalculated IR or path.
    assert edit.review is not None
    preview = edit.review.get("before_preview")
    if not isinstance(preview, dict) or not isinstance(preview.get("sha256"), str):
        return None
    origin = Path(entry["origin_root"])
    before = str(Path(edit.preview).with_name("before.png"))
    cache = f"semantic-derived/{entry['id']}"
    path = origin / before.removeprefix(cache + "/state/")
    if preview.get("path") != str(path):
        return None
    original = record["before"]
    envelope = owner.load_revision(owner.attachment.root, original["revision"])
    binding = envelope["binding"]
    identity = binding.get("ir_hash")
    if (RevisionToken.of(envelope["document"]) != RevisionToken.of(original)
            or not isinstance(identity, str) or re.fullmatch(r"[a-f0-9]{64}", identity) is None):
        return None
    return _RecordedEdit(before, preview["sha256"], f"{cache}/output/artifacts/{identity}", binding, None)


def _recorded_artifacts(session: ProjectFileSession, members: dict[str, str], edit: _RecordedEdit) -> set[str]:
    """Check a historical compiler product without opening or rerendering native state."""
    prefix = edit.artifact + "/"
    known = {"build.json", "compile-intent.json", "document.vsz", "preview.png",
             f"plot-ir-{edit.binding['ir_hash']}.json"}
    paths = {prefix + name for name in known}
    if not paths <= members.keys() or members[prefix + "preview.png"] != edit.preview_sha256:
        return set()

    def stored(name: str) -> dict[str, Any]:
        return read_json_object(session.store.root / ".sciplot_store" / prefix / name) or {}

    try:
        build, intent = stored("build.json"), stored("compile-intent.json")
        ir_hash = edit.binding["ir_hash"]
        if (build.get("ir_hash") != ir_hash or intent.get("ir_hash") != ir_hash
                or intent.get("canonical_sha256") != edit.binding["canonical_sha256"]
                or build.get("document_sha256") != members[prefix + "document.vsz"]
                or not build.get("native_state_hash") or not build.get("compile_id")
                or build.get("compile_id") != intent.get("compile_id")
                or not build.get("compiler_identity")
                or build["compiler_identity"] != intent.get("compiler_identity")
                or validate_ir(stored(f"plot-ir-{ir_hash}.json"))["ir_hash"] != ir_hash):
            return set()
        if edit.review is not None and any(build.get(key) != edit.review.get(key)
                                            for key in ("native_state_hash", "compiler_identity")):
            return set()
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return paths
