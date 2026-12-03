"""Exact preserved literals resolve through registered generation identities only."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from .errors import ProjectConflict, ProjectStoreError
from .io import STORE, StoreIO, directory, parts, read_file, sha


def logical_for_literal(value: dict[str, Any], original: str) -> str | None:
    path = Path(original)
    if not path.is_absolute():
        raise ProjectStoreError("A preserved source locator must be an exact absolute path.")
    matches = []
    for key, prefix in value["locators"].items():
        root = Path(prefix)
        if path.is_relative_to(root) and path != root:
            relative = path.relative_to(root).as_posix()
            logical = f"@{key}/{relative}" if key else relative
            if logical in value["files"]:
                parts(relative)
                matches.append(logical)
    if len(set(matches)) > 1:
        raise ProjectConflict("The preserved locator has ambiguous registered resource roots.")
    return matches[0] if matches else None


def original_for_logical(value: dict[str, Any], logical: str) -> str:
    components = parts(logical)
    key = components[0][1:] if components[0].startswith("@") else ""
    relative = Path(*components[1:]) if key else Path(*components)
    if key not in value["locators"] or logical not in value["files"]:
        raise ProjectStoreError("The resource has no preserved generation locator.")
    return str(Path(value["locators"][key]) / relative)


def source_matches(value: dict[str, Any], original: str, *, expected_sha256: str,
                   source_id: str | None) -> list[tuple[str, dict[str, Any]]]:
    """Find the source identity in the manifest without reading source bytes."""
    matches = []
    for identity, versions in value["sources"].items():
        entry = versions.get(expected_sha256)
        if (entry is not None and entry.get("locator") == original
                and (source_id in (None, identity) or source_id in entry.get("aliases", []))):
            matches.append((identity, entry))
    return matches


def source_entry(io: StoreIO, value: dict[str, Any], original: str, *, expected_sha256: str | None,
                 source_id: str | None) -> tuple[str, str, dict[str, Any]]:
    if expected_sha256 is None:
        raise ProjectStoreError("An external source locator requires its exact registered version hash.")
    matches = source_matches(value, original, expected_sha256=expected_sha256, source_id=source_id)
    if len(matches) != 1:
        raise ProjectConflict("The original locator, source identity and version do not resolve uniquely.")
    identity, entry = matches[0]
    io.get(entry)
    return identity, expected_sha256, entry


def checked_member(io: StoreIO, value: dict[str, Any], logical: str, expected: str | None) -> dict[str, Any]:
    entry = value["files"].get(logical)
    if entry is None or expected is not None and expected != entry["sha256"]:
        raise ProjectConflict("The original locator does not bind this generation's exact bytes.")
    try:
        io.get(entry)
        physical = io.physical(logical, owned=logical not in value.get("input_resources", []))
        if physical is None or sha(physical[0]) != entry["sha256"] or physical[1] != entry["mode"]:
            raise ProjectConflict("The current resource view differs from the registered generation.")
        return dict(entry)
    except (OSError, ProjectStoreError):
        io.validation_failed()
        raise


def admitted_source_view(current: dict[str, Any], selected: dict[str, Any],
                         source_id: str, version: str) -> tuple[tuple[str, ...], dict[str, Any]]:
    """Bind the selected immutable version to the still-admitted current source."""
    entry = selected["sources"].get(source_id, {}).get(version)
    admitted = current["sources"].get(source_id, {}).get(version)
    # Later aliases can add names, but cannot change the admitted source.
    if (entry is None or admitted is None
            or not set(entry.get("aliases", ())).issubset(admitted.get("aliases", ()))
            or {key: value for key, value in entry.items() if key != "aliases"}
            != {key: value for key, value in admitted.items() if key != "aliases"}):
        raise ProjectStoreError("The explicit source identity/version is not in this project.")
    name = Path(entry.get("locator") or entry.get("logical") or "source.bin").name
    return ("sources", source_id, version, name), entry


def existing_source_view(io: StoreIO, components: tuple[str, ...], entry: dict[str, Any]) -> Path | None:
    """Freshly read the private projection; absence alone needs the publisher."""
    try:
        with directory(io.fd, components[:-1]) as parent:
            observed, _mode = read_file(parent, components[-1])
    except FileNotFoundError:
        return None
    if observed != io.get(entry):
        raise ProjectConflict("A source view differs from its immutable source version.")
    return io.root / STORE / Path(*components)


def source_view_entry(root: Path, value: dict[str, Any], actual: Path, *,
                      expected_sha256: str | None = None, source_id: str | None = None) -> dict[str, Any] | None:
    """Project one exact view's registered identity; this makes no IO claim."""
    base = root / ".sciplot_store/sources"
    if not actual.is_relative_to(base):
        return None
    components = actual.relative_to(base).parts
    if len(components) != 3:
        raise ProjectConflict("An immutable source view must identify one exact source version.")
    identity, version, name = components
    entry: dict[str, Any] | None = value["sources"].get(identity, {}).get(version)
    if (entry is None or source_id is not None and source_id != identity and source_id not in entry.get("aliases", [])
            or expected_sha256 is not None and expected_sha256 != version
            or name != Path(entry.get("locator") or entry.get("logical") or "source.bin").name):
        raise ProjectConflict("The immutable source view does not match the selected source identity/version.")
    return entry


def owned_source_view(io: StoreIO, value: dict[str, Any], actual: Path, *,
                      expected_sha256: str | None = None, source_id: str | None = None) -> tuple[Path, str] | None:
    import os

    entry = source_view_entry(io.root, value, actual, expected_sha256=expected_sha256, source_id=source_id)
    if entry is None:
        return None
    with io.validation_fence():
        parent = os.open(actual.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            from .io import read_file
            data = read_file(parent, actual.name)[0]
        finally:
            os.close(parent)
        if data != io.get(entry):
            raise ProjectConflict("An immutable source view was changed outside the store.")
    return actual, str(entry["locator"])


def logical_path(root: Path, locations: Mapping[str, Path], location_members: Mapping[str, Collection[str] | None],
                 path: Path) -> str:
    """Classify an external path only under its registered physical roots."""
    candidate = Path(path).expanduser().absolute()
    roots = {"": root, **locations}
    for key, root in sorted(roots.items(), key=lambda item: len(str(item[1])), reverse=True):
        if candidate.is_relative_to(root):
            relative = candidate.relative_to(root).as_posix()
            parts(relative)
            allowed = location_members.get(key)
            if allowed is not None and relative not in allowed:
                continue
            if not key and relative.split("/", 1)[0] == ".sciplot_resources":
                continue
            return f"@{key}/{relative}" if key else relative
    raise ProjectStoreError("This path is outside all explicitly trusted resource roots.")


def projection_path(io: StoreIO, current: dict[str, Any], logical: str) -> Path:
    """Expose a derived path only when its physical bytes match the registry."""
    expected = current["files"].get(logical)
    physical = io.physical(logical)
    if (expected is None or physical is None or sha(physical[0]) != expected["sha256"]
            or physical[1] != expected["mode"]):
        raise ProjectConflict("The derived path has unregistered outside bytes or is absent.")
    components = parts(logical)
    if components[0].startswith("@"):
        return io.locations[components[0][1:]] / Path(*components[1:])
    return io.root / Path(*components)
