"""Complete offline bundle copies preserve identities and original serialized bytes."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import IO, Any, BinaryIO, Protocol, TypedDict, TypeVar

from .errors import ProjectConflict, ProjectStoreError
from .io import STORE, StoreIO, _identity, digest, directory, install, parts, read_file
from .resources import ResourceRoot, confined_locations, saved_resource_grants

from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.foundation.byte_streams import stream_sha256
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.foundation.research_destination import require_data_destination

class BundleStore(Protocol):
    root: Path
    locations: dict[str, Path]
    location_members: dict[str, tuple[str, ...] | None]

    def _locked(self, *, import_legacy: bool = False, repair: bool = False,
                allow_pending: bool = False) -> AbstractContextManager[tuple[StoreIO, dict[str, Any]]]: ...


StoreT = TypeVar("StoreT", bound=BundleStore)
CapturedT = TypeVar("CapturedT")


def _members(fd: int, prefix: str = "") -> set[str]:
    files: set[str] = set()
    for name in os.listdir(fd):
        kind = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
        if stat.S_ISDIR(kind):
            with directory(fd, (name,)) as child:
                files.update(_members(child, prefix + name + "/"))
        elif stat.S_ISREG(kind):
            files.add(prefix + name)
        else:
            raise ProjectStoreError("Portable bundles refuse symbolic or special members.")
    return files


# Both portable envelopes capture the same complete, byte-verified Store.
MemberSink = Callable[[str, int, int], AbstractContextManager[IO[bytes]]]


def _stream_member(source: int, name: str, sink: MemberSink, *, mode: int | None = None) -> dict[str, Any]:
    components = parts(name)
    if mode is not None and (type(mode) is not int or not 0 <= mode <= 0o777):
        raise ProjectStoreError("Portable project files require ordinary permission bits.")
    with directory(source, components[:-1]) as origin:
        filename = components[-1]
        descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=origin)
        with os.fdopen(descriptor, "rb") as incoming:
            info = os.fstat(incoming.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ProjectStoreError("Portable bundles accept only ordinary files.")
            permissions = stat.S_IMODE(info.st_mode) if mode is None else mode
            if permissions > 0o777:
                raise ProjectStoreError("Portable project files require ordinary permission bits.")
            identity = _identity(info)
            with sink(name, permissions, info.st_size) as copied:
                sha256, count = stream_sha256(incoming, copied)
            if (count != info.st_size or _identity(os.fstat(incoming.fileno())) != identity
                    or _identity(os.stat(filename, dir_fd=origin, follow_symlinks=False)) != identity):
                raise ProjectConflict("A project member changed during the portable copy.")
    return {"sha256": sha256, "size": count, "mode": permissions}


@contextmanager
def restoring_member(target: int, name: str, mode: int, size: int, *, durable: bool) -> Iterator[BinaryIO]:
    """Create one exclusive member with its declared mode, ignoring the host umask."""
    components = parts(name)
    with directory(target, components[:-1], create=True) as dest:
        output = os.open(components[-1], os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode, dir_fd=dest)
        with os.fdopen(output, "wb") as copied:
            yield copied
            os.fchmod(copied.fileno(), mode)
            copied.flush()
            if durable:
                os.fsync(copied.fileno())  # The directory copy also fences the source's size and identity.
            elif os.fstat(copied.fileno()).st_size != size:
                raise ProjectStoreError("A .sciplot member has an incorrect size.")
        if durable:
            os.fsync(dest)


def _directory_sink(target: int) -> MemberSink:
    return lambda name, mode, size: restoring_member(target, name, mode, size, durable=True)


def _closure(io: StoreIO, current: dict[str, Any], paths: set[str]) -> tuple[set[str], dict[str, int]]:
    import sciplot_core.project_store.state as state

    # Keep command receipts (including unknown outcomes) and native work exactly
    # as admitted. Only prune abandoned generations, unbound draft descriptors,
    # unreachable CAS objects and prepared input views rebuilt on cold import.
    reachable = {"head.json"}
    blobs: dict[str, int] = {}

    def select(entries: Any) -> None:
        for entry in entries:
            if entry is None:
                continue
            key, size = entry["sha256"], entry["size"]
            if (not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key)
                    or type(size) is not int or size < 0):
                raise ProjectConflict("Invalid content identity in complete project history.")
            name = f"objects/{key[:2]}/{key}"
            if blobs.setdefault(name, size) != size:
                raise ProjectConflict("One project object has conflicting recorded sizes.")
            reachable.add(name)

    cursor = current
    while True:
        reachable.add(f"generations/{cursor['generation']}.json")
        select(cursor["files"].values())
        select(entry for items in cursor["sources"].values() for entry in items.values())
        if cursor["parent"] is None:
            break
        cursor = state.generation(io, cursor["parent"])
    for record in state.read_commands(io, expected=current["commands"]):
        if record.get("draft") is None:
            continue
        draft = state.sealed_draft(io, record)
        prefix = f"drafts/{digest(record['command_id'])}/{record['decision_id']}"
        reachable.add(prefix + ".json")
        reachable.update(name for name in paths if name.startswith(prefix + "/"))
        select(draft["writes"].values())
        select(draft["artifacts"].values())
        select(entry for items in draft["sources"].values() for entry in items.values())
    if not reachable <= paths:
        raise ProjectConflict("The portable generation or command closure lost a required member or blob.")
    copied = reachable | {name for name in paths if name.split("/", 1)[0] not in
                          {"generations", "objects", "drafts", "prepared_inputs"}}
    return copied, blobs


def _target(destination: Path) -> Path:
    target = Path(destination).expanduser().absolute()
    require_data_destination(target)
    if target.exists() or target.is_symlink():
        raise FileExistsError("A portable project destination must be new.")
    # Match the Store's canonical root convention (including the Mac /var alias).
    return target.parent.resolve(strict=True) / target.name


@contextmanager
def exporting_bundle(store: BundleStore, sink: MemberSink) -> Iterator[bytes]:
    """Stream a complete inventory under the same Store lease for both envelopes."""
    from .namespace_transfers import reject_pending_bundle
    from .root_bindings import require
    with store._locked() as (io, current):
        reject_pending_bundle(io, current)
        require(io, current)
        paths = _members(io.fd)
        members, blobs = _closure(io, current, paths)
        checks = {name: _stream_member(io.fd, name, sink) for name in sorted(members)}
        for name, size in blobs.items():
            if (checks[name]["sha256"], checks[name]["size"]) != (Path(name).name, size):
                raise ProjectConflict("A referenced project blob changed during the portable copy.")
        if _members(io.fd) != paths:
            raise ProjectConflict("Project file membership changed during portable export.")
        require(io, current)
        header = {"kind": "sciplot_project_bundle", "version": 1,
                  "project_id": current["project_id"], "generation": current["generation"],
                  "location_ids": sorted(store.locations), "location_members": store.location_members, "members": checks}
        yield (json.dumps(header, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode()


def export_bundle(store: BundleStore, destination: Path) -> Path:
    target = _target(destination)
    with TemporaryDirectory(prefix=".sciplot-bundle-", dir=target.parent) as temporary:
        candidate = Path(temporary) / "bundle"
        candidate.mkdir(mode=0o700)
        descriptor = os.open(candidate, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with directory(descriptor, ("store",), create=True) as folder:
                with exporting_bundle(store, _directory_sink(folder)) as raw:
                    install(descriptor, "bundle.json", raw, exclusive=True)
                    install_new_delivery(candidate, target)
        finally:
            os.close(descriptor)
    return target


class BundleMember(TypedDict):
    sha256: str
    size: int
    mode: int


@dataclass(frozen=True)
class BundleHeader:
    project_id: str
    generation: str
    members: dict[str, BundleMember]
    grants: dict[str, tuple[str, ...] | None]


def read_bundle_header(raw: bytes) -> BundleHeader:
    """Both native envelopes carry the same versioned Store inventory."""
    try:
        value = decode_json(raw)
    except (ValueError, RecursionError) as exc:
        raise ProjectStoreError("Invalid .sciplot bundle manifest.") from exc
    if (not isinstance(value, dict) or value.get("kind") != "sciplot_project_bundle"
            or type(value.get("version")) is not int or value["version"] != 1
            or not isinstance(value.get("project_id"), str) or not isinstance(value.get("generation"), str)
            or not isinstance(value.get("location_ids"), list)
            or not isinstance(value.get("members"), dict) or "head.json" not in value["members"]):
        raise ProjectStoreError("Invalid .sciplot bundle manifest.")
    grants = saved_resource_grants(value["location_ids"], value.get("location_members", {}))
    entries: dict[str, BundleMember] = {}
    for name, entry in value["members"].items():
        parts(name)
        if ("\x00" in name or not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
                or type(entry.get("size")) is not int or entry["size"] < 0
                or type(entry.get("mode")) is not int or not 0 <= entry["mode"] <= 0o777):
            raise ProjectStoreError("Invalid .sciplot member inventory.")
        if entry.keys() != {"sha256", "size", "mode"}:
            raise ProjectConflict("Portable project bytes differ from their complete bundle inventory.")
        entries[name] = {"sha256": entry["sha256"], "size": entry["size"], "mode": entry["mode"]}
    return BundleHeader(value["project_id"], value["generation"], entries, grants)


def _capture_bundle(source: Path, candidate: Path) -> BundleHeader:
    source_fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        raw, _mode = read_file(source_fd, "bundle.json")
        header = read_bundle_header(raw)
        expected = header.members
        root_fd = os.open(candidate, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with directory(source_fd, ("store",)) as store_fd, directory(root_fd, (STORE,), create=True) as copied:
                if _members(store_fd) != set(expected):
                    raise ProjectConflict("The portable bundle file membership changed.")
                sink = _directory_sink(copied)
                for name, entry in sorted(expected.items()):
                    if _stream_member(store_fd, name, sink, mode=entry["mode"]) != entry:
                        raise ProjectConflict("Portable project bytes differ from their complete bundle inventory.")
                if _members(store_fd) != set(expected):
                    raise ProjectConflict("The portable bundle file membership changed during copy.")
            if read_file(source_fd, "bundle.json")[0] != raw:
                raise ProjectConflict("The portable bundle inventory changed during copy.")
        finally:
            os.close(root_fd)
    finally:
        os.close(source_fd)
    return header


def import_bundle(bundle: Path, destination: Path, *,
                  factory: Callable[[Path, Mapping[str, Path | ResourceRoot]], StoreT]) -> StoreT:
    source = Path(bundle).expanduser().resolve(strict=True)
    store, _, _ = import_captured_bundle(
        destination, capture=lambda candidate: (_capture_bundle(source, candidate), None), factory=factory,
    )
    return store


def import_captured_bundle(
    destination: Path, *,
    capture: Callable[[Path], tuple[BundleHeader, CapturedT]],
    factory: Callable[[Path, Mapping[str, Path | ResourceRoot]], StoreT],
    project_active_members: bool = True,
) -> tuple[StoreT, BundleHeader, CapturedT]:
    """Restore a complete inventory captured directly into the private candidate's Store."""
    target = _target(destination)
    with TemporaryDirectory(prefix=".sciplot-import-", dir=target.parent) as temporary:
        candidate = Path(temporary) / "project"
        candidate.mkdir(mode=0o700)
        header, captured = capture(candidate)
        locations = confined_locations(candidate, header.grants)
        descriptor = os.open(candidate, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for key in locations:
                with directory(descriptor, (".sciplot_resources", key), create=True):
                    pass
        finally:
            os.close(descriptor)
        _restore(factory(candidate, locations), header, project_active_members=project_active_members)
        install_new_delivery(candidate, target)
    return factory(target, confined_locations(target, header.grants)), header, captured


def _restore(store: BundleStore, header: BundleHeader, *, project_active_members: bool) -> None:
    import sciplot_core.project_store.projection as projection
    import sciplot_core.project_store.state as state

    with StoreIO(store.root, store.locations, store.location_members).locked(writer=True) as io:
        current = state.head(io)
        if current is None or (current["project_id"], current["generation"]) != (header.project_id, header.generation):
            raise ProjectConflict("The portable head differs from its complete bundle binding.")
        from .root_bindings import identities

        _members_to_restore, blobs = _closure(io, current, set(header.members))
        if any((header.members[name]["sha256"], header.members[name]["size"]) !=
               (Path(name).name, size) for name, size in blobs.items()):
            raise ProjectConflict("A referenced historical or command blob differs from its recorded identity.")
        records = state.read_commands(io, expected=current["commands"])
        io.write("local_resource_roots.json", {"project_id": current["project_id"], "generation": current["generation"],
                  "commands": [], "roots": identities(io)})
        io.write("local_locations.json", {"ids": list(header.grants), "members": store.location_members})
        source_versions = {source_id: {version: entry["sha256"]
            for version, entry in versions.items()} for source_id, versions in current["sources"].items()}
        import sciplot_core.project_store.commands as commands

        for record in records:
            if record.get("native_workspace") is not None:
                import sciplot_core.project_store.native_work as native_work
                _path, identity = native_work.verify(io, record, relocating=True)
                bindings = io.read("local_native_work.json") or {"bindings": {}}
                bindings["bindings"][digest(record["command_id"])] = identity
                io.write("local_native_work.json", bindings)
        checked = state.checked_head(io)
        assert checked is not None
        for record in records:
            if record.get("draft") is not None:
                commands.public(io, record, checked=checked)
                for source_id, versions in record["draft"].get("sources", {}).items():
                    for version, entry in versions.items():
                        try:
                            io.get(entry)
                        except OSError as exc:
                            raise ProjectConflict("The imported sealed source blob is missing.") from exc
                        source_versions.setdefault(source_id, {})[version] = entry["sha256"]
        imported_roots = io.read("local_resource_roots.json")
        assert imported_roots is not None
        imported_roots["commands"] = [record["command_id"] for record in records]
        io.write("local_resource_roots.json", imported_roots)
        from .prepared_inputs import bind_import

        local_sources: dict[str, Any] = {"versions": source_versions}
        for record in records:
            if record.get("draft") is not None:
                bind_import(io, current, record, local_sources)
        io.write("local_sources.json", local_sources)
        if project_active_members:
            io.write("relocation.json", {"generation": current["generation"], "files": sorted(current["files"]), "complete": False})
            projection.relocate(io, current)
