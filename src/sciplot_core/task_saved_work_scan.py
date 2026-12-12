"""Bounded filesystem traversal for saved-work candidates and task receipts."""

from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from sciplot_core.delivery_identity import DELIVERY_IDENTITY, delivery_identity_path
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.delivery.contracts import DELIVERY_LAUNCHER
from sciplot_core.project_store.io import digest
from sciplot_core.task_next_step import task_next_step
from sciplot_core.task_semantic_contract import archive_task_target
from sciplot_core.task_storage import load_task
from sciplot_core.task_saved_work_evidence import record_path, source_relation

_PRUNED = {".git", ".venv", "node_modules"}


def _authority_directory(directory: Path) -> bool:
    return (any((directory / name).is_file() for name in ("plot_request.json", "head.json", "task.json"))
            or (delivery_identity_path(directory).is_file() and (directory / "project").is_dir()))


def scoped_portable_target(target: Path, roots: list[Path], *, sibling: Path | None, max_depth: int) -> bool:
    """Check just the explicitly selected path, with the same descent rules as discovery."""
    if not target.is_file():
        return False
    if target.parent == sibling:
        return True
    for root in roots:
        if not root.is_dir() or not target.is_relative_to(root):
            continue
        folders = target.relative_to(root).parts[:-1]
        if len(folders) <= max_depth and not any(name in _PRUNED for name in folders) and not any(
            _authority_directory(root.joinpath(*folders[:index])) for index in range(len(folders))
        ):
            return True
    return False


class SavedWorkCandidates(NamedTuple):
    projects: set[Path]
    project_files: set[Path]
    documents: set[Path]
    deliveries: set[Path]
    receipts: list[dict[str, Any]]
    linked: dict[Path, dict[str, Any]]
    scanned: int
    truncated: bool


def _small_file(path: Path, limit: int) -> Path:
    path = canonical_path(path)
    if path.stat().st_size > limit:
        raise ValueError("Saved identity record exceeds the bounded read budget.")
    return path


def _file_witness(sha256: str) -> str:
    return digest({"kind": "file", "content_sha256": sha256})


def _receipt_source(state: dict[str, Any], source: Path, source_sha: str | None
                    ) -> tuple[Path, str | None, str] | None:
    request = state["request"]
    candidates: list[tuple[Path, str | None]]
    if "sources" in request:
        hashes = state["source_hashes"]
        candidates = [(record_path(value), _file_witness(hashes[value])) for value in request["sources"]]
        # Prefer the exact recorded path when two attached files had the same bytes.
        candidates.sort(key=lambda item: item[0] != source)
    else:
        candidates = [(record_path(request["source"]), state.get("source_sha256"))]
    for recorded, expected in candidates:
        relation = source_relation(recorded, expected, source, source_sha)
        if relation is not None:
            return recorded, expected, relation
    return None


def scan_candidates(roots: list[Path], source: Path, source_sha: str | None, *,
                    include_siblings: bool, max_entries: int, max_depth: int,
                    max_record_bytes: int, issue: Callable[[Path, Exception], None]) -> SavedWorkCandidates:
    queue = deque((root, 0) for root in roots if root.is_dir())
    visited: set[Path] = set()
    projects: set[Path] = set()
    project_files: set[Path] = set()
    documents: set[Path] = set()
    deliveries: set[Path] = set()
    receipts: list[dict[str, Any]] = []
    linked: dict[Path, dict[str, Any]] = {}
    scanned, truncated = 0, False
    if include_siblings:
        # Alongside the original, consider only sibling standalone files.
        # Other authorities retain the existing bounded search roots.
        try:
            siblings = sorted(entry for entry in source.parent.iterdir() if entry.suffix == ".sciplot")
            for entry in siblings[:max_entries]:
                scanned += 1
                if entry.is_symlink():
                    issue(entry, ValueError("Saved-work discovery does not follow symlinks."))
                elif entry.is_file():
                    project_files.add(entry)
            truncated = len(siblings) > max_entries
        except OSError as exc:
            issue(source.parent, exc)
    while queue:
        directory, depth = queue.popleft()
        if directory in visited:
            continue
        visited.add(directory)
        try:
            entries = sorted(directory.iterdir())
        except OSError as exc:
            issue(directory, exc)
            continue
        authority_directory = _authority_directory(directory)
        for entry in entries:
            if scanned >= max_entries:
                truncated = True
                queue.clear()
                break
            scanned += 1
            try:
                if entry.is_symlink():
                    raise ValueError("Saved-work discovery does not follow symlinks.")
                if entry.is_dir():
                    if authority_directory or entry.name in _PRUNED:
                        continue
                    if depth < max_depth:
                        queue.append((entry, depth + 1))
                    else:
                        truncated = True
                    continue
                if entry.name == "plot_request.json":
                    _small_file(entry, max_record_bytes)
                    projects.add(directory)
                elif entry.suffix == ".sciplot" and entry.is_file():
                    project_files.add(entry)
                elif entry.name == "head.json":
                    _small_file(entry, max_record_bytes)
                    documents.add(directory)
                elif entry.name in {DELIVERY_LAUNCHER, DELIVERY_IDENTITY} and (directory / "project").is_dir():
                    _small_file(entry, max_record_bytes)
                    deliveries.add(directory)
                elif entry.name == "task.json":
                    _small_file(entry, max_record_bytes)
                    state = load_task(directory)
                    request = state["request"]
                    if request["action"] != "create":
                        continue
                    matched = _receipt_source(state, source, source_sha)
                    if matched is None:
                        continue
                    recorded, expected, relation = matched
                    archive_target = archive_task_target(request)
                    saved = archive_target or state.get("project")
                    project = record_path(saved) if saved is not None else None
                    summary = {"task_dir": str(directory), "status": state["status"], "phase": state["phase"],
                               "source_relation": relation, "recorded_source": str(recorded),
                               "recorded_source_sha256": expected, "digest_domain": "source_tree_witness",
                               "project": str(project) if project else None,
                               "next_step": task_next_step(state),
                               "resume_available": relation == "recorded_path" and source_sha is not None
                               and source_sha == expected}
                    receipts.append(summary)
                    if project is not None and archive_target is None:
                        if "sources" in request:
                            if project.exists():
                                documents.add(project)
                        else:
                            projects.add(project)
                            linked[project] = summary
            except (OSError, ValueError, TypeError, KeyError) as exc:
                issue(entry, exc)
    return SavedWorkCandidates(projects, project_files, documents, deliveries, receipts, linked, scanned, truncated)
