"""Observe one portable saved-work authority and its exact archived originals."""

from pathlib import Path
from typing import Any, NamedTuple

from sciplot_core.plot_engine.managed_state import read_canonical
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSession, project_file_has_member_hash
from sciplot_core.project_lifecycle.project_file_catalog import (
    project_file_read_session, saved_project_file_entries, saved_project_file_figure,
)
from sciplot_core.project_lifecycle.project_file_summary import _summarize
from sciplot_core.project_store import locators


class _MatchedFigure(NamedTuple):
    row: dict[str, Any]
    document: dict[str, Any]
    owner: AttachedProjectRepository


def _missing(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def _source_matches(session: ProjectFileSession, document: dict[str, Any], source: Path,
                    sha256: str | None, offline: bool) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    with session.store._checked_locked() as (io, current, _checked):
        for item in document["scientific"]["data_sources"]:
            recorded, version, alias = item["path"], item["sha256"], item["source_id"]
            same_path = recorded == str(source)
            if not (same_path if offline else version == sha256):
                continue
            identity, _, _ = locators.source_entry(io, current, recorded, expected_sha256=version, source_id=alias)
            result.append({"source_id": identity, "source_alias": alias, "recorded_source": recorded, "sha256": version,
                           "digest_domain": "archived_original_file_bytes",
                           "source_relation": ("recorded_offline" if offline else "recorded_path" if same_path
                                               else "same_content_other_path")})
    return result


def _matched_figures(session: ProjectFileSession, source: Path, sha256: str | None,
                     offline: bool) -> list[_MatchedFigure]:
    from sciplot_core.project_lifecycle.project_file_source_usage import (
        find_portable_history, read_portable_history_bindings,
    )

    entries = saved_project_file_entries(session, logical=True)
    snapshot = session.store.observe_members((), generation=session.opened_generation, projection=False).selected
    if not any((entry["locator"] == str(source) if offline else version == sha256)
               for versions in snapshot["sources"].values() for version, entry in versions.items()):
        return []

    def match_sources(document: dict[str, Any]) -> list[dict[str, Any]]:
        return _source_matches(session, document, source, sha256, offline)

    figures: list[_MatchedFigure] = []
    history_bindings = None
    for entry in entries:
        owner, head = saved_project_file_figure(session, entry["plot_id"], exact_plot_id=True,
                                               entries=[entry], logical=True, envelope=True)
        current = head["document"]
        sources = match_sources(current)
        if not sources:
            if history_bindings is None:
                history_bindings = read_portable_history_bindings(session)
            observations = find_portable_history(session, owner, current,
                bindings=history_bindings.get(entry["plot_id"], ()), match_sources=match_sources)
        else:
            with repository_scope(owner):
                if read_canonical(head["binding"]) != current:
                    raise EngineError("project_file_figure_unreadable", "The saved model differs from its committed figure.")
            observations = [(current, sources)]
        if not observations:
            continue
        pending = owner.active(owner.attachment.root)
        phase = pending["phase"] if pending and pending["phase"] not in {"complete", "rejected"} else None
        latest = RevisionToken.of(current)
        for document, observed in observations:
            token = RevisionToken.of(document)
            historic = token != latest
            figures.append(_MatchedFigure(
                {"figure_id": entry["figure_id"],
                 **{key: document[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")},
                 "revision_token": token.to_payload(), "current_revision_token": latest.to_payload(),
                 "match_kind": "historical" if historic else "current", "read_only": historic,
                 "continuation_available": phase is None, "pending": {"phase": phase} if phase else None,
                 "source_matches": observed,
                 "saved_witnesses": [{"project_id": session.project_id, "revision_token": token.to_payload(),
                                      "original": {"source_id": identity, "recorded_source": locator, "sha256": raw}}
                                     for identity, locator, raw in dict.fromkeys(
                                         (match["source_id"], match["recorded_source"], match["sha256"])
                                         for match in observed if not historic)],
                 "open_arguments": {"target": str(session.path), "figure_id": token.plot_id,
                     "description": {"scope": "summary", "expected_project_id": session.project_id,
                                     "expected_revision": token.to_payload()}}},
                document, owner))
    return figures


def _receipt(session: ProjectFileSession, source: Path, figures: list[_MatchedFigure],
             offline: bool) -> dict[str, Any]:
    matches = [match for figure in figures for match in figure.row["source_matches"]]
    recorded = min(matches, key=lambda match: (match["recorded_source"] != str(source), match["recorded_source"]))
    versions = {item["sha256"] for item in matches if item["recorded_source"] == recorded["recorded_source"]}
    available = any(figure.row["continuation_available"] for figure in figures)
    return {"target": str(session.path), "kind": "project_file",
            "state": "saved_project" if available else "project_file_pending",
            "authority": "sciplot_project_file", "project_id": session.project_id,
            "generation": session.opened_generation, "figures": [item.row for item in figures],
            "figure_selection_required": len(figures) > 1, "source_status": "recorded_offline" if offline else "live",
            "source_relation": recorded["source_relation"], "recorded_source": recorded["recorded_source"],
            "recorded_source_sha256": next(iter(versions)) if len(versions) == 1 else None,
            "continuation_available": available, "ready_to_use": None, "readiness_evaluated": False}


def _observe(path: Path, source: Path, sha256: str | None, *, max_manifest_bytes: int,
             offline: bool, summarize: bool, figure_id: str | None = None,
             saved_witness: dict[str, Any] | None = None, sealed_only: bool = False
             ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if not sealed_only and ((offline and (sha256 is not None or not _missing(source))) or (not offline and sha256 is None)):
        return None, None
    if not project_file_has_member_hash(path, sha256, max_manifest_bytes=max_manifest_bytes):
        return None, None
    with project_file_read_session(path, logical=True) as session:
        with session.store._validation_window():
            figures = _matched_figures(session, source, sha256, offline)
            if saved_witness is not None:
                figures = [item for item in figures if saved_witness in item.row["saved_witnesses"]]
            if not figures:
                return None, None
            chosen = [item for item in figures if figure_id in (None, item.row["plot_id"], item.row["figure_id"])]
            current = None
            if summarize and len(chosen) == 1 and chosen[0].row["continuation_available"]:
                selected = chosen[0]
                historic = selected.row["read_only"]
                current = _summarize(session, selected.document, owner=selected.owner, observation_only=historic)
                if historic:
                    current.update(observation_revision=selected.row["revision_token"],
                                   current_revision=selected.row["current_revision_token"])
        if not session.matches_path(session.path, exact=True):
            raise EngineError("project_file_open_conflict", "The matched .sciplot changed while reading it. Find it again.")
        if offline and not sealed_only and not _missing(source):
            raise EngineError("source_changed_during_continuation", "The recorded original became available while reading it. Find saved work again.")
        return _receipt(session, source, figures, offline), current


def project_file_evidence(path: Path, source: Path, sha256: str | None, *, max_manifest_bytes: int,
                          offline: bool = False) -> dict[str, Any] | None:
    return _observe(path, source, sha256, max_manifest_bytes=max_manifest_bytes, offline=offline, summarize=False)[0]


def project_file_continuation_evidence(path: Path, source: Path, sha256: str | None, *, max_manifest_bytes: int,
                                      offline: bool = False, figure_id: str | None = None,
                                      saved_witness: dict[str, Any] | None = None
                                      ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Resolve existing checked summary inside the very same exact archive session."""
    return _observe(path, source, sha256, max_manifest_bytes=max_manifest_bytes, offline=offline,
                    summarize=True, figure_id=figure_id, saved_witness=saved_witness)


def sealed_continuation_witness(path: Path, source: Path, witness: dict[str, Any], *,
                                max_manifest_bytes: int) -> bool:
    """Authenticate the source locator in the archive before touching the original."""
    match, _ = _observe(path, source, None, max_manifest_bytes=max_manifest_bytes, summarize=False,
                        offline=True, saved_witness=witness, sealed_only=True)
    return match is not None and match["project_id"] == witness["project_id"]
