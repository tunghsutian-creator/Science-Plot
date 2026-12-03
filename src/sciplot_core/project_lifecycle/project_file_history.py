"""Bounded logical observation of one selected portable figure's retained revisions."""

from pathlib import Path
from typing import Any

from sciplot_core.plot_ir.figure_document import figure_spec

from .contracts import RevisionToken
from .errors import EngineError


def _axes(document: dict[str, Any]) -> list[dict[str, Any]]:
    spec = figure_spec(document)
    scales = {scale["id"]: scale for scale in spec["scales"]}
    return [{"view_id": view["id"],
             **{key: axis[key] for key in ("id", "side", "label", "visible", "label_visible")},
             **{key: scale[key] for key in ("dimension", "quantity", "unit")},
             **({"label_runs": axis["label_runs"]} if "label_runs" in axis else {})}
            for view in spec["views"] for axis in view["axes"]
            for scale in (scales[axis["scale_id"]],)]


def retained_history(owner: Any, current: RevisionToken, *, limit: int = 10,
                     before_revision: int | None = None, describe_axes: bool = False) -> dict[str, Any]:
    """Share the existing exact retained read with Expert; only Expert reports restore eligibility."""
    end = current.revision if before_revision is None else min(current.revision, before_revision)
    stop = max(0, end - limit)
    rows = []
    root = owner.attachment.root
    try:
        with owner.query_scope(root):
            for revision in range(end - 1, stop - 1, -1):
                document = owner.load_revision(root, revision)["document"]
                actual = RevisionToken.of(document)
                if (actual.plot_id, actual.authority, actual.revision) != (current.plot_id, current.authority, revision):
                    raise ValueError("The retained envelope does not belong to its indexed plot and revision.")
                same_science = actual.scientific_hash == current.scientific_hash
                same_presentation = actual.presentation_hash == current.presentation_hash
                row: dict[str, Any] = {"revision_token": actual.to_payload(), "same_science": same_science,
                                       "same_presentation": same_presentation}
                if describe_axes:
                    row["axes"] = _axes(document)
                else:
                    row["restorable"] = same_science and not same_presentation
                rows.append(row)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError("project_file_figure_unreadable", "The exact retained history is not readable in this project.",
                          action="check_project_file") from exc
    return {"status": "history", "revision_token": current.to_payload(), "history": rows,
            "next_before_revision": stop or None}


def project_file_history(path: Path, figure_id: str | None, description: dict[str, Any]) -> dict[str, Any]:
    from .project_file_summary import project_file_read_session, saved_project_file_figure

    with project_file_read_session(path, logical=True) as session, session.store._validation_window():
        if description["expected_project_id"] != session.project_id:
            raise EngineError("project_file_identity_conflict", "Open the same project selected for this history.",
                              action="project.open")
        if figure_id is None:
            raise EngineError("project_file_revision_figure_required", "Pass the exact plot ID selected for history.",
                              action="project.open")
        owner, document = saved_project_file_figure(session, figure_id, exact_plot_id=True, logical=True)
        current = RevisionToken.of(document)
        if RevisionToken.from_payload(description["expected_revision"]) != current:
            raise EngineError("project_file_revision_conflict", "The current figure does not match the history selection. Reopen it first.",
                              action="project.open", target=str(session.path), figure_id=figure_id)
        before = description.get("before_revision")
        if before is not None and before > current.revision:
            raise EngineError("project_file_history_cursor_invalid", "Use the next_before_revision returned by this exact history.")
        history = retained_history(owner, current, limit=description.get("limit", 10), before_revision=before,
                                   describe_axes=True)
        if not session.matches_path(session.path):
            raise EngineError("project_file_open_conflict", "The project changed during the history read. Reopen it first.",
                              action="project.open", target=str(session.path), figure_id=figure_id)
        return {**history, "kind": "sciplot_project_file_history", "version": 1, "read_only": True,
                "project_file": str(session.path), "project_id": session.project_id, "plot_id": current.plot_id,
                "generation": session.opened_generation, "current_axes": _axes(document)}
