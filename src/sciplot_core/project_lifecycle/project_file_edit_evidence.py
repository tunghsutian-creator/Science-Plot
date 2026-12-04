"""Physical Store inventory and exact historical native evidence for archive Save As."""

from pathlib import Path
import re
from typing import Any, NamedTuple

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.json_io import read_json_object
from sciplot_core.panel_assembly.archive_assets import ASSET_PREFIX
from sciplot_core.panel_assembly.schema import ARCHIVE_LAYOUT_MEMBER, ARCHIVE_PAGE_PREFIX
from sciplot_core.plot_engine.typed_intent import intent_edits
from sciplot_core.plot_ir import validate_ir

from .attached_repository import AttachedProjectRepository
from .context import transaction_path
from .contracts import RevisionToken
from .journal_identity import is_archive_series_command, saved_command
from .project_file import ProjectFileSession
from .project_file_summary import PROJECT_FILE_EDIT_PROPERTIES


_STORE_STATE = re.compile(
    r"commands/[a-f0-9]{64}\.json|generations/[a-f0-9]{32,64}\.json|objects/[a-f0-9]{2}/[a-f0-9]{64}"
    r"|drafts/[a-f0-9]{64}/[a-f0-9]{64}(?:\.json|/writes/(?:\.sciplot_semantic/.+|"
    + re.escape(ARCHIVE_LAYOUT_MEMBER) + "|" + re.escape(ARCHIVE_PAGE_PREFIX) + r"[a-z0-9][a-z0-9_-]{0,63}\.json))"
)
_STORE_DESCRIPTORS = {"head.json", "local_locations.json", "local_resource_roots.json", "local_sources.json", "relocation.json"}
_DERIVED_STATE = re.compile(r"state/(?:ir/[a-f0-9]{64}\.json|export-cache\.json)")
_CURRENT_OUTPUTS = {"build.json", "compile-intent.json", "document.vsz", "preview.png",
                    "exports/document.pdf", "exports/document_300dpi.tiff"}


class _RecordedEdit(NamedTuple):
    preview: str
    preview_sha256: str
    artifact: str
    binding: dict[str, Any]
    review: dict[str, Any] | None
    exported: dict[str, str] | None = None


def _recorded_edit(entry: dict[str, Any], name: str, record: dict[str, Any]) -> _RecordedEdit | None:
    """Identify the exact native products owned by one completed standalone edit."""
    if record["phase"] != "complete":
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
    if record.get("export_deferred") is not True:
        changes = command.business_payload.get("changes")
        if (command.kind != "patch" or command.business_payload.get("intent_class") != "scientific"
                or not isinstance(changes, list) or not changes or not all(
                    isinstance(change, dict) and change.get("property") == "transform.parameters" for change in changes)):
            return None
    elif command.kind == "intent":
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


def _recorded_publication(owner: AttachedProjectRepository, entry: dict[str, Any], name: str,
                          record: dict[str, Any], edit: _RecordedEdit | None) -> _RecordedEdit | None:
    """Bind historical export members to their committed revision and native audit."""
    exported = record.get("export")
    if record["phase"] != "complete" or not isinstance(exported, dict) or exported.get("status") != "exported":
        return None
    proof = exported.get("native_export_audit")
    if not isinstance(proof, dict) or proof.get("compiled_preview_name", "preview.png") != "preview.png":
        return None
    preview = proof.get("compiled_preview_sha256", edit.preview_sha256 if edit else None)
    if not isinstance(preview, str) or re.fullmatch(r"[a-f0-9]{64}", preview) is None:
        return None
    command = saved_command(record)
    if (command is None or (command.kind != "export" and edit is None)
            or transaction_path(Path(entry["origin_root"]), command.idempotency_key) != Path(entry["origin_root"]) / name):
        return None
    doc, binding = record["document"], record["binding"]
    envelope = owner.load_revision(owner.attachment.root, doc["revision"])
    ir = binding["ir_hash"]
    audit = exported.get("scientific_audit", {})
    if (RevisionToken.of(envelope["document"]) != RevisionToken.of(doc) or doc["plot_id"] != entry["plot_id"]
            or envelope["binding"]["ir_hash"] != ir or proof.get("ir_hash") != ir
            or proof.get("canonical_sha256") != binding["canonical_sha256"]
            or binding["canonical_sha256"] != envelope["binding"]["canonical_sha256"]
            or not isinstance(audit, dict) or audit.get("status") != "passed" or audit.get("scientific_hash") != doc["scientific_hash"]):
        return None
    prefix = f"semantic-derived/{entry['id']}/output/artifacts/{ir}"
    native = Path(binding["document"])
    if native != Path(binding["output"]) / "artifacts" / ir / "document.vsz":
        return None
    files = record.get("artifact_files")
    rows = exported.get("exports")
    if not isinstance(files, dict) or not isinstance(rows, list):
        return None
    native_sha = proof.get("document_sha256")
    if (not isinstance(native_sha, str) or files.get(str(native)) != native_sha or not proof.get("ir_sha256")
            or files.get(binding["ir_path"]) != proof["ir_sha256"]):
        return None
    seals = {"document.vsz": native_sha}
    formats = {"pdf": "exports/document.pdf", "tiff_300": "exports/document_300dpi.tiff"}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("format"), str):
            return None
        if (member := formats.get(row["format"])) is not None:
            if row.get("path") != str(native.parent / member) or not isinstance(row.get("sha256"), str) or row["sha256"] != files.get(row["path"]):
                return None
            seals[member] = row["sha256"]
    return _RecordedEdit(prefix + "/preview.png", preview, prefix, binding, proof, seals)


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
        compiler_ir = stored(f"plot-ir-{ir_hash}.json")
        if (build.get("ir_hash") != ir_hash or intent.get("ir_hash") != ir_hash
                or intent.get("canonical_sha256") != edit.binding["canonical_sha256"]
                or build.get("document_sha256") != members[prefix + "document.vsz"]
                or not build.get("native_state_hash") or not build.get("compile_id")
                or build.get("compile_id") != intent.get("compile_id")
                or not build.get("compiler_identity")
                or build["compiler_identity"] != intent.get("compiler_identity")
                or validate_ir(compiler_ir)["ir_hash"] != ir_hash
                or edit.exported is not None and canonical_json_sha256(compiler_ir, allow_nan=False) != members[prefix + f"plot-ir-{ir_hash}.json"]):
            return set()
        if edit.review is not None and any(build.get(key) != edit.review.get(key)
                                            for key in ("native_state_hash", "compiler_identity")):
            return set()
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    if edit.exported is not None:
        for name, sha in edit.exported.items():
            if members.get(prefix + name) != sha:
                return set()
            paths.add(prefix + name)
    return paths


def archive_inventory_recognized(session: ProjectFileSession, snapshot: dict[str, Any],
                                 current_ir: dict[str, str], recorded_edits: list[_RecordedEdit],
                                 commands: tuple[dict[str, Any], ...]) -> bool:
    """Recognize only sealed Store records and exact compiler products, outside logical members."""
    views = {f"sources/{identity}/{version}/{Path(row['locator']).name}": version
             for identity, versions in snapshot["sources"].items()
             for version, row in versions.items() if row.get("locator")}
    inventory = session.opened_member_hashes()
    previews = {edit.preview: edit.preview_sha256 for edit in recorded_edits if edit.exported is None}
    current = {f"semantic-derived/{identity}/output/artifacts/{ir}" for identity, ir in current_ir.items()}
    past = {path for edit in recorded_edits if edit.artifact not in current
            for path in _recorded_artifacts(session, inventory, edit)}
    # Save As itself can leave sealed staging views for its committed writes.
    # Match those exact receipt paths, not arbitrary files in the asset namespace.
    staged_assets = {
        Path(path).relative_to(session.store.root / ".sciplot_store").as_posix(): match[1]
        for command in commands
        for logical, path in command.get("staged_paths", {}).items()
        if (match := re.fullmatch(re.escape(ASSET_PREFIX) + r"([a-f0-9]{64})", logical))
    }
    for name, sha in inventory.items():
        if (name in _STORE_DESCRIPTORS or _STORE_STATE.fullmatch(name) or views.get(name) == sha
                or previews.get(name) == sha or staged_assets.get(name) == sha or name in past):
            continue
        if name.startswith("semantic-derived/"):
            identity, _, rest = name.removeprefix("semantic-derived/").partition("/")
            if ir := current_ir.get(identity):
                # These are disposable, regenerable products of the unchanged
                # IR, not registered user assets or old export authorizations.
                prefix = f"output/artifacts/{ir}/"
                outputs = _CURRENT_OUTPUTS | {f"plot-ir-{ir}.json"}
                if _DERIVED_STATE.fullmatch(rest) or (rest.startswith(prefix) and rest.removeprefix(prefix) in outputs):
                    continue
        return False
    return True
