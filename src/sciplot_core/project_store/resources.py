"""Host-selected resource roots, optionally confined to exact relative files."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
import re

from .errors import ProjectStoreError
from .io import parts


@dataclass(frozen=True)
class ResourceRoot:
    path: Path
    members: tuple[str, ...] | None = None


def saved_resource_grants(ids: object, members: object) -> dict[str, tuple[str, ...] | None]:
    """Decode persisted resource grants; a saved finite inventory must remain finite."""
    if (not isinstance(ids, list) or any(not isinstance(key, str) or not
            re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", key) for key in ids) or len(ids) != len(set(ids))):
        raise ProjectStoreError("Invalid portable resource-root IDs.")
    if not isinstance(members, dict) or any(
        paths is not None and (not isinstance(paths, list) or not all(isinstance(p, str) for p in paths))
        for paths in members.values()
    ):
        raise ProjectStoreError("Invalid .sciplot resource inventory.")
    return {key: tuple(paths) if (paths := members.get(key)) is not None else None for key in ids}


def confined_locations(root: Path, grants: Mapping[str, tuple[str, ...] | None]) -> dict[str, ResourceRoot]:
    return {key: ResourceRoot(root / ".sciplot_resources" / key, paths) for key, paths in grants.items()}


def bind_locations(root: Path, supplied: Mapping[str, Path | ResourceRoot]) -> tuple[
    dict[str, Path], dict[str, tuple[str, ...] | None],
]:
    """Bind host paths and finite grants together, rejecting ambiguous physical ownership."""
    locations: dict[str, Path] = {}
    members: dict[str, tuple[str, ...] | None] = {}
    for key, selected in supplied.items():
        capability = selected if isinstance(selected, ResourceRoot) else ResourceRoot(selected)
        locations[key] = Path(capability.path).expanduser().resolve(strict=True)
        if capability.members is not None:
            for relative in capability.members:
                if parts(relative)[0].startswith("@"):
                    raise ProjectStoreError("File capabilities must be relative within one trusted root.")
        members[key] = capability.members
    roots = [root, *locations.values()]
    if len(set(roots)) != len(roots):
        raise ProjectStoreError("Trusted resource roots must have distinct identities.")
    for key, path in locations.items():
        if path.is_relative_to(root) and not path.is_relative_to(root / ".sciplot_resources"):
            raise ProjectStoreError("An internal resource uses project-relative members instead of a second physical root alias.")
        if root.is_relative_to(path) and members[key] is None:
            raise ProjectStoreError("An ancestor resource requires a finite explicit file capability.")
        for other_key, other in locations.items():
            if key != other_key and path.is_relative_to(other) and members[other_key] is None:
                raise ProjectStoreError("Overlapping whole-directory resource roots cannot have two authorities.")
    return locations, members
