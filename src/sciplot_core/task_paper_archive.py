"""Deliver an explicit ordered set from one already-sealed standalone archive."""
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from stat import S_ISDIR
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.delivery import native_snapshot
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.managed_application import managed_task_application
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_handoff import project_file_handoff
from sciplot_core.project_lifecycle.project_file_summary import (
    project_file_read_session, saved_project_file_entries, saved_project_file_figure,
)
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_paper_contract import paper_stem

ARCHIVE_PAPER = "sciplot_task_paper_archive_selection"
_SelectedFigure = tuple[tuple[ProjectFileSession, AttachedProjectRepository, dict[str, Any]], dict[str, Any]]


def _overlap(left: Path, right: Path) -> bool:
    return left.is_relative_to(right) or right.is_relative_to(left)


def require_archive_paper_locations(root: Path, request: dict[str, Any]) -> None:
    out, archive = Path(request["out"]), Path(request["project_file"])
    if _overlap(root, out) or any(_overlap(path, archive) for path in (root, out)):
        raise TaskControlError("paper_path_overlap", "Use separate locations for the archive, paper checkpoint and new output.")
    for path in (root, out):
        require_data_destination(path)


def _selection(session: ProjectFileSession, request: dict[str, Any], root: Path) -> list[_SelectedFigure]:
    if session.project_id != request["expected_project_id"]:
        raise TaskControlError("paper_selection_changed", "This path no longer identifies the selected .sciplot project.")
    entries = saved_project_file_entries(session)
    selected = []
    for order, item in enumerate(request["items"], 1):
        owner, document = saved_project_file_figure(session, item["plot_id"], exact_plot_id=True, entries=entries)
        token = RevisionToken.of(document).to_payload()
        if token != item["expected_revision"]:
            raise TaskControlError("paper_selection_changed", "A selected plot changed; use its exact current revision in a new selection.")
        sources = []
        for source in document["scientific"]["data_sources"]:
            # This locator is a recorded name. Native handoff reads its sealed archive version, not this path.
            locator = Path(source["path"])
            if any(_overlap(path, locator) for path in (root, Path(request["out"]))):
                raise TaskControlError("paper_source_overlap", "The paper locations overlap a selected original data locator.")
            sources.append({key: source[key] for key in ("source_id", "sha256")})
        selected.append(((session, owner, document), {
            "order": order, "label": item["label"], "stem": paper_stem(order, item),
            "plot_id": item["plot_id"], "revision_token": token, "source_versions": sources,
            "formats": item["formats"],
        }))
    return selected


def _current(request: dict[str, Any], root: Path) -> None:
    with project_file_read_session(Path(request["project_file"])) as session:
        _selection(session, request, root)


def _directory_identity(path: Path) -> list[int]:
    info = path.lstat()
    if not S_ISDIR(info.st_mode):
        raise ValueError("The selected output is not its original directory.")
    return [info.st_dev, info.st_ino]


def _installed(out: Path, witness: dict[str, Any] | None) -> bool:
    try:
        return bool(witness and _directory_identity(out) == witness["directory_identity"]
                    and native_snapshot.installed_snapshot_matches(out, witness["files"],
                                                                    pending_candidate=Path(witness["path"])))
    except (OSError, ValueError):
        return False


def inspect_archive_paper(root: Path, state: dict[str, Any], *, current: bool | None = None) -> dict[str, Any]:
    request, witness = state["request"], state.get("publication")
    out = Path(request["out"])
    delivery = _installed(out, witness)
    error = state.get("blocker")
    if current is None:
        try:
            _current(request, root)
            current = True
        except (OSError, ValueError) as exc:
            current = False
            error = {"reason_code": "paper_selection_changed", "message": str(exc)}
    if (out.exists() and not delivery) or (state["status"] == "complete" and not delivery):
        error = {"reason_code": "paper_delivery_changed", "message": "The selected delivery is missing or changed; nothing was replaced."}
    ready = current and delivery
    return {"kind": ARCHIVE_PAPER, "version": 1,
            "paper_dir": str(root), "title": request["title"], "out": str(out),
            "recorded_status": state["status"], "status": "complete" if ready else "blocked" if error else "pending",
            "ready_to_use": ready, "source_versions_current": current, "delivery_current": delivery,
            "result_scope": "frozen_selected_archive_revisions",
            **({"blocker": error} if error and not ready else {}),
            **({"result": witness["result"]} if witness and delivery else {}),
            "next_step": {"action": "review_selected_exports_and_deliver" if ready else "inspect_and_retry_exact_selection",
                          "paper_dir": str(root)},
            "model_calls_by_sciplot": 0, "journal_acceptance_evaluated": False}


def _stage_figures(stage: Path, work: Path, selected: list[_SelectedFigure], out: Path,
                   project_id: str) -> list[dict[str, Any]]:
    results = []
    with closing(managed_task_application()) as service:
        for selection, item in selected:
            session, _owner, _document = selection
            stem, token = item["stem"], item["revision_token"]
            formats = item["formats"]
            visual = [value for value in formats if value != "plotted_csv"]
            artifacts = {}
            for subset in ([visual] if visual else []) + ([["plotted_csv"]] if "plotted_csv" in formats else []):
                handoff = project_file_handoff(service, session.path,
                    {"output_dir": str(work / f"{stem}-{subset[0]}"), "plot_id": token["plot_id"],
                     "revision": token["revision"], "expected_project_id": project_id,
                     "expected_revision": token, "formats": subset}, selection=selection)
                if {record["format"] for record in handoff["exports"]} != set(subset):
                    raise TaskControlError("paper_export_incomplete", "The archive exporter did not deliver the selected formats.")
                for record in handoff["exports"]:
                    source = Path(record["path"])
                    kind = record["format"]
                    name = stem + (".pdf" if kind == "pdf" else "_300dpi.tiff" if kind == "tiff_300" else f"_data_{source.name}")
                    native_snapshot.copy_sealed_file(source, stage / name, record["sha256"])
                    artifacts.setdefault(kind, []).append({**record, "path": str(out / name), "relative_path": name})
            results.append({**item, "exports": [record for fmt in formats for record in artifacts[fmt]]})
    return results


def execute_archive_paper(root: Path, state: dict[str, Any], *, checkpoint: Callable[[], None]) -> dict[str, Any]:
    request = state["request"]
    require_archive_paper_locations(root, request)
    out, archive = Path(request["out"]), Path(request["project_file"])
    if out.exists() or state["status"] == "complete":
        status = inspect_archive_paper(root, state)
        if status["ready_to_use"] and state["status"] != "complete":
            state["status"] = "complete"
            state.pop("blocker", None)
            checkpoint()
            status["recorded_status"] = "complete"
        return status
    with project_file_read_session(archive) as session:
        selected = _selection(session, request, root)
        state["status"] = "pending"
        state.pop("blocker", None)
        checkpoint()
        out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".sciplot-paper-", dir=out.parent) as temporary:
            work = Path(temporary)
            candidate = work / "figures"
            candidate.mkdir()
            items = _stage_figures(candidate, work, selected, out, session.project_id)
            result = {"path": str(out), "project_id": session.project_id, "project_file": str(archive), "items": items,
                      "plotted_csv_scope": "Scientific layer inputs; not original raw source files."}

            def freeze(files: dict[str, str]) -> None:
                state["publication"] = {"path": str(candidate), "directory_identity": _directory_identity(candidate),
                                        "files": files, "result": result}
                checkpoint()

            def validate() -> None:
                # If another legitimate operation changed only a sibling, the selected revision tokens still decide.
                if not session.matches_path(archive):
                    _current(request, root)

            assembled = {record["relative_path"]: record["sha256"] for item in items for record in item["exports"]}
            native_snapshot.publish_snapshot(candidate, out, assembled=assembled, freeze=freeze, validate=validate)
    state["status"] = "complete"
    checkpoint()
    return inspect_archive_paper(root, state, current=True)
