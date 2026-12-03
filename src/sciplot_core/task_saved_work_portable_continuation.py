"""Continue the selected portable archive through its admitted saved-work reader."""

from collections.abc import Callable
from pathlib import Path
import re
from typing import Any, NamedTuple

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.source_locations import selected_source_resolver
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_store.runtime import inspect_runtime_source_file
from sciplot_core.project_store.source_tree_io import observe_with_file_sha256
from sciplot_core.studio_core.project_query_evidence import _tree_hash
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_saved_work_evidence import project_file_continuation_evidence
from sciplot_core.task_saved_work_portable import sealed_continuation_witness
from sciplot_core.task_saved_work_scan import _file_witness, scan_candidates, scoped_portable_target


class SearchSource(NamedTuple):
    tree_sha: str | None
    raw_sha: str | None
    error: str | None
    offline: bool
    scoped: bool


def search_source_identity(observed: SearchSource) -> dict[str, Any]:
    return {"raw_file_sha256": observed.raw_sha, "receipt_tree_sha256": observed.tree_sha,
            "state": "offline" if observed.offline else "unavailable" if observed.error else "observed"}


def observe_search_source(source: Path) -> SearchSource:
    scoped = selected_source_resolver() is not None
    try:
        if scoped:
            return SearchSource(_tree_hash(source), None, None, False, True)
        tree, _, raw = observe_with_file_sha256(str(source))
        return SearchSource(tree, raw, None, False, False)
    except (OSError, ValueError) as exc:
        missing = isinstance(exc, FileNotFoundError) or isinstance(exc.__cause__, FileNotFoundError)
        return SearchSource(None, None, str(exc)[:500], not scoped and missing, scoped)


def portable_source(source: Path, observed: SearchSource) -> SearchSource:
    if not observed.scoped or observed.tree_sha is None or not source.is_file():
        return observed
    try:
        sha256 = inspect_runtime_source_file(source).sha256
        if _file_witness(sha256) != observed.tree_sha:
            raise ValueError("The search source changed while reading its saved-work identity.")
        return observed._replace(raw_sha=sha256)
    except (OSError, ValueError) as exc:
        return observed._replace(error=str(exc)[:500])


def require_same_source(source: Path, tree_sha: str | None, *, offline: bool = False) -> None:
    def changed() -> TaskControlError:
        return TaskControlError("source_changed_during_continuation",
                                "The search source changed or became unreadable during continuation; find saved work again.")

    if offline:
        try:
            canonical_path(source).lstat()
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            raise changed() from exc
        raise changed()
    try:
        actual = _tree_hash(source)
    except (OSError, ValueError) as exc:
        raise changed() from exc
    if actual != tree_sha:
        raise changed()


def _not_discovered(base: dict[str, Any]) -> dict[str, Any]:
    return {**base, "status": "blocked", "reason_code": "selected_target_not_discovered",
            "message": "The selected archive does not match the source within the current search scope.",
            "next_step": {"action": "select_saved_target", "message": "Choose a target from the current matches, or search its folder."}}


def _continue(base: dict[str, Any], selected: Path, match: dict[str, Any],
              summary: dict[str, Any] | None, figure_id: str | None) -> dict[str, Any]:
    figures = match["figures"]
    choices = [figure for figure in figures if figure_id in (None, figure["plot_id"], figure["figure_id"])]
    choice = {"action": "select_saved_figure", "figures": choices or figures}
    if len(choices) > 1:
        return {**base, "status": "needs_selection", "reason_code": "saved_work_selection_required",
                "selected": match, "next_step": choice}
    if not choices:
        return {**base, "status": "blocked", "reason_code": "project_file_figure_not_found",
                "selected": match, "next_step": choice}
    figure, = choices
    if not figure["continuation_available"]:
        return {**base, "status": "blocked", "reason_code": "document_transaction_pending",
                "selected": match, "next_step": {"action": "inspect_selected_conflict", "target": str(selected),
                    "message": "Inspect the selected figure's pending operation before continuing."}}
    token = figure["revision_token"]
    if (summary is None or summary["revision_token"] != token
            or any(summary[key] != match[key] for key in ("project_id", "generation"))):
        raise ValueError("The selected .sciplot file changed during continuation; find saved work again.")
    historical = figure["match_kind"] == "historical"
    # CLI already requires a JSON file for exact revision input; return its
    # contents rather than silently replacing this pin with the latest head.
    edit_scope = {"target": str(selected), "figure_id": figure["plot_id"],
                  "expected_saved_figure": {"project_id": match["project_id"], "revision_token": token}}
    return {**base, "status": "historical" if historical else "current", "selected": match,
            **({"observation": summary, "read_only": True} if historical
               else {"current": summary, "task_edit_arguments": edit_scope}),
            "next_step": {"action": "project.open", "arguments": figure["open_arguments"],
                          "cli_argv": ["sciplot", "plot", "open", str(selected), "--figure", figure["plot_id"],
                                       "--scope", "summary", "--project-id", match["project_id"],
                                       "--revision-token", "REVISION_TOKEN.json", "--json"],
                          "cli_files": {"REVISION_TOKEN.json": token},
                          "plot_id": figure["plot_id"], "revision": figure["revision"]}}


def continue_portable(base: dict[str, Any], path: Path, root_list: list[Path], *,
                      figure_id: str | None, max_depth: int, max_manifest_bytes: int,
                      default_siblings: bool = False, discovered: dict[str, Any] | None = None,
                      search_tree_sha: str | None = None,
                      saved_witness: dict[str, Any] | None = None,
                      searched: SearchSource | None = None) -> dict[str, Any]:
    source = Path(base["source"])
    if path.suffix != ".sciplot":
        return _not_discovered(base)
    matches = discovered
    try:
        if discovered is None:
            observed = searched or portable_source(source, observe_search_source(source))
            base["query_source_identity"] = search_source_identity(observed)
            sibling = source.parent if default_siblings and observed.raw_sha is not None else None
            if ((observed.raw_sha is None and not observed.offline)
                    or not scoped_portable_target(path, root_list, sibling=sibling, max_depth=max_depth)):
                return _not_discovered(base)
            search_tree_sha, sha256, offline = observed.tree_sha, observed.raw_sha, observed.offline
        else:
            offline = discovered["source_status"] == "recorded_offline"
            sha256 = None if offline else discovered["recorded_source_sha256"]
        match, summary = project_file_continuation_evidence(path, source, sha256,
            max_manifest_bytes=max_manifest_bytes, offline=offline, figure_id=figure_id, saved_witness=saved_witness)
        require_same_source(source, search_tree_sha, offline=offline)
        if discovered is not None and (match is None
                or any(discovered[key] != match[key] for key in ("project_id", "generation", "figures"))):
            raise ValueError("The selected .sciplot file changed during continuation; find saved work again.")
        if match is None:
            return _not_discovered(base)
        matches = match
        if saved_witness is not None and (match["project_id"] != saved_witness["project_id"]
                or any(saved_witness not in row["saved_witnesses"] or row["read_only"] for row in match["figures"])):
            return _not_discovered(base)
        return _continue(base, path, match, summary, figure_id)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        code = getattr(exc, "reason_code", "saved_authority_changed")
        return {**base, "status": "blocked", "reason_code": code, "message": str(exc),
                **({"selected": matches} if matches is not None else {}),
                "next_step": {"action": "find_saved_work_again", "arguments": {
                    "source": str(source), "search_roots": [str(root) for root in root_list]}}}


def continue_witness(source: Path | None, witness: dict[str, Any], *,
                     target: Path | None, figure_id: str | None, resolve_roots: Callable[[Path], list[Path]],
                     max_depth: int, max_entries: int, max_manifest_bytes: int) -> dict[str, Any]:
    try:
        if set(witness) != {"project_id", "revision_token", "original"}:
            raise ValueError()
        token = RevisionToken.from_payload(witness["revision_token"])
        original = witness["original"]
        literal = Path(original["recorded_source"])
        if (set(original) != {"source_id", "recorded_source", "sha256"}
                or not isinstance(original["source_id"], str) or not original["source_id"]
                or not literal.is_absolute() or ".." in literal.parts
                or re.fullmatch(r"[a-f0-9]{64}", original["sha256"]) is None
                or not isinstance(witness["project_id"], str) or not witness["project_id"]):
            raise ValueError()
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise TaskControlError("invalid_saved_witness", "Use an exact saved witness returned by SciPlot.") from exc
    base: dict[str, Any] = {"kind": "sciplot_saved_work_continuation", "version": 1,
                            "ready_to_use": None, "readiness_evaluated": False}
    blocked = {**base, "status": "blocked", "reason_code": "saved_witness_not_current",
               "message": "The exact current saved figure and original could not be authenticated. No edit was started.",
               "next_step": {"action": "find_saved_work_again"}}
    roots = resolve_roots(source if source is not None else literal)
    if source is None and not any(literal.is_relative_to(root) for root in roots):
        return {**blocked, "reason_code": "saved_witness_source_scope_required",
                "message": "Include the previously authorized original folder or explicitly select that original; no source bytes were read."}
    issues = []

    def issue(path, error):
        issues.append({"path": str(path), "message": str(error)})

    if target is None:
        scan = scan_candidates(roots, literal, None, include_siblings=False, max_entries=max_entries,
                               max_depth=max_depth, max_record_bytes=max_manifest_bytes, issue=issue)
        paths, truncated = sorted(scan.project_files), scan.truncated
    else:
        chosen = canonical_path(target)
        paths = [chosen] if scoped_portable_target(chosen, roots, sibling=None, max_depth=max_depth) else []
        truncated = False
    matches = []
    for path in paths:
        try:
            if sealed_continuation_witness(path, literal, witness, max_manifest_bytes=max_manifest_bytes):
                matches.append(path)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            issue(path, exc)
    if truncated or issues or len(matches) > 1:
        return {**blocked, "status": "needs_selection", "reason_code": "saved_work_selection_required",
                "issues": issues[:10], "next_step": {"action": "select_saved_target",
                                                   "targets": list(map(str, matches))}}
    if not matches:
        return blocked
    chosen_source = canonical_path(source if source is not None else literal)
    if source is None and chosen_source != literal:
        return {**blocked, "reason_code": "saved_witness_source_changed"}
    observed = portable_source(chosen_source, observe_search_source(chosen_source))
    if (not observed.offline and observed.raw_sha != original["sha256"]
            or observed.offline and chosen_source != literal):
        return {**blocked, "reason_code": "saved_witness_source_changed",
                "query_source_identity": search_source_identity(observed)}
    return continue_portable({**base, "source": str(chosen_source)}, matches[0], roots, figure_id=figure_id or token.plot_id,
                             max_depth=max_depth, max_manifest_bytes=max_manifest_bytes, saved_witness=witness,
                             searched=observed)
