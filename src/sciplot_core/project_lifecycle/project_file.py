"""Internal Card 20 adapter for one regular .sciplot file.

The ZIP64 envelope is exactly the existing portable Store bundle. A local
session owns its private, disposable Store; the document changes only on
explicit save. Kernel leases coordinate cooperating local writers, not cloud
replicas or an outside process racing the final check and rename.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory, mkstemp
from typing import IO, Any, BinaryIO
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.foundation.writer_lease import DirectoryWriterLease, WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.project_store.errors import ProjectConflict, ProjectRecoveryRequired, ProjectStoreError
from sciplot_core.project_store.io import STORE, directory, parts
from sciplot_core.project_store.portable import exporting_bundle, import_captured_bundle
from sciplot_core.project_store.repository import FileProjectStore

from .project_file_metadata import (
    _FileVersion, _ObjectInstance, _copy_hash, _fingerprint, _identity, _object_instance, _origin_absent, _path, _preserve_finder_tags, _preserve_permissions,
    _regular_file, _review_object,
)

_HEADER = "bundle.json"


@dataclass(frozen=True)
class ProjectFileSave:
    project_id: str
    generation: str
    sha256: str


class ProjectFileSaveUnconfirmed(ProjectRecoveryRequired):
    """Publication may be visible, but the saved document was not acknowledged."""

    def __init__(self, receipt: ProjectFileSave) -> None:
        self.receipt = receipt
        super().__init__("Project file publication is unconfirmed; check this exact candidate before retrying.")


@dataclass(frozen=True)
class _Manifest:
    project_id: str
    generation: str
    members: dict[str, tuple[str, int]]


def _manifest(raw: bytes) -> tuple[_Manifest, dict[str, Any]]:
    value = json.loads(raw)
    if (not isinstance(value, dict) or value.get("kind") != "sciplot_project_bundle"
            or type(value.get("version")) is not int or value["version"] != 1
            or not isinstance(value.get("project_id"), str) or not isinstance(value.get("generation"), str)
            or not isinstance(value.get("location_ids"), list)
            or not isinstance(value.get("location_members", {}), dict)
            or not isinstance(value.get("members"), dict) or "head.json" not in value["members"]):
        raise ProjectStoreError("Invalid .sciplot bundle manifest.")
    for paths in value.get("location_members", {}).values():
        if paths is not None and (not isinstance(paths, list) or not all(isinstance(p, str) for p in paths)):
            raise ProjectStoreError("Invalid .sciplot resource inventory.")
    members: dict[str, tuple[str, int]] = {}
    for name, entry in value["members"].items():
        parts(name)
        if ("\x00" in name or not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
                or type(entry.get("size")) is not int or entry["size"] < 0
                or type(entry.get("mode")) is not int or not 0 <= entry["mode"] <= 0o777):
            raise ProjectStoreError("Invalid .sciplot member inventory.")
        members[f"store/{name}"] = (entry["sha256"], entry["size"])
    return _Manifest(value["project_id"], value["generation"], members), value


def _extract_member(member: IO[bytes], store: int, name: str, entry: dict[str, Any]) -> str:
    # Extraction writes only the temporary open session, not the saved archive.
    if entry.keys() != {"sha256", "size", "mode"}:
        raise ProjectConflict("Portable project bytes differ from their complete bundle inventory.")
    components = parts(name)
    with directory(store, components[:-1], create=True) as parent:
        fd = os.open(components[-1], os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                     entry["mode"], dir_fd=parent)
        with os.fdopen(fd, "wb") as output:
            actual = _copy_hash(member, output)
            os.fchmod(output.fileno(), entry["mode"])
            output.flush()
            if os.fstat(output.fileno()).st_size != entry["size"]:
                raise ProjectStoreError("A .sciplot member has an incorrect size.")
    return actual


def _read_archive(
    stream: BinaryIO, *, extract: int | None = None, expected_header: bytes | None = None
) -> tuple[_Manifest, dict[str, Any]]:
    try:
        with ZipFile(stream) as archive:
            infos = {info.filename: info for info in archive.infolist()}
            if (len(infos) != len(archive.infolist()) or _HEADER not in infos
                    or any(info.orig_filename != info.filename
                           or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                           for info in infos.values())):
                raise ProjectStoreError("Invalid or duplicate .sciplot archive members.")
            raw = archive.read(_HEADER)
            if expected_header is not None and raw != expected_header:
                raise ProjectConflict("The .sciplot candidate manifest differs from the exported Store bundle.")
            manifest, header = _manifest(raw)
            if infos.keys() != manifest.members.keys() | {_HEADER}:
                raise ProjectStoreError("The .sciplot archive does not match its manifest inventory.")
            for name, (sha, size) in manifest.members.items():
                if infos[name].file_size != size:
                    raise ProjectStoreError("A .sciplot member has an incorrect size.")
                with archive.open(infos[name]) as member:
                    if extract is None:
                        actual = _copy_hash(member)
                    else:
                        relative = name.removeprefix("store/")
                        actual = _extract_member(member, extract, relative, header["members"][relative])
                if actual != sha:
                    raise ProjectStoreError("A .sciplot member differs from its manifest hash.")
            return manifest, header
    except (BadZipFile, UnicodeError, json.JSONDecodeError, NotImplementedError, EOFError,
            FileExistsError, NotADirectoryError) as exc:
        raise ProjectStoreError("Invalid or incomplete .sciplot archive.") from exc


def project_file_has_member_hash(path: Path, sha256: str | None, *, max_manifest_bytes: int) -> bool:
    """Use the manifest as a discovery hint; only a verified session proves a match."""
    try:
        with _regular_file(_path(path)) as stream, ZipFile(stream) as archive:
            if archive.getinfo(_HEADER).file_size > max_manifest_bytes:
                raise ProjectStoreError("The .sciplot manifest exceeds the saved-work read budget.")
            manifest, _ = _manifest(archive.read(_HEADER))
            return sha256 is None or any(sha256 == member_sha for member_sha, _ in manifest.members.values())
    except (BadZipFile, KeyError, UnicodeError, json.JSONDecodeError, NotImplementedError, EOFError) as exc:
        raise ProjectStoreError("Invalid or incomplete .sciplot archive.") from exc


@contextmanager
def _locked_archive_file(fd: int, name: str) -> Iterator[BinaryIO]:
    with _regular_file(name, dir_fd=fd) as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WriterLeaseBusy("Another writer owns this .sciplot file's save lease.") from exc
        yield stream


def _current(stream: BinaryIO, fd: int, name: str) -> _FileVersion:
    version = _fingerprint(stream)
    if version.identity != _identity(os.stat(name, dir_fd=fd, follow_symlinks=False)):
        raise ProjectConflict("The .sciplot path changed while it was being checked.")
    return version


@dataclass(frozen=True)
class _Candidate:
    receipt: ProjectFileSave
    version: _FileVersion


@contextmanager
def _candidate(
    store: FileProjectStore, path: Path, generation: str, *, project_id: str | None = None
) -> Iterator[tuple[Path, _Candidate]]:
    store._require_working_store()
    fd, name = mkstemp(prefix=".sciplot-save-", dir=path.parent)
    stage = Path(name)
    try:
        with os.fdopen(fd, "w+b") as output:
            with ZipFile(output, "w", compression=ZIP_DEFLATED, allowZip64=True) as archive:
                def member(relative: str, mode: int, size: int) -> BinaryIO:
                    info = ZipInfo("store/" + relative)
                    info.compress_type = ZIP_DEFLATED
                    info.external_attr = (stat.S_IFREG | mode) << 16
                    info.file_size = size
                    return archive.open(info, "w")

                with exporting_bundle(store, member) as raw:
                    manifest, _ = _manifest(raw)
                    if manifest.generation != generation or project_id not in (None, manifest.project_id):
                        raise ProjectConflict("The captured Store does not match the accepted project and generation.")
                    archive.writestr(_HEADER, raw)
            output.flush()
            _read_archive(output, expected_header=raw)
            os.fsync(output.fileno())
            version = _fingerprint(output)
            yield stage, _Candidate(ProjectFileSave(manifest.project_id, generation, version.sha256), version)
    finally:
        stage.unlink(missing_ok=True)


def _publish(path: Path, stage: Path, candidate: _Candidate, baseline: _FileVersion | None, *,
             before_replace: Callable[[], None] | None = None) -> _FileVersion:
    # Share the parent only with new archive writers. An older version using
    # the exclusive parent flock still cannot enter this publication window.
    with closing(DirectoryWriterLease(path.parent, shared=True)) as lease, ExitStack() as held:
        fd = lease.fd
        if baseline is None:
            try:
                os.stat(path.name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError(path)
        else:
            try:
                opened = held.enter_context(_locked_archive_file(fd, path.name))
                existing = _current(opened, fd, path.name)
            except (OSError, ProjectStoreError) as exc:
                raise ProjectConflict("The .sciplot save target changed since open.") from exc
            if existing != baseline:
                raise ProjectConflict("The .sciplot save target changed since open.")
        # Keep the old file locked and transfer another locked inode to the
        # target at rename. Neither side of atomic replace admits a second save.
        incoming = held.enter_context(_locked_archive_file(fd, stage.name))
        lease.verify()
        if (_identity(os.fstat(incoming.fileno())) != candidate.version.identity
                or _identity(os.stat(stage.name, dir_fd=fd, follow_symlinks=False)) != candidate.version.identity):
            raise ProjectConflict("The staged .sciplot candidate changed before save.")
        published_identity = candidate.version.identity
        if baseline is None:
            # Existing portable path-based no-replace primitive. The verified
            # lease coordinates SciPlot, not an outside rename of its parent.
            install_new_delivery(stage, path)
        else:
            published_identity = _preserve_permissions(incoming.fileno(), existing.identity, published_identity)
            if _preserve_finder_tags(opened.fileno(), incoming.fileno()):
                tagged_identity = _identity(os.fstat(incoming.fileno()))
                if tagged_identity[:-1] != published_identity[:-1]:
                    raise ProjectConflict("The staged .sciplot candidate changed before save.")
                published_identity = tagged_identity
            if published_identity != candidate.version.identity:
                lease.verify()
                if (published_identity != _identity(os.stat(stage.name, dir_fd=fd, follow_symlinks=False))
                        or existing.identity != _identity(os.stat(path.name, dir_fd=fd, follow_symlinks=False))):
                    raise ProjectConflict("The .sciplot save target or candidate changed before replacement.")
            if before_replace is not None:
                before_replace()
            os.replace(stage.name, path.name, src_dir_fd=fd, dst_dir_fd=fd)
        try:
            lease.verify()
            info = _identity(os.stat(path.name, dir_fd=fd, follow_symlinks=False))
            if info[:-1] != published_identity[:-1]:
                raise ProjectConflict("The published .sciplot file differs from its candidate.")
            os.fsync(fd)
        except (OSError, ProjectStoreError, WriterLeaseChanged) as exc:
            raise ProjectFileSaveUnconfirmed(candidate.receipt) from exc
        return _FileVersion(info, candidate.version.sha256)


def create_project_file(path: Path, store: FileProjectStore, *, expected_generation: str,
                        before_publish: Callable[[], None] | None = None) -> ProjectFileSave:
    """Publish a new archive without replacing a file already at the target."""
    target = _path(path)
    require_data_destination(target)
    with _candidate(store, target, expected_generation) as (stage, candidate):
        if before_publish is not None:
            before_publish()
        _publish(target, stage, candidate, None)
        return candidate.receipt


class ProjectFileSession:
    """A private Store and its opening document baseline, valid until close."""

    def __init__(self, path: Path, store: FileProjectStore, manifest: _Manifest, version: _FileVersion, *,
                 opened_instance: _ObjectInstance | None = None) -> None:
        self.path = path
        self.store = store
        self.project_id = manifest.project_id
        self.opened_generation = manifest.generation
        self._version = version
        self.opened_sha256 = version.sha256
        self._manifest = manifest
        self._opened_instance = opened_instance
        self._pending: _Candidate | None = None
        self._closed = False
        self._held_move: Callable[[], None] | None = None

    @contextmanager
    def archive_read_scope(self) -> Iterator[None]:
        """Share checked Store ingress within one finite immutable archive read.

        The portable file's final currentness/byte fence remains the caller's.
        Historical selection and every explicitly consumed member still use
        their normal exact authority and bytes checks inside this window.
        """
        if self._closed:
            raise ProjectStoreError("This .sciplot session is closed.")
        if not self.store.observation_only:
            yield
            return
        with self.store._validation_window():
            yield

    def opened_member_hashes(self) -> dict[str, str]:
        """Verified portable Store inventory from the opening snapshot."""
        return {name.removeprefix("store/"): info[0] for name, info in self._manifest.members.items()}

    def matches_path(self, path: Path, *, exact: bool = False) -> bool:
        """Check the open path; reusable delivery additionally observes all archive bytes."""
        path = path.expanduser()
        try:
            current = not self._closed and self._version.identity == _identity(path.stat(follow_symlinks=False))
            if not current or not exact:
                return current
            with _regular_file(path) as stream:
                return self._version == _fingerprint(stream) and self.matches_path(path)
        except FileNotFoundError:
            return False

    def opened_review_object(self) -> list[int | str] | None:
        return _review_object(self.path, self._version, self._opened_instance)

    def bind_held_path(self, requested: Path, origin: str, witness: list[int | str] | None, *,
                       archive_sha256: str, generation: str) -> bool:
        """Allow a parked approval to follow an explicitly named, unchanged rename only."""
        if self.path == Path(origin):
            return True  # In-place scope and the ordinary publication fence are unchanged.
        if (requested.expanduser().absolute() != self.path or witness is None
                or self.opened_sha256 != archive_sha256 or self.opened_generation != generation):
            return False

        def verify() -> None:
            current = self.opened_review_object()
            if (current is None or current[:3] != witness[:3] or not _origin_absent(Path(origin), witness)
                    or not self.matches_path(self.path)):
                raise ProjectConflict("The held .sciplot file no longer has a unique verified moved location.")

        try:
            require_data_destination(self.path)
            verify()
        except (ProjectConflict, OSError, ValueError):
            return False
        self._held_move = verify
        return True

    def save(self, *, expected_generation: str) -> ProjectFileSave:
        """Persist this exact accepted Store generation; never replay its edits."""
        if self._closed:
            raise ProjectStoreError("This .sciplot session is closed.")
        self.store._require_working_store()
        require_data_destination(self.path)
        pending = self._pending
        if pending is not None:
            if expected_generation != pending.receipt.generation:
                raise ProjectFileSaveUnconfirmed(pending.receipt)
            try:
                with closing(DirectoryWriterLease(self.path.parent, shared=True)) as lease:
                    with _locked_archive_file(lease.fd, self.path.name) as opened:
                        current = _current(opened, lease.fd, self.path.name)
                        if not current.matches_published(pending.version):
                            raise ProjectConflict("The unconfirmed .sciplot candidate is no longer at the save target.")
                        lease.verify()
                        os.fsync(lease.fd)
            except FileNotFoundError as exc:
                raise ProjectConflict("The unconfirmed .sciplot candidate is no longer at the save target.") from exc
            except (OSError, WriterLeaseChanged) as exc:
                raise ProjectFileSaveUnconfirmed(pending.receipt) from exc
            self._version = current
            self._pending = None
            return pending.receipt
        if not self.matches_path(self.path):
            raise ProjectConflict("The .sciplot save target changed since open.")
        baseline = self._version
        with _candidate(self.store, self.path, expected_generation, project_id=self.project_id) as (stage, candidate):
            try:
                self._version = _publish(self.path, stage, candidate, baseline, before_replace=self._held_move)
            except ProjectFileSaveUnconfirmed:
                self._pending = candidate
                raise
            return candidate.receipt


def open_project_file(path: Path, *, workspace_parent: Path | None = None) -> AbstractContextManager[ProjectFileSession]:
    """Open the verified projected working Store from only the document bytes."""
    return _open_project_file(path, workspace_parent, observation_only=False)


def open_project_file_observation(
    path: Path, *, workspace_parent: Path | None = None,
) -> AbstractContextManager[ProjectFileSession]:
    """Read sealed saved state without constructing a working projection."""
    return _open_project_file(path, workspace_parent, observation_only=True)


@contextmanager
def _open_project_file(
    path: Path, workspace_parent: Path | None, *, observation_only: bool,
) -> Iterator[ProjectFileSession]:
    target = _path(path)
    with TemporaryDirectory(prefix="sciplot-open-", dir=workspace_parent) as temporary:
        root = Path(temporary)
        def capture(candidate: Path) -> tuple[dict[str, Any], tuple[_Manifest, _FileVersion, _ObjectInstance | None]]:
            with _regular_file(target) as stream:
                version = _fingerprint(stream)
                descriptor = os.open(candidate, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    with directory(descriptor, (STORE,), create=True) as members:
                        manifest, header = _read_archive(stream, extract=members)
                finally:
                    os.close(descriptor)
                info = os.fstat(stream.fileno())
                if version.identity != _identity(info):
                    raise ProjectConflict("The .sciplot file changed during extraction.")
            return header, (manifest, version, _object_instance(info))

        store, (manifest, version, opened_instance) = import_captured_bundle(
            root / "project", capture=capture, project_active_members=not observation_only,
            factory=lambda folder, locations: FileProjectStore(folder, locations=locations, observation_only=observation_only),
        )
        session = ProjectFileSession(target, store, manifest, version, opened_instance=opened_instance)
        try:
            yield session
        finally:
            session._closed = True


def publish_reviewed_project_file(path: Path, approved: Path, receipt: ProjectFileSave, *,
                                  baseline: _FileVersion | None,
                                  before_publish: Callable[[], None]) -> ProjectFileSave:
    """Adopt one already packed archive without preparing or rendering again."""
    target = _path(path)
    require_data_destination(target)
    fd, name = mkstemp(prefix=".sciplot-save-", dir=target.parent)
    stage = Path(name)
    try:
        with os.fdopen(fd, "w+b") as output, _regular_file(approved) as stream:
            if _copy_hash(stream, output) != receipt.sha256:
                raise ProjectConflict("The approved project archive changed.")
            output.flush()
            os.fsync(output.fileno())
            candidate = _Candidate(receipt, _FileVersion(_identity(os.fstat(output.fileno())), receipt.sha256))
        before_publish()
        _publish(target, stage, candidate, baseline)
        return receipt
    finally:
        stage.unlink(missing_ok=True)
