"""Content identities for copied source and relocatable release candidates."""

from __future__ import annotations

import hashlib
import json
import os
from itertools import chain
import plistlib
from pathlib import Path

from distribution.macos.source_payload import (
    GENERATED_SKILL_WRAPPER, LEGACY_WELCOME, WELCOME, FINDER, active_payload_path, source_members,
)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_snapshot(repo: Path) -> dict[str, str]:
    """Cover the same repository-relative source members as the bundle producer."""
    return {relative: file_hash(repo / relative) for relative in source_members(repo)}


def content_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def bundle_snapshot(app: Path, *, subtrees: tuple[str, ...] = ()) -> dict[str, dict]:
    """Include permissions and internal links; reject links outside the app."""
    root = app.resolve(strict=True)
    records = {}
    paths = chain.from_iterable((root / subtree).rglob("*") for subtree in subtrees) if subtrees else root.rglob("*")
    for path in sorted(paths):
        relative = str(path.relative_to(root))
        if path.is_symlink():
            target = path.resolve(strict=True)
            if not target.is_relative_to(root):
                raise ValueError(f"Bundle link escapes application: {relative}")
            records[relative] = {"link": os.readlink(path)}
        elif path.is_file():
            records[relative] = {"sha256": file_hash(path), "mode": path.stat().st_mode & 0o777}
    if not records:
        raise ValueError("Application bundle is empty")
    return records


_ENTRYPOINTS = (
    "Contents/Info.plist",
    "Contents/MacOS/SciPlotLauncher",
    "Contents/MacOS/sciplot",
    "Contents/Resources/" + FINDER,
    "Contents/Resources/" + GENERATED_SKILL_WRAPPER,
)
_EXECUTABLE_ENTRYPOINTS = frozenset((_ENTRYPOINTS[1], _ENTRYPOINTS[2], _ENTRYPOINTS[4]))


def application_payload(snapshot: dict[str, dict]) -> dict[str, dict]:
    """Project an already observed bundle inventory without rewalking or hashing it."""
    prefix = "Contents/Resources/"
    return {path[len(prefix):]: facts for path, facts in snapshot.items()
            if path.startswith(prefix) and active_payload_path(path[len(prefix):])}


def packaged_entrypoint_hashes(app: Path, *, legacy_flat_welcome: bool = False) -> dict[str, str]:
    """Validate and describe the small concrete desktop/CLI entry closure."""
    root = app.resolve(strict=True)
    hashes = {}
    welcome = LEGACY_WELCOME if legacy_flat_welcome else WELCOME
    for relative in (*_ENTRYPOINTS, "Contents/Resources/" + welcome):
        path = root / relative
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Missing or unconfined packaged entrypoint: {relative}")
        if relative in _EXECUTABLE_ENTRYPOINTS and not path.stat().st_mode & 0o111:
            raise ValueError(f"Packaged entrypoint is not executable: {relative}")
        hashes[relative] = file_hash(path)
    with (root / _ENTRYPOINTS[0]).open("rb") as stream:
        info = plistlib.load(stream)
    doc_id = "local.sciplot.desktop.project"
    document = any(entry.get("CFBundleTypeRole") == "Editor" and doc_id in entry.get("LSItemContentTypes", ())
                   for entry in info.get("CFBundleDocumentTypes", ()))
    extension = any(entry.get("UTTypeIdentifier") == doc_id
                    and "sciplot" in entry.get("UTTypeTagSpecification", {}).get("public.filename-extension", ())
                    for entry in info.get("UTExportedTypeDeclarations", ()))
    if (info.get("CFBundleExecutable") != "SciPlotLauncher" or info.get("CFBundlePackageType") != "APPL"
            or not document or not extension):
        raise ValueError("Packaged Info.plist does not identify the native launcher and editable .sciplot documents")
    return hashes
