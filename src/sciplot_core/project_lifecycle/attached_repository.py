"""The semantic logical repository on the existing complete-generation byte owner."""
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from fnmatch import fnmatch
import hashlib
import json
from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_io import atomic_write_json, read_json_object
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.writer_lease import exclusive_directory_lease
from sciplot_core.foundation.source_locations import source_location_scope
from sciplot_core.project_commands import MembershipRead, ProjectCommand, ProjectCommands, PreparedMutation, SourceAdoption
from sciplot_core.project_store.member_observation import ObservedMember
from .attachment_index import Attachment, INDEX, OWNER, encode, owner_marker, read_index, register_entry
from .attachment_projection import derived_relative, metadata_view
from .attachment_sources import AttachmentSourceResolver, prepared_sources, record_sources
from .errors import EngineError
from .journal_identity import saved_command
from .repository import FileProjectRepository
from .prepared_admission import PreparedReads, prepared_batch


@dataclass
class _Batch:
    snapshot: dict[str, Any]
    writes: dict[str, bytes | None] = field(default_factory=dict)
    reads: dict[str, str | None] = field(default_factory=dict)
    directories: set[str] = field(default_factory=set)
    prepared: PreparedReads | None = None

    def names(self) -> set[str]:
        return (set(self.snapshot["files"]) | {name for name, data in self.writes.items() if data is not None}) - {
            name for name, data in self.writes.items() if data is None}


class AttachedProjectRepository(FileProjectRepository):
    """Reuse every semantic validation; replace bytes and coherent publication only."""
    def __init__(self, attachment: Attachment, *, new_sources: tuple[dict[str, Any], ...] = (),
                 logical_members: bool = False) -> None:
        super().__init__()
        self.attachment, self._new_sources = attachment, new_sources
        self._logical_members = logical_members
        self._batch: ContextVar[_Batch | None] = ContextVar("sciplot_attached_semantic_batch", default=None)
        self._source: ContextVar[AttachmentSourceResolver | None] = ContextVar("sciplot_attached_source_scope", default=None)

    def _cache_path(self, path: Path) -> Path | None:
        if path == self.attachment.cache or path.is_relative_to(self.attachment.cache):
            return path
        output = self.attachment.output
        if output is not None:
            original = Path(self.attachment.entry["managed_output"])
            for root in (original, output):
                if path == root or path.is_relative_to(root):
                    return output / path.relative_to(root)
        relative = self.attachment.relative(path)
        return self.attachment.cache / "state" / relative if relative is not None and derived_relative(relative) else None

    def runtime_path(self, path: Path) -> Path:
        return self._cache_path(path) or path

    def invocation_scope(self) -> AbstractContextManager[Any]:
        from sciplot_core.project_store.source_resolver import attachment_originals

        return attachment_originals(self.attachment.store.root, self.attachment.entry.get("original_source_bindings", []))

    @contextmanager
    def backend_scope(self, generation: str | None = None) -> Iterator[None]:
        current = self._source.get()
        if current is not None and (generation is None or generation == current.generation):
            with self.invocation_scope():
                yield
            return
        resolver = AttachmentSourceResolver(self.attachment.store, self._new_sources, generation=generation)
        token = self._source.set(resolver)
        try:
            with source_location_scope(resolver), self.invocation_scope():
                yield
        finally:
            self._source.reset(token)

    @contextmanager
    def lease(self, root: Path) -> Iterator[None]:
        if self.attachment.relative(root) != Path("."):
            raise EngineError("semantic_attachment_path_invalid", "The aggregate lease requires its exact attached namespace.")
        lock = self.attachment.store.root / ".sciplot_store" / "semantic-locks" / self.attachment.entry["id"]
        lock.mkdir(parents=True, exist_ok=True, mode=0o700)
        with exclusive_directory_lease(lock) as held:
            with self.backend_scope():
                self._materialize_history()
                yield
            held.verify()

    def validation_root(self, root: Path) -> Path:
        return self.attachment.origin

    def runtime_envelope(self, root: Path, envelope: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = metadata_view(envelope, self.attachment)
        return result

    def load_revision(self, root: Path, revision: int) -> dict[str, Any]:
        with self.attachment.store._validation_window():
            envelope = self._load_revision_envelope(root, revision)
            result = self.runtime_envelope(root, envelope)
            if self.has_head(root) and self._head_envelope(root)["document"]["revision"] != revision:
                from .attachment_versions import introduced_generation

                logical = self.attachment.logical(root / "revisions" / f"{revision:08d}.json")
                result["binding"]["_semantic_project_generation"] = introduced_generation(self.attachment.store, logical)
            return result

    def _head_envelope(self, root: Path) -> dict[str, Any]:
        with self.attachment.store._validation_window():
            return super()._head_envelope(root)

    def active(self, root: Path) -> dict[str, Any] | None:
        with self.attachment.store._validation_window():
            return super().active(root)

    def persist(self, root: Path, transaction: dict[str, Any]) -> None:
        # Identity reads and in-memory overlays form one metadata transaction.
        # storage_batch closes its proof before actual source capture/publication.
        with self.storage_batch(root, _metadata_only=True):
            super().persist(root, transaction)

    def _materialize_history(self) -> None:
        from sciplot_core.project_store.io import install
        import os

        for relative, logical in self.attachment.entry.get("archived_derivatives", {}).items():
            target = self.attachment.cache / "state" / relative
            if target.exists():
                continue
            data = self.attachment.store.read_bytes(logical)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                install(descriptor, target.name, data, exclusive=True)
            except FileExistsError:
                pass
            finally:
                os.close(descriptor)

    def storage_binding(self, root: Path, binding: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = metadata_view(binding, self.attachment, storing=True, binding=True)
        return result

    @contextmanager
    def storage_batch(self, root: Path, *, _metadata_only: bool = False) -> Iterator[None]:
        if self._batch.get() is not None:
            with self.attachment.store._validation_window() if _metadata_only else nullcontext():
                yield
            return
        prepared = prepared_batch(self.attachment.store)
        token = None
        try:
            with self.attachment.store._validation_window() if _metadata_only else nullcontext():
                batch = (_Batch(prepared[0], prepared=prepared[1]) if prepared is not None
                         else _Batch(self.attachment.store.snapshot()))
                token = self._batch.set(batch)
                with self.invocation_scope():
                    yield
            with self.invocation_scope():
                self._flush(batch)
        finally:
            if token is not None:
                self._batch.reset(token)

    @contextmanager
    def _prepare_member(self, snapshot: dict[str, Any], *, existing: bool) -> Iterator[_Batch]:
        head = self.attachment.logical(self.attachment.root / "head.json")
        if self._batch.get() is not None or (head in snapshot["files"]) != existing:
            code = "semantic_attachment_group_not_existing" if existing else "semantic_attachment_group_not_new"
            raise EngineError(code, "A grouped attachment must match its expected committed baseline.")
        batch = _Batch(snapshot)
        token = self._batch.set(batch)
        try:
            yield batch
        finally:
            self._batch.reset(token)

    @contextmanager
    def prepare_new_member(self, snapshot: dict[str, Any]) -> Iterator[dict[str, bytes | None]]:
        """Collect the new head's normal canonical writes for the group owner."""
        with self._prepare_member(snapshot, existing=False) as batch:
            yield batch.writes

    def prepare_existing_member(self, snapshot: dict[str, Any]) -> AbstractContextManager[_Batch]:
        """Capture existing canonical writes and reads without publishing a partial group."""
        return self._prepare_member(snapshot, existing=True)

    def _flush(self, batch: _Batch) -> None:
        if not batch.writes:
            return
        with self.attachment.store._validation_window():
            index = read_index(self.attachment.store, batch.snapshot)
            identity = self.attachment.entry["id"]
            existing = identity in index["attachments"]
            register_entry(index, self.attachment)
            if not existing:
                batch.writes[INDEX] = encode(index)
                batch.reads[INDEX] = batch.snapshot["files"].get(INDEX, {}).get("sha256")
            marker = self.attachment.entry["namespace"] + "/" + OWNER
            if marker not in batch.snapshot["files"]:
                batch.writes[marker] = owner_marker(self.attachment, batch.snapshot["project_id"])
                batch.reads[marker] = None
            writes = {name: data for name, data in batch.writes.items()
                      if data is None or hashlib.sha256(data).hexdigest() != batch.snapshot["files"].get(name, {}).get("sha256")}
            if not writes:
                return
            for name in writes:
                batch.reads.setdefault(name, batch.snapshot["files"].get(name, {}).get("sha256"))
            sources = []
            for logical, payload in writes.items():
                if payload is not None:
                    try:
                        sources.extend(record_sources(logical, json.loads(payload)))
                    except (UnicodeError, ValueError):
                        pass  # Immutable binary/native resources are not source declarations.
            resolver = self._source.get()
            bound = {(source["path"], source["sha256"]) for source in sources}
            incoming = [item for item in resolver.pending if item.get("logical") in batch.snapshot["files"]
                        and (item["path"], item["sha256"]) in bound
                        and batch.snapshot["files"][item["logical"]]["sha256"] != item["sha256"]] if resolver else []
            source_snapshot = self.attachment.store.snapshot()
        captured = prepared_sources(self.attachment.store, sources,
                                   force=frozenset((item["path"], item["sha256"]) for item in incoming), snapshot=source_snapshot)
        observations = {}
        for item in incoming:
            logical = item["logical"]
            source = next(source for source in captured if source.locator == item["path"] and source.version == item["sha256"])
            before = batch.snapshot["files"][logical]["sha256"]
            batch.reads[logical] = before
            observations[logical] = SourceAdoption(logical, source.source_id, before, item["sha256"])
        if batch.prepared is not None:
            for name, expected in batch.prepared.files:
                if name in batch.reads and batch.reads[name] != expected:
                    raise EngineError("prepared_project_changed", "Semantic adoption differs from its prepared publication reads.")
                batch.reads[name] = expected
        mutation = PreparedMutation.from_values(writes, {"attachment_id": identity, "resources": sorted(writes)}, prepared_sources=captured)
        memberships: dict[str, MembershipRead] = {}
        inherited = batch.prepared.memberships if batch.prepared is not None else ()
        observed = (MembershipRead.capture(batch.snapshot["files"], prefix) for prefix in sorted(batch.directories))
        for guard in (*inherited, *observed):
            if guard.prefix in memberships and memberships[guard.prefix] != guard:
                raise EngineError("prepared_project_changed", "A directory observation differs from its prepared membership.")
            memberships[guard.prefix] = guard
        guards = tuple(memberships[prefix] for prefix in sorted(memberships))
        identity_inputs = {"prepared": mutation.prepared_digest, "generation": batch.snapshot["generation"], "reads": batch.reads}
        if guards:
            identity_inputs["memberships"] = [guard.to_payload() for guard in guards]
        publication = canonical_json_sha256(identity_inputs, allow_nan=False)
        key = "semantic:" + identity + ":" + publication[:32]
        command = ProjectCommand.create("semantic_record", key, project_id=batch.snapshot["project_id"],
            expected_generation=batch.snapshot["generation"], read_set=batch.reads,
            write_set=sorted(writes), request={"prepared_digest": mutation.prepared_digest, "attachment_id": identity},
            source_adoptions=tuple(observations.values()),
            read_memberships=guards,
            source_trees=(batch.prepared.source,) if batch.prepared is not None else ())
        if batch.prepared is not None:
            admitted = self.attachment.store.reserve(command.key, command.command_digest,
                expected_generation=command.expected_generation, read_set=dict(command.read_set),
                write_set=command.write_set, metadata=command.to_payload())
            if admitted.get('source_tree_origins', {}).get(batch.prepared.source.locator) != batch.prepared.source_origin:
                raise EngineError('source_changed', 'The prepared source changed before its exact Core admission.')
        # All payload/source bytes above are frozen; this closure has no native
        # callback. Writes and source fences expire its checked history.
        with self.attachment.store._validation_window():
            ProjectCommands(self.attachment.store).publish_prepared(command, mutation)
            if resolver is not None:
                resolver.refresh()

    def _member(self, logical: str) -> ObservedMember:
        batch = self._batch.get()
        if batch is not None:
            if logical in batch.writes:
                data = batch.writes[logical]
                member = ObservedMember("file", data) if data is not None else ObservedMember("missing")
            else:
                member = self.attachment.store.observe_members((logical,), generation=batch.snapshot["generation"],
                                                               projection=False).members[logical]
            if member.kind != "file":
                member = ObservedMember("directory" if any(name.startswith(logical + "/") for name in batch.names()) else "missing")
            if logical not in batch.snapshot["files"] and (member.kind == "directory"
                    or any(name.startswith(logical + "/") for name in batch.snapshot["files"])):
                batch.directories.add(logical)
            else:
                batch.reads.setdefault(logical, batch.snapshot["files"].get(logical, {}).get("sha256"))
            return member
        return self.attachment.store.observe_members((logical,), projection=not self._logical_members).members[logical]

    def _bytes(self, path: Path) -> bytes:
        member = self._member(self.attachment.logical(path))
        if member.data is None:
            raise FileNotFoundError(path)
        return member.data

    def content_snapshot(self, path: Path) -> dict[str, Any]:
        data = self._bytes(path)
        return {"bytes": data, "sha256": hashlib.sha256(data).hexdigest(), "identity": {"size": len(data)}}

    def publish_content(self, path: Path, payload: bytes, verify_existing: Callable[[], None]) -> None:
        if self.exists(path):
            verify_existing()
            if self._bytes(path) != payload:
                raise EngineError("document_content_corrupt", "An immutable scientific content blob already has different bytes.")
            return
        with self.storage_batch(self.attachment.root):
            batch = self._batch.get()
            assert batch is not None
            logical = self.attachment.logical(path)
            batch.reads.setdefault(logical, None)
            batch.writes[logical] = payload

    def _archived_initial_export(self, path: Path) -> str | None:
        relative = self.attachment.relative(path)
        if relative == Path("export-cache.json"):
            archived: str | None = self.attachment.entry.get("archived_derivatives", {}).get("export-cache.json")
            return archived
        return None

    def exists(self, path: Path) -> bool:
        cache = self._cache_path(path)
        if cache is not None:
            archived = self._archived_initial_export(path)
            return cache.exists() or (archived is not None and self._member(archived).kind == "file")
        relative = self.attachment.relative(path)
        if relative is None:
            raise EngineError("semantic_attachment_path_invalid", "Attached semantic IO cannot escape its registered namespace.")
        if not relative.parts:
            return self._member(INDEX).kind == "file"
        return self._member(self.attachment.logical(path)).kind != "missing"

    def read(self, path: Path) -> dict[str, Any]:
        cache = self._cache_path(path)
        if cache is not None:
            payload = read_json_object(cache)
            if payload is None and not cache.exists():
                archived = self._archived_initial_export(path)
                member = self._member(archived) if archived is not None else None
                if member is not None and member.data is not None:
                    payload = json.loads(member.data)
            if payload is None:
                raise EngineError("document_state_missing", "The disposable semantic cache is absent.", evidence=str(cache))
            result: dict[str, Any] = metadata_view(payload, self.attachment)
            return result
        try:
            value = json.loads(self._bytes(path))
        except (OSError, ValueError) as exc:
            raise EngineError("document_state_missing", "Required attached semantic state is absent or invalid.", evidence=str(path)) from exc
        if not isinstance(value, dict):
            raise EngineError("document_state_invalid", "Attached semantic JSON must be an object.")
        if path.name == "transaction.json":
            saved_command(value)
        relative = self.attachment.relative(path)
        if relative is not None and (relative.parts[0] == "revisions" or relative.as_posix() == "head.json"):
            return value  # Original envelope digest is checked before runtime projection.
        projected: dict[str, Any] = metadata_view(value, self.attachment)
        return projected

    def write(self, path: Path, payload: dict[str, Any]) -> None:
        cache = self._cache_path(path)
        if cache is not None:
            atomic_write_json(cache, metadata_view(payload, self.attachment, storing=True))
            return
        value = metadata_view(payload, self.attachment, storing=True)
        with self.storage_batch(self.attachment.root):
            batch = self._batch.get()
            assert batch is not None
            logical = self.attachment.logical(path)
            batch.reads.setdefault(logical, batch.snapshot["files"].get(logical, {}).get("sha256"))
            batch.writes[logical] = encode(value)

    def json_members(self, directory: Path, pattern: str) -> list[Path]:
        cache = self._cache_path(directory)
        if cache is not None:
            return sorted(cache.glob(pattern))
        relative = self.attachment.relative(directory)
        if relative is None:
            raise EngineError("semantic_attachment_path_invalid", "Only registered semantic members may be listed.")
        prefix = self.attachment.entry["namespace"] + "/" + relative.as_posix().rstrip(".").rstrip("/")
        prefix = prefix.rstrip("/") + "/"
        batch = self._batch.get()
        store = self.attachment.store
        if batch is not None:
            batch.directories.add(prefix.rstrip("/"))
            names = batch.names()
        else:
            names = set((store.observe_members(projection=False).selected if self._logical_members else store.snapshot())["files"])
        return sorted(self.attachment.root / Path(name).relative_to(self.attachment.entry["namespace"])
                      for name in names if name.startswith(prefix) and "/" not in name[len(prefix):]
                      and fnmatch(name[len(prefix):], pattern))

    def prepare_namespace(self, root: Path) -> None:
        if self.attachment.relative(root) is None:
            raise EngineError("semantic_attachment_path_invalid", "A namespace must belong to this attachment.")

    def create_namespace(self, root: Path) -> None:
        self.prepare_namespace(root)

    def require_empty_output(self, output: Path) -> None:
        if not (output.is_relative_to(self.attachment.store.root) or output.is_relative_to(self.attachment.cache)):
            raise EngineError("managed_output_conflict", "Attached derived output requires an explicit project-owned location.")
        if output.exists() and any(output.iterdir()):
            raise EngineError("managed_output_conflict", "The selected derived output already contains files.")
