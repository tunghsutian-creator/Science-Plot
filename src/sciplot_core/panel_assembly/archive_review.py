"""One audited candidate, one exact archive edit, and optional same-byte publication."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from sciplot_core.delivery.file_set_validation import installed_snapshot_matches
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.foundation.canonical_paths import canonical_path, directory_identity
from sciplot_core.native_process import verified_runtime_identity, runtime_proof_scope
from sciplot_core.project_commands import ProjectCommands
from sciplot_core.project_lifecycle.project_file_catalog import project_file_read_session

from .archive_pages import load_pages
from .archive_selection import require_current
from . import archive, archive_render
from .archive_assets import ASSET_PREFIX, asset_issues
from .archive_pages import encode_page, page_member
from .archive_review_storage import (
    expire_reviews, held_review, read_record, read_review_file, review_digest, review_root,
)
from .archive_source_data import PAGE_ARTIFACTS, publish_reviewed_page, stage_page_source_data
from .errors import AssemblyError

_RECEIPT_FIELDS = ("project_file", "project_id", "page_id", "name", "revision", "pdf_sha256")


def _archive_unchanged(session: Any) -> None:
    if not session.matches_path(session.path, exact=True):
        raise AssemblyError("assembly_archive_changed", "The original project file changed. Review the current page again.")


def _proof_receipt(record: dict[str, Any], review_id: str) -> dict[str, Any]:
    proof = {key: record[key] for key in _RECEIPT_FIELDS}
    if "forked_from" in record:
        proof["forked_from"] = record["forked_from"]
    return {**proof, "review_id": review_id, "page_sha256": record["page_sha256"]}


def review_archive_page(request: dict[str, Any]) -> dict[str, Any]:
    edit = request["edit"]
    page_id = edit.get("page_id", "default")
    with project_file_read_session(Path(request["project_file"])) as session:
        files, members = archive._archive_page_inventory(session, request["expected_project_id"])
        if session.opened_generation != request["expected_generation"]:
            raise AssemblyError("assembly_revision_conflict", "The project changed since selecting the draft. Inspect the current page.")
        current = load_pages(session, {page_id: members[page_id]} if page_id in members else {})
        name, before, _ = current.get(page_id, ("Default", None, None))
        candidate = archive.prepare_archive_page(session, edit, files, members, name, before, review=True)
        owner = review_root(create=True)
        expire_reviews(owner)
        with TemporaryDirectory(dir=owner, prefix=".review-") as temp, runtime_proof_scope():
            stage = Path(temp)
            pdf = stage / PAGE_ARTIFACTS["pdf"]
            runtime = verified_runtime_identity()
            formats = request["formats"]
            display_curves = {} if "source_data" in formats else None
            native = archive_render.render_archive_page(session, candidate.document, candidate.solved, candidate.selected, str(pdf),
                                     assets=candidate.verified_assets, display_curves=display_curves)
            native.pop("pdf")
            digest = file_sha256(pdf)
            evidence = (stage_page_source_data(stage / PAGE_ARTIFACTS["source_data"], session, candidate.document,
                        page_id, candidate.selected, digest, native, display_curves) if display_curves is not None else {})
            imports = {}
            for member, content in candidate.new_assets.items():
                sha = sha256(content).hexdigest()
                (stage / (sha + ".asset")).write_bytes(content)
                imports[member] = sha
            _archive_unchanged(session)
            # Compare a fresh observed identity from outside the render worker's proof.
            with runtime_proof_scope():
                if runtime != verified_runtime_identity():
                    raise AssemblyError("assembly_review_runtime_changed", "The native runtime changed while rendering. Review again.")
            document = candidate.document
            record = {"kind": "sciplot_private_archive_page_review", "nonce": uuid4().hex,
                      "project_file": str(session.path), "project_id": session.project_id,
                      "base_generation": session.opened_generation, "base_revision": edit["expected_revision"],
                      "page_id": page_id, "name": candidate.name, "revision": document["revision"], "document": document,
                      "page_sha256": sha256(encode_page(page_id, candidate.name, document)).hexdigest(),
                      "removed": sorted(candidate.removed), "asset_members": imports, "runtime": runtime,
                      "native_review": native, "formats": formats, "pdf_sha256": digest, "source_data": evidence}
            if candidate.forked_from is not None:
                record["forked_from"] = candidate.forked_from
            review_id = review_digest(record)
            atomic_write_json(stage / "review.json", record)
            target = owner / review_id
            stage.rename(target)  # A new random nonce derives this private identity; no user delivery is installed.
        summary = archive._summary(session, candidate.document, candidate.solved, status="reviewed", mismatches=[],
                                   page_id=page_id, name=candidate.name)
        return {**summary, "generation": session.opened_generation, "review_id": review_id,
                **({"forked_from": candidate.forked_from} if candidate.forked_from is not None else {}),
                "preview_pdf": str(target / pdf.name), "pdf_sha256": digest, "native_review": native,
                "formats": formats, "files": [PAGE_ARTIFACTS[fmt] for fmt in formats]}


def _known_save(session: Any, review_id: str) -> dict[str, Any] | None:
    command = ProjectCommands(session.store).query(archive.review_key(review_id))
    if command is None:
        return None
    proof = (command.get("result") or {}).get("review", {})
    if (command.get("phase") != "complete" or proof.get("review_id") != review_id
            or proof.get("project_file") != str(session.path) or proof.get("project_id") != session.project_id):
        raise AssemblyError("assembly_archive_save_unconfirmed", "The exact review cannot be confirmed in this project.")
    return _save_summary(proof, "already_saved", command["generation"])


def _save_summary(proof: dict[str, Any], status: str, generation: str) -> dict[str, Any]:
    return {"kind": "sciplot_archive_page_review_receipt", "version": 1, "status": status, "saved": True,
            "generation": generation, **proof}


def _scope(session: Any, record: dict[str, Any]) -> None:
    if record["project_file"] != str(session.path) or session.project_id != record["project_id"]:
        raise AssemblyError("project_file_identity_conflict", "Open the exact same project selected for this review.")


def _verify_artifacts(stage: Path, record: dict[str, Any], *, runtime: bool = True) -> None:
    if runtime and verified_runtime_identity() != record["runtime"]:
        raise AssemblyError("assembly_review_runtime_changed", "The native runtime no longer matches this review. Review the page again.")
    read_review_file(stage / PAGE_ARTIFACTS["pdf"], expected=record["pdf_sha256"])
    if "source_data" in record["formats"]:
        read_review_file(stage / PAGE_ARTIFACTS["source_data"], expected=record["source_data"]["source_data_sha256"])


def _save_page(session: Any, stage: Path, record: dict[str, Any], review_id: str) -> dict[str, Any]:
    if session.opened_generation != record["base_generation"]:
        raise AssemblyError("assembly_revision_conflict", "The archive changed after review. Nothing was saved.")
    _verify_artifacts(stage, record)
    files, members = archive._archive_page_inventory(session, record["project_id"])
    page_id, name, document = record["page_id"], record["name"], record["document"]
    current = load_pages(session, {page_id: members[page_id]} if page_id in members else {})
    before = current.get(page_id, (None, None, None))[1]
    if (before["revision"] if before is not None else None) != record["base_revision"]:
        raise AssemblyError("assembly_revision_conflict", "The selected page changed after review.")
    if (fork := record.get("forked_from")) is not None:
        original = files.get(members.get(fork["page_id"], ""), {})
        if original.get("sha256") != fork["page_sha256"]:
            raise AssemblyError("assembly_revision_conflict", "The original page changed after review. Nothing was saved.")
    if sha256(encode_page(page_id, name, document)).hexdigest() != record["page_sha256"]:
        raise AssemblyError("assembly_review_changed", "The prepared page differs from the reviewed document.")
    assets = {}
    for member, digest in record["asset_members"].items():
        if member != ASSET_PREFIX + digest:
            raise AssemblyError("assembly_review_changed", "A prepared original does not match its reviewed archive member.")
        assets[member] = read_review_file(stage / (digest + ".asset"), expected=digest, contents=True)
    _, mismatches = archive._selections(session, document["panels"])
    mismatches.extend(asset_issues(session.store, document["panels"], files, assets, generation=session.opened_generation))
    require_current(mismatches)
    _verify_artifacts(stage, record, runtime=False)
    _archive_unchanged(session)
    proof = _proof_receipt(record, review_id)
    generation = archive._write_layout(session, document, files, assets, set(record["removed"]),
                                       page_id=page_id, name=name, approval=proof)
    return _save_summary(proof, "saved", generation)


def _prior_delivery(stage: Path, record: dict[str, Any]) -> tuple[dict[str, Any], bool] | None:
    path = stage / "publication.json"
    if not path.exists() and not path.is_symlink():
        return None
    witness = read_record(path)
    names = {PAGE_ARTIFACTS[fmt] for fmt in record["formats"]}
    if (set(witness.get("files", {})) != names or witness.get("review_id") != stage.name
            or ("pdf" in record["formats"] and witness["files"][PAGE_ARTIFACTS["pdf"]] != record["pdf_sha256"])
            or ("source_data" in record["formats"] and witness["files"][PAGE_ARTIFACTS["source_data"]]
                != record["source_data"]["source_data_sha256"])):
        raise AssemblyError("assembly_review_changed", "The recorded delivery no longer matches this review.")
    output = Path(witness["out"])
    try:
        current = (directory_identity(output, error="Not the original review or delivery directory.") == witness["identity"] and installed_snapshot_matches(
            output, witness["files"], pending_candidate=Path(witness["candidate"])))
    except (OSError, ValueError):
        current = False
    return witness, current


def _deliver(session: Any, stage: Path, record: dict[str, Any], saved: dict[str, Any], out: str) -> dict[str, Any]:
    files, _ = archive._archive_page_inventory(session, record["project_id"])
    page = files.get(page_member(record["page_id"]))
    frozen = _proof_receipt(record, saved["review_id"])
    if any(saved.get(key) != value for key, value in frozen.items()):
        raise AssemblyError("assembly_review_changed", "The saved approval differs from this private review.")
    if page is None or page["sha256"] != record["page_sha256"]:
        raise AssemblyError("assembly_revision_conflict", "This reviewed page is no longer the current saved page.")
    _, mismatches = archive._selections(session, record["document"]["panels"])
    mismatches.extend(asset_issues(session.store, record["document"]["panels"], files, {}, generation=session.opened_generation))
    require_current(mismatches)
    _verify_artifacts(stage, record)

    def freeze(candidate: Path, destination: Path, members: dict[str, str], result: dict[str, Any]) -> None:
        atomic_write_json(stage / "publication.json", {"review_id": stage.name, "candidate": str(candidate), "out": str(destination),
                          "identity": directory_identity(candidate, error="Not the original review or delivery directory."), "files": members, "result": result})

    def validate() -> None:
        _archive_unchanged(session)
        # TIFF-only reads directly from the reviewed PDF; retain its original seal.
        if "pdf" not in record["formats"]:
            _verify_artifacts(stage, record, runtime=False)

    literal = Path(out).expanduser().absolute()
    if literal.is_symlink():
        raise AssemblyError("assembly_output_exists", "Choose a new folder for the selected page export.")
    destination = canonical_path(literal)
    if any(destination.is_relative_to(protected) or protected.is_relative_to(destination)
           for protected in (stage.parent, session.path)):
        raise AssemblyError("assembly_output_overlap", "Choose an output outside the project and private review.")
    previous = _prior_delivery(stage, record)
    if previous and previous[1]:
        if destination != Path(previous[0]["out"]):
            raise AssemblyError("assembly_review_already_published", "This review was already published. Use its existing exact delivery.")
        return previous[0]["result"]
    return publish_reviewed_page(str(destination), stage, record, validate=validate, freeze=freeze)


def _lookup(path: Path, project_id: str, review_id: str) -> dict[str, Any]:
    with project_file_read_session(path) as session:
        if session.project_id != project_id:
            raise AssemblyError("project_file_identity_conflict", "Open the exact same project selected for this review.")
        saved = _known_save(session, review_id)
        try:
            with held_review(review_id, allow_absent=True) as held:
                if held is not None:
                    stage, record = held
                    _scope(session, record)
                    previous = _prior_delivery(stage, record) if saved is not None else None
                    if previous and previous[1]:
                        return {**saved, "delivery": previous[0]["result"]}
                if saved is not None:
                    return saved
                return {"kind": "sciplot_archive_page_review_receipt", "status": "pending" if held else "missing",
                        "saved": False, "review_id": review_id}
        except AssemblyError:
            if saved is not None:
                return saved
            raise


def confirm_archive_page(request: dict[str, Any]) -> dict[str, Any]:
    mode, review_id = request["mode"], request["review_id"]
    path = Path(request["project_file"])
    if mode == "lookup":
        return _lookup(path, request["expected_project_id"], review_id)
    with held_review(review_id, allow_absent=mode == "apply") as held:
        with project_file_read_session(path) as session:
            if session.project_id != request["expected_project_id"]:
                raise AssemblyError("project_file_identity_conflict", "Open the exact same project selected for this review.")
            saved = _known_save(session, review_id)
            if held is not None:
                stage, record = held
                _scope(session, record)
            if mode == "cancel":
                shutil.rmtree(stage)
                return {"kind": "sciplot_archive_page_review_receipt", "status": "cancelled",
                        "saved": saved is not None, "review_id": review_id}
            if mode == "apply" and saved is not None:
                return saved  # Never turn a response retry into a new export.
            if held is None:
                raise AssemblyError("assembly_review_missing", "This private review expired or was discarded. Review the page again.")
            if mode == "apply":
                saved = _save_page(session, stage, record, review_id)
                for digest in record["asset_members"].values():
                    try:
                        (stage / (digest + ".asset")).unlink(missing_ok=True)
                    except OSError:
                        pass  # Expiry can clean the private copy; the archive is already saved.
            elif saved is None:
                raise AssemblyError("assembly_review_unapproved", "Explicitly apply the reviewed page before publishing it.")
        if "out" not in request:
            return saved
        try:
            with project_file_read_session(path) as session:
                _scope(session, record)
                delivery = _deliver(session, stage, record, saved, request["out"])
        except (OSError, ValueError, RuntimeError) as exc:
            return {**saved, "delivery_error": {"code": getattr(exc, "reason_code", "assembly_export_failed"),
                                                "message": str(exc)}}
        return {**saved, **({"status": "published"} if mode == "publish" else {}), "delivery": delivery}
