"""Review a private scientific source overlay; publish only its sealed writes."""
from contextlib import contextmanager
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
import json
import shutil
from tempfile import TemporaryDirectory
from typing import Any, Iterator
from uuid import uuid4

from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.native_process import runtime_proof_scope, verified_runtime_identity
from sciplot_core.panel_assembly.archive_review_storage import (
    expire_reviews, held_review, read_review_file, review_digest, review_root,
)
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_backends.managed import compiler_identity
from sciplot_core.project_commands import MembershipRead, PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.runtime import project_runtime

from .attachment_index import INDEX
from .attachment_sources import prepared_sources, record_sources
from .context import digest, repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_correction_inputs import ReplacementSource, verify_replacement_source
from .project_file_summary import project_file_read_session, saved_project_file_entries, saved_project_file_figure

_FAMILY = "correction-reviews"
_KIND = "sciplot_private_source_correction_review"
_PREFIX = "archive-reviewed-source:"
_ADAPTER = "project_file_shared_source_correction"
_APPEND_FAMILY = "series-reviews"
_APPEND_KIND = "sciplot_private_source_append_review"
_APPEND_PREFIX = "archive-reviewed-series:"
_APPEND_ADAPTER = "project_file_reviewed_source_append"


def replay_correction(session: ProjectFileSession, key: str, request: dict[str, Any], *,
                      append: bool = False) -> dict[str, Any] | None:
    saved = ProjectCommands(session.store).query(key)
    if saved is None:
        return None
    metadata = saved["metadata"]["request"]
    if metadata.get("adapter") != (_APPEND_ADAPTER if append else _ADAPTER) or metadata.get("request_sha256") != digest(request):
        raise EngineError("document_idempotency_conflict", "This correction key belongs to another exact request.")
    if saved["phase"] != "complete":
        raise EngineError("project_file_save_unconfirmed", "The archive does not contain a complete correction.")
    entries = saved_project_file_entries(session)
    for token in saved["result"]["modified"]:
        owner, _ = saved_project_file_figure(session, token["plot_id"], exact_plot_id=True, entries=entries)
        root = owner.attachment.root
        with owner.query_scope(root):
            document = owner.load_revision(root, token["revision"])["document"]
        if RevisionToken.of(document).to_payload() != token:
            raise EngineError("project_file_save_unconfirmed", "A corrected revision no longer matches its receipt.")
    result: dict[str, Any] = saved["result"]
    return {**result, "status": "already_saved", "generation": saved["generation"], "project_file": str(session.path)}


@contextmanager
def _held(review_id: str, *, append: bool) -> Iterator[tuple[Path, dict[str, Any]] | None]:
    try:
        with held_review(review_id, allow_absent=True, family=_APPEND_FAMILY if append else _FAMILY,
                         kind=_APPEND_KIND if append else _KIND) as item:
            yield item
    except AssemblyError as exc:
        code = exc.code.replace("assembly", "project_file_series" if append else "project_file_correction", 1)
        message = "This exact source review is busy, missing or altered." if append else "This exact correction review is busy, missing or altered. Inspect its saved status."
        raise EngineError(code, message) from exc


def _image(stage: Path, name: str, preview: dict[str, Any]) -> dict[str, str]:
    data = read_review_file(Path(preview["path"]), expected=preview["sha256"], contents=True)
    assert data is not None
    (stage / name).write_bytes(data)
    return {"file": name, "sha256": preview["sha256"], "mime_type": "image/png"}


def _show(stage: Path, record: dict[str, Any], *, status: str = "needs_review") -> dict[str, Any]:
    images = []
    for item in record["images"]:
        row = {key: value for key, value in item.items() if key not in {"before_preview", "preview"}}
        for side in ("before_preview", "preview"):
            selected = item[side]
            path = stage / selected["file"]
            read_review_file(path, expected=selected["sha256"])
            row[side] = {"path": str(path), "sha256": selected["sha256"], "mime_type": selected["mime_type"]}
        images.append(row)
    selection = {"selection": record["selection"], "saved": False} if "selection" in record else {}
    return {**record["common"], **selection, "status": status, "generation": record["generation"], "review_id": stage.name,
            "apply_request": {"mode": "approve", "expected_project_id": record["common"]["project_id"], "review_id": stage.name},
            "images": images}


def _put(stage: Path, data: bytes) -> str:
    sha = sha256(data).hexdigest()
    path = stage / sha
    if not path.exists():
        path.write_bytes(data)
    return sha


def _collect(session: ProjectFileSession, stage: Path, patches: list[Any], replacement: ReplacementSource,
             repository: Any, capabilities: Any, *, append: bool, backend: Any, decide: Any,
             apply_private: Any) -> dict[str, Any]:
    writes: dict[str, bytes | None] = {}
    reads: dict[str, str | None] = {}
    prefixes: set[str] = set()
    images, modified = [], []
    selection = {}
    sealed = {(str(replacement.literal), replacement.sha256): replacement.read_path}
    private_original = sealed if not append or replacement.archived else None
    store = session.store
    with project_runtime(store), repository_scope(repository, capabilities=capabilities):
        snapshot = store.snapshot()
        reads[INDEX] = snapshot["files"][INDEX]["sha256"]
        for index, (discovered, before, patch, _usage) in enumerate(patches, 1):
            owner = repository.select(discovered.attachment)
            root = owner.attachment.root
            with owner.prepare_existing_member(snapshot) as batch, owner.backend_scope():
                after = apply_private(owner, before, patch, backend=backend, decide=decide, sealed=private_original, prepared_write=True)
                tx = owner.read(transaction_path(root, patch["idempotency_key"]))
                review = tx["review"]
                if append:
                    change, = tx["diff"]
                    if change["property"] != "source.append" or len(patches) != 1:
                        raise EngineError("project_file_series_review_changed", "Review one exact append to one saved figure.")
                    selection = change["after"]
                if (review["scientific_audit"]["status"] != "passed"
                        or review.get("before_native", {}).get("scientific_audit") != "passed"
                        or review["compiler_identity"] != compiler_identity()):
                    raise EngineError("project_file_correction_review_changed", "Every correction must have an exact native review.")
                image = {"plot_id": before["plot_id"], "before_revision": RevisionToken.of(before).to_payload(),
                         "after_revision": RevisionToken.of(after).to_payload(), "scientific_audit": "passed",
                         "native_state_hash": review["native_state_hash"], "ir_hash": tx["binding"]["ir_hash"],
                         "before_native": review["before_native"], "clipped_geometry": review["clipped_geometry"],
                         "before_preview": _image(stage, f"{index}-before.png", review["before_preview"]),
                         "preview": _image(stage, f"{index}-after.png", review["preview"])}
                images.append(image)
                modified.append(image["after_revision"])
                if writes.keys() & batch.writes.keys() or any(name in reads and reads[name] != sha for name, sha in batch.reads.items()):
                    raise EngineError("project_file_correction_conflict", "The reviewed figures do not occupy one exact archive generation.")
                writes.update(batch.writes)
                reads.update(batch.reads)
                prefixes.update(batch.directories)
        declarations = [source for name, data in writes.items() if data is not None
                        for source in record_sources(name, json.loads(data))]
        incoming = [{**source, "actual": str(replacement.read_path), "captured": None} for source in declarations
                    if private_original is not None and (source["path"], source["sha256"]) in private_original]
        with owner.backend_scope(), owner._source.get().declaration_scope(incoming):
            sources = prepared_sources(store, declarations, snapshot=snapshot)
        memberships = [MembershipRead.capture(snapshot["files"], prefix).to_payload() for prefix in sorted(prefixes)]
    return {"writes": {name: None if data is None else _put(stage, data) for name, data in writes.items()},
            "reads": reads, "memberships": memberships, "images": images, "modified": modified,
            **({"selection": selection} if append else {}), "sources": [{**source.descriptor(), "file": _put(stage, source.data)} for source in sources]}


def stage_correction_review(session: ProjectFileSession, request: dict[str, Any], common: dict[str, Any],
                            patches: list[Any], replacement: ReplacementSource, repository: Any, capabilities: Any, *,
                            append: bool = False, **execute: Any) -> dict[str, Any]:
    """Only this short-lived private receipt survives the unapproved operation."""
    cache = review_root(create=True, family=_APPEND_FAMILY if append else _FAMILY)
    expire_reviews(cache)
    with TemporaryDirectory(dir=cache, prefix=".review-") as folder, runtime_proof_scope():
        stage = Path(folder)
        runtime = verified_runtime_identity()
        prepared = _collect(session, stage, patches, replacement, repository, capabilities, append=append, **execute)
        if not session.matches_path(session.path, exact=True):
            raise EngineError("project_file_generation_conflict", "The project changed while preparing its source correction.")
        with runtime_proof_scope():
            if runtime != verified_runtime_identity():
                raise EngineError("project_file_correction_runtime_changed", "The native renderer changed during review.")
        record = {"kind": _APPEND_KIND if append else _KIND, "nonce": uuid4().hex, "generation": session.opened_generation,
                  "base_sha256": session.opened_sha256, "runtime": runtime, "request": request,
                  "common": common, **prepared}
        review_id = review_digest(record)
        atomic_write_json(stage / "review.json", record)
        target = cache / review_id
        stage.rename(target)
    return _show(target, record)


def _exact(session: ProjectFileSession, record: dict[str, Any]) -> None:
    if (record["generation"] != session.opened_generation or record["base_sha256"] != session.opened_sha256
            or not session.matches_path(session.path, exact=True)):
        raise EngineError("project_file_generation_conflict", "The project changed after its source change was reviewed.")


def _payload(stage: Path, file: str) -> bytes:
    payload = read_review_file(stage / file, expected=file, contents=True)
    assert payload is not None
    return payload


def _publish(session: ProjectFileSession, stage: Path, record: dict[str, Any], request: dict[str, Any], *,
             append: bool, verify_source: Callable[[ProjectFileSession, dict[str, Any], str], None]) -> dict[str, Any]:
    with runtime_proof_scope():
        if verified_runtime_identity() != record["runtime"]:
            raise EngineError("project_file_correction_runtime_changed", "The native renderer changed since this review.")
    _show(stage, record)  # Confirm the requested images still have their original bytes.
    writes = {name: None if sha is None else _payload(stage, sha) for name, sha in record["writes"].items()}
    sources = [PreparedSource(row["source_id"], row["locator"], row["version"], _payload(stage, row["file"]),
                              tuple(row["aliases"]), row["mode"]) for row in record["sources"]]
    result = {**record["common"], "review_id": stage.name, "modified": record["modified"]}
    if append:
        token, = record["modified"]
        result.update({key: token[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")})
        result.update(revision_token=token, selection=record["selection"], saved=True)
        verify_source(session, record["request"], record["common"]["source_sha256"])
    else:
        result["page_bindings"] = [{**page, "status": "historical" if page["binding"]["plot_id"] in
                                   {token["plot_id"] for token in record["modified"]} else page["status"]}
                                   for page in record["common"]["page_bindings"]]
        verify_source(session, record["request"], record["common"]["replacement_sha256"])
    mutation = PreparedMutation.from_values(writes, result, prepared_sources=sources)
    saved = publish_correction(session, (_APPEND_PREFIX if append else _PREFIX) + stage.name, request, mutation,
                               generation=session.opened_generation, reads=record["reads"], append=append,
                               memberships=tuple(MembershipRead(**value) for value in record["memberships"]))
    shutil.rmtree(stage, ignore_errors=True)
    return {**saved, "saved": True}


def publish_correction(session: ProjectFileSession, key: str, request: dict[str, Any], mutation: PreparedMutation, *,
                       generation: str, reads: dict[str, str | None],
                       memberships: tuple[MembershipRead, ...] = (), append: bool = False) -> dict[str, Any]:
    command = ProjectCommand.create("semantic_record", key, project_id=session.project_id,
        expected_generation=generation, read_set=reads, write_set=sorted(mutation.writes),
        request={"adapter": _APPEND_ADAPTER if append else _ADAPTER, "prepared_digest": mutation.prepared_digest, "request_sha256": digest(request)},
        read_memberships=memberships)
    try:
        receipt = ProjectCommands(session.store).publish_prepared(command, mutation)
        if receipt["phase"] != "complete":
            raise EngineError("project_file_save_unconfirmed", "The private correction did not publish its exact receipt.")
        session.save(expected_generation=receipt["generation"])
    except ProjectFileSaveUnconfirmed as exc:
        repair = {"action": "lookup", "review_id": request["review_id"]} if "review_id" in request else {}
        raise EngineError("project_file_save_unconfirmed", "Use the same correction to read its exact saved receipt.",
                          **repair) from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise EngineError("project_file_save_conflict", "The project changed; none of these candidates replaced it.") from exc
    return {**mutation.result, "status": "saved", "generation": receipt["generation"]}


def use_correction_review(path: Path, request: dict[str, Any], *, append: bool = False,
                          verify_source: Callable[[ProjectFileSession, dict[str, Any], str], None] = verify_replacement_source
                          ) -> dict[str, Any]:
    mode, review_id = request["mode"], request["review_id"]
    with project_file_read_session(path) as session:
        if session.project_id != request["expected_project_id"]:
            raise EngineError("project_file_identity_conflict", "Open the same project chosen for this source review.")
        applied = {**request, "mode": "approve"}
        with session.store._validation_window():
            saved = replay_correction(session, (_APPEND_PREFIX if append else _PREFIX) + review_id, applied, append=append)
        if saved is not None:
            if append:
                saved["next_step"]["arguments"]["target"] = str(session.path)
            return {**saved, "saved": True}
        with _held(review_id, append=append) as item:
            if item is None:
                if mode == "lookup":
                    return {"status": "missing", "review_id": review_id, "saved": False}
                if append:
                    raise EngineError("project_file_series_review_missing",
                                      "Review this exact addition again; its private review expired or was discarded.",
                                      action="review_again")
                raise EngineError("project_file_correction_review_missing", "Prepare the exact correction again; this review expired or was discarded.")
            stage, record = item
            if record["common"]["project_file"] != str(session.path) or record["common"]["project_id"] != session.project_id:
                raise EngineError("project_file_identity_conflict", "Open the exact project selected for this source review.")
            if mode == "cancel":
                shutil.rmtree(stage)
                return {"status": "cancelled", "review_id": review_id, "saved": False}
            if mode == "lookup":
                return {"status": "pending", "review_id": review_id, "saved": False}
            _exact(session, record)
            if mode == "review_preview":
                return _show(stage, record)
            return _publish(session, stage, record, applied, append=append, verify_source=verify_source)
