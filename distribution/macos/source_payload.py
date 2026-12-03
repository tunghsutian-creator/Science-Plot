"""The relative checkout-to-bundle policy for packaged application sources."""

from __future__ import annotations

import fnmatch
import shutil
from pathlib import Path


LEGACY_WELCOME = "welcome.py"
WELCOME = "distribution-source/welcome.py"
FINDER = "distribution-source/finder.py"
GENERATED_SKILL_WRAPPER = "app/skill/scripts/sciplot"
CHECKOUT_ONLY_SOURCE = frozenset({
    "src/sciplot_core/verification/input_scope_manifest.json",
    "src/sciplot_core/verification/private_corpus_inventory.json",
})
_VENDOR = "third_party/veusz"
_TREES = (
    ("src", "app/src"),
    ("skill", "app/skill"),
    ("distribution/macos", "distribution-source"),
    *((f"{_VENDOR}/{tree}", f"app/{_VENDOR}/{tree}") for tree in ("veusz", "icons", "ui", "translation", "src")),
)
_REQUIRED = (
    "pyproject.toml", "README.md", "LICENSE", "docs/THIRD_PARTY_NOTICES.md", "docs/PUBLIC_BETA.md",
)
_VENDOR_FILES = (
    "COPYING", "AUTHORS", "VERSION", "setup.py", "setup.cfg", "pyproject.toml",
    "install_data.py", "pyqt_setuptools.py",
)
_IGNORE = ("__pycache__", "*.pyc", "*.egg-info", ".DS_Store", ".git")
# These are actual active package scopes, not the host interpreter, dependency or user trees.
SCOPES = ("app/", "distribution-source/")


def source_members(repo: Path, *, require_complete: bool = False) -> dict[str, tuple[str | None, str]]:
    """Map eligible checkout-relative files to their Resources-relative roles."""
    plan = {}

    def register(path: Path, target: str) -> None:
        relative = path.relative_to(repo).as_posix()
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink in packaged application source: {relative}")
        if relative in CHECKOUT_ONLY_SOURCE:
            plan[relative] = (None, "checkout_only")
        elif target == GENERATED_SKILL_WRAPPER:
            plan[relative] = (target, "generated")
        else:
            compiled = relative.startswith(_VENDOR + "/") and path.suffix in {".so", ".dylib"}
            plan[relative] = (target, "relocated" if compiled else "copied")

    for owner, target in _TREES:
        tree = repo / owner
        if tree.is_symlink():
            raise ValueError(f"Unexpected symlink in packaged application source: {owner}")
        for path in sorted(tree.rglob("*")):
            inner = path.relative_to(tree)
            if any(fnmatch.fnmatchcase(part, pattern) for part in inner.parts for pattern in _IGNORE):
                continue
            if path.is_file() or path.is_symlink():
                register(path, target + "/" + inner.as_posix())
    for name in (*_REQUIRED, *(f"{_VENDOR}/{name}" for name in _VENDOR_FILES)):
        if (repo / name).is_file() or (repo / name).is_symlink():
            register(repo / name, "app/" + name)
    if require_complete:
        needed = {*_REQUIRED, "src/sciplot_core/cli/__main__.py", "skill/SKILL.md", "skill/scripts/sciplot",
                  "distribution/macos/finder.py", "distribution/macos/welcome.py"}
        if missing := needed - plan.keys():
            raise ValueError(f"Missing packaged source input: {min(missing)}")
        for tree in ("src/", "skill/", "distribution/macos/", _VENDOR + "/"):
            if not any(path.startswith(tree) and role == "copied" for path, (_, role) in plan.items()):
                raise ValueError(f"Empty packaged source input group: {tree}")
    return plan


def copy_payload(repo: Path, resources: Path, members: dict[str, tuple[str | None, str]]) -> None:
    for relative, (target, role) in members.items():
        if role not in {"copied", "relocated"}:
            continue
        assert target is not None
        output = resources / target
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo / relative, output)


def active_payload_path(relative: str) -> bool:
    return relative.startswith(SCOPES) or relative == LEGACY_WELCOME


def expected_payload(copied, relocated, native_binaries, entrypoints, aliases):
    """Combine producer-sealed sources with the existing generated launch/native facts."""
    records = {path: {"sha256": digest} for path, digest in copied.items()}
    for path in relocated:
        if path not in native_binaries or path in records:
            raise ValueError(f"Unbound relocated application source: {path}")
        records[path] = {"sha256": native_binaries[path]["bundled_sha256"]}
    if GENERATED_SKILL_WRAPPER in records:
        raise ValueError("The packaged skill wrapper must be bound by its generated entrypoint")
    records[GENERATED_SKILL_WRAPPER] = {"sha256": entrypoints["Contents/Resources/" + GENERATED_SKILL_WRAPPER]}
    for path, to in aliases.items():
        if path in records:
            raise ValueError(f"Conflicting generated native alias: {path}")
        records[path] = {"link": to}
    if (LEGACY_WELCOME in records or any(not active_payload_path(path) for path in records)
            or not {WELCOME, FINDER, "app/skill/SKILL.md", "app/src/sciplot_core/cli/__main__.py"} <= records.keys()):
        raise ValueError("Incomplete or invalid packaged application source payload")
    return records


def check_exact_payload(expected: dict[str, dict], actual: dict[str, dict]) -> None:
    if missing := expected.keys() - actual.keys():
        raise ValueError(f"Missing packaged application payload: {min(missing)}")
    if extra := actual.keys() - expected.keys():
        raise ValueError(f"Unexpected packaged application payload: {min(extra)}")
    for path, fields in expected.items():
        if any(actual[path].get(key) != value for key, value in fields.items()):
            raise ValueError(f"Packaged application payload differs from build manifest: {path}")
