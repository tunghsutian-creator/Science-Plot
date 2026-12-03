"""Content identities for copied source and relocatable release candidates."""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
from pathlib import Path


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_snapshot(repo: Path) -> dict[str, str]:
    """Cover copied application code, routing instructions and build tooling."""
    roots = ("src", "skill", "distribution", "third_party/veusz")
    files = [repo / name for name in ("pyproject.toml", "README.md", "LICENSE", "docs/THIRD_PARTY_NOTICES.md", "docs/PUBLIC_BETA.md")]
    for name in roots:
        files.extend((repo / name).rglob("*"))
    return {
        str(path.relative_to(repo)): file_hash(path)
        for path in sorted(files)
        if path.is_file() and not set(path.parts) & {"__pycache__", ".git", "build"}
        and not any(part.endswith(".egg-info") for part in path.parts)
        and path.suffix != ".pyc" and path.name != ".DS_Store"
    }


def content_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def bundle_snapshot(app: Path) -> dict[str, dict]:
    """Include permissions and internal links; reject links outside the app."""
    root = app.resolve(strict=True)
    records = {}
    for path in sorted(root.rglob("*")):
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
    "Contents/Resources/distribution-source/finder.py",
    "Contents/Resources/welcome.py",
    "Contents/Resources/app/skill/scripts/sciplot",
)
_EXECUTABLE_ENTRYPOINTS = frozenset((_ENTRYPOINTS[1], _ENTRYPOINTS[2], _ENTRYPOINTS[5]))


def packaged_entrypoint_hashes(app: Path) -> dict[str, str]:
    """Validate and describe the small concrete desktop/CLI entry closure."""
    root = app.resolve(strict=True)
    hashes = {}
    for relative in _ENTRYPOINTS:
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
