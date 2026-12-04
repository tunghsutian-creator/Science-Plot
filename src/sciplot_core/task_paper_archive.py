"""Deliver an explicit ordered set from one already-sealed standalone archive."""
from collections.abc import Callable
from contextlib import closing, suppress
from pathlib import Path
import shutil
from stat import S_ISDIR
from tempfile import TemporaryDirectory, mkdtemp
from typing import Any

from sciplot_core.delivery import native_snapshot
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.managed_application import managed_task_application
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_summary import (
    project_file_read_session, saved_project_file_entries, saved_project_file_figure,
)
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_paper_contract import paper_stem
from sciplot_core.task_paper_archive_evidence import (
    paths_overlap, plot_inputs, portfolio_selection, stage_fresh_portfolio, stage_portfolio,
    stage_figure as _stage_figure,
)

ARCHIVE_PAPER = "sciplot_task_paper_archive_selection"
_SelectedFigure = tuple[tuple[ProjectFileSession, AttachedProjectRepository, dict[str, Any]], dict[str, Any]]


def require_archive_paper_locations(root: Path, request: dict[str, Any]) -> None:
    out, archive = Path(request["out"]), Path(request["project_file"])
    if paths_overlap(root, out) or any(paths_overlap(path, archive) for path in (root, out)):
        raise TaskControlError("paper_path_overlap", "Use separate locations for the archive, paper checkpoint and new output.")
    for path in (root, out):
        require_data_destination(path)


def _selection(session: ProjectFileSession, request: dict[str, Any], root: Path, *, logical: bool) -> list[_SelectedFigure]:
    if session.project_id != request["expected_project_id"]:
        raise TaskControlError("paper_selection_changed", "This path no longer identifies the selected .sciplot project.")
    entries = saved_project_file_entries(session, logical=logical)
    selected = []
    for order, item in enumerate(request["items"], 1):
        owner, document = saved_project_file_figure(session, item["plot_id"], exact_plot_id=True, entries=entries, logical=logical)
        from sciplot_core.panel_assembly.archive_selection import require_current_measurements

        require_current_measurements(session, owner, document)
        token = RevisionToken.of(document).to_payload()
        if token != item["expected_revision"]:
            raise TaskControlError("paper_selection_changed", "A selected plot changed; use its exact current revision in a new selection.")
        sources = plot_inputs(document, root, Path(request["out"]))
        selected.append(((session, owner, document), {
            "order": order, "label": item["label"], "stem": paper_stem(order, item),
            "plot_id": item["plot_id"], "revision_token": token, "source_versions": sources,
            "formats": item["formats"],
        }))
    return selected


def _current(request: dict[str, Any], root: Path, archive: Path | None = None) -> None:
    if archive is not None:
        request = {**request, "project_file": str(canonical_path(archive))}
        require_archive_paper_locations(root, request)
    with project_file_read_session(Path(request["project_file"]),logical=True) as session, session.archive_read_scope():
        if request.get("mode") == "review":
            portfolio_selection(session, request, root)
        else:
            _selection(session, request, root, logical=True)


def _directory_identity(path: Path) -> list[int]:
    info = path.lstat()
    if not S_ISDIR(info.st_mode):
        raise ValueError("The selected output is not its original directory.")
    return [info.st_dev, info.st_ino]


def _installed(out: Path, witness: dict[str, Any] | None, *, flat=False) -> bool:
    try:
        return bool(witness and _directory_identity(out) == witness["directory_identity"]
                    and (not flat or {entry.name for entry in out.iterdir()} == set(witness["files"]))
                    and native_snapshot.installed_snapshot_matches(out, witness["files"],
                                                                    pending_candidate=Path(witness["path"])))
    except (OSError, ValueError):
        return False


def inspect_archive_paper(root: Path, state: dict[str, Any], *, current: bool | None = None) -> dict[str, Any]:
    request, witness = state["request"], state.get("publication")
    if request.get("mode") == "review":
        return inspect_portfolio(root, state, current=current)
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



def _stage_figures(stage: Path, selected: list[_SelectedFigure], out: Path,
                   project_id: str) -> list[dict[str, Any]]:
    with closing(managed_task_application()) as service:
        return [_stage_figure(service, selection, item, out, project_id, stage) for selection, item in selected]


def _publication(candidate, out, archive, project_id, items, *, observed=None):
    exports = [record for item in items for record in item["exports"]]
    files = {record["relative_path"]: record["sha256"] for record in exports}
    if len(files) != len(exports):
        raise TaskControlError("paper_export_incomplete", "Selected publication names collide.")
    if observed is None:
        native_snapshot.require_inventory(candidate, files)
    elif files != observed:
        raise TaskControlError("paper_export_incomplete", "The prepared delivery differs from the selected artifact list.")
    return {"path": str(candidate), "directory_identity": _directory_identity(candidate), "files": files,
            "result": {"path": str(out), "project_id": project_id, "project_file": str(archive), "items": items,
                       "plotted_csv_scope": "Scientific layer inputs; not original raw source files."}}


def _sealed_candidate(state, *, verify=True):
    witness = state["publication"]
    candidate, out = Path(witness["path"]), Path(state["request"]["out"])
    if (candidate.name != "delivery" or candidate.parent.parent != out.parent
            or not candidate.parent.name.startswith(".sciplot-paper-review-")
            or canonical_path(candidate) != candidate
            or _directory_identity(candidate) != witness["directory_identity"]):
        raise TaskControlError("paper_review_changed", "The private reviewed directory changed; nothing was published.")
    if verify:
        try:
            if {entry.name for entry in candidate.iterdir()} != set(witness["files"]):
                raise ValueError("The exact flat publication has additional or missing entries.")
            native_snapshot.require_inventory(candidate, witness["files"])
        except (OSError, ValueError) as exc:
            raise TaskControlError("paper_review_changed", "The reviewed artifacts changed; nothing was published.") from exc
    return candidate


def _selection_error(exc):
    """Keep exact sealed-page diagnostics when a paper check refuses selection."""
    from sciplot_core.project_lifecycle.project_file_comparison_dependencies import PENDING

    code = PENDING if getattr(exc, "reason_code", None) == PENDING else "paper_selection_changed"
    error = TaskControlError(code,str(exc))
    error.issues = getattr(exc,"issues",None)
    error.repair = getattr(exc,"repair",None)
    return error


def inspect_portfolio(root, state, *, current=None, archive=None):
    request, witness = state["request"], state.get("publication")
    out = Path(request["out"])
    delivered = _installed(out, witness, flat=True)
    status, error = state["status"], state.get("blocker")
    if current is None:
        try:
            _current(request, root, archive)
            current = True
        except (OSError, ValueError, RuntimeError) as exc:
            current = False
            if not delivered and status != "cancelled":
                from sciplot_core.task_error_feedback import exception_feedback

                problem = _selection_error(exc)
                error = {"reason_code":problem.reason_code,**exception_feedback(problem)}
                if problem.repair is not None:
                    error["repair"] = problem.repair
                status = "blocked"
    if delivered:
        status = "complete"
        error = None
    elif out.exists() or out.is_symlink() or status == "complete":
        status = "blocked"
        error = {"reason_code": "paper_delivery_changed", "message": "The approved delivery is missing or changed; nothing was replaced."}
    elif status == "needs_review":
        try:
            stage = _sealed_candidate(state)
        except (OSError, ValueError) as exc:
            status = "blocked"
            error = {"reason_code": "paper_review_changed", "message": str(exc)}
    result = {"kind": ARCHIVE_PAPER, "version": 1, "result_scope": "reviewed_paper_portfolio",
              "paper_dir": str(root), "title": request["title"], "out": str(out),
              "status": status, "recorded_status": state["status"], "ready_to_use": delivered,
              "source_versions_current": current, "delivery_current": delivered,
              "model_calls_by_sciplot": 0, "journal_acceptance_evaluated": False}
    if "review_id" in state:
        result["review_id"] = state["review_id"]
    if status == "quality_blocked":
        quality = state["quality"]
        result.update(quality_id=state["quality_id"], quality_issues=quality["issues"],
                      retained_items=[{key: row["result"][key] for key in ("label", "kind", "order")}
                                      for row in quality["items"]])
    if witness and "correction" in witness["result"]:
        result["correction"] = witness["result"]["correction"]
    if delivered:
        result["result"] = witness["result"]
        result["delivery_recovered"] = state["status"] != "complete"
    elif status == "needs_review":
        result["items"] = [{**item, "exports": [{**file, "path": str(stage / file["relative_path"])}
                                               for file in item["exports"]]} for item in witness["result"]["items"]]
        result["next_step"] = {"action": "approve_exact_paper_review", "paper_dir": str(root), "review_id": state["review_id"],
                               **({"project_file": str(archive)} if archive is not None else {})}
    if error:
        result["blocker"] = error
    return result


def _review_portfolio(root, state, checkpoint):
    request = state["request"]
    out, archive = Path(request["out"]), Path(request["project_file"])
    if state["status"] in {"needs_review", "quality_blocked", "cancelled", "complete"} or out.exists() or out.is_symlink():
        return inspect_portfolio(root, state)
    from sciplot_core.task_paper_prior_issue import select_prior_items

    with project_file_read_session(archive) as session:
        with session.store._validation_window():
            selected,correction = portfolio_selection(session,request,root,native_evidence=True)
        adoptions = select_prior_items(request,selected,root)
        out.parent.mkdir(parents=True, exist_ok=True)
        working = Path(mkdtemp(prefix=".sciplot-paper-review-", dir=out.parent))
        candidate = working / "delivery"
        try:
            candidate.mkdir()
            from sciplot_core.task_paper_quality import block_witness, enabled, retained

            quality = {"minimum": request.get("minimum_raster_ppi"), "issues": [], "placements": {}} if enabled(request) else None
            if quality is None:
                items = stage_portfolio(candidate, selected, out, session, adoptions, stage_figure=_stage_figure)
            else:
                kept = retained(root, request, candidate, selected, _sealed_candidate)
                fresh = [row for row in selected if row[2]["order"] not in kept]
                kept.update((row["order"], {**row, "artifact_origin": {"kind": "native"}})
                            for row in stage_fresh_portfolio(candidate, fresh, out, session, stage_figure=_stage_figure, quality=quality))
                items = [kept[row[2]["order"]] for row in selected if row[2]["order"] in kept]
            witness = _publication(candidate,out,archive,session.project_id,items)
            if correction is not None:
                witness["result"]["correction"] = correction
            if not session.matches_path(archive, exact=True):
                _current(request, root)
            if quality is not None and quality["issues"]:
                evidence = block_witness(witness, selected, items, quality["issues"])
                state.update(quality=evidence, quality_id=canonical_json_sha256([request, evidence]),
                             status="quality_blocked")
            else:
                state.update(publication=witness, review_id=canonical_json_sha256([request, witness]),
                             status="needs_review")
            state.pop("blocker", None)
            checkpoint()
        except BaseException:
            shutil.rmtree(working)
            raise
    return inspect_portfolio(root, state, current=True)


def _require_review_id(state, review_id):
    if (state["request"].get("mode") != "review" or state.get("review_id") != review_id
            or canonical_json_sha256([state["request"], state.get("publication")]) != review_id):
        raise TaskControlError("paper_review_changed", "Use this paper checkpoint's exact review ID.")


def _discard_empty_review_workspace(candidate: Path) -> None:
    # Some native emitters keep an empty logs folder next to their sealed stage.
    # Cleanup cannot turn a completed atomic install into an apparent failure.
    with suppress(OSError):
        (candidate.parent / "logs").rmdir()
    with suppress(OSError):
        candidate.parent.rmdir()


def approve_portfolio(root, state, review_id, *, archive, checkpoint):
    _require_review_id(state, review_id)
    out, witness = Path(state["request"]["out"]), state["publication"]
    if _installed(out, witness, flat=True):
        existing = inspect_portfolio(root, state, archive=archive)
        if state["status"] != "complete":
            _discard_empty_review_workspace(Path(witness["path"]))
            state["status"] = "complete"
            checkpoint()
        return existing
    if state["status"] != "needs_review":
        raise TaskControlError("paper_review_changed", "This paper checkpoint is not awaiting approval.")
    if out.exists() or out.is_symlink():
        raise TaskControlError("paper_output_exists", "The requested destination is occupied; nothing was replaced.")
    candidate = _sealed_candidate(state)
    validated = False

    def validate_at_adoption():
        nonlocal validated
        if not validated:
            try:
                _current(state["request"], root, archive)
            except (OSError, ValueError, RuntimeError) as exc:
                raise _selection_error(exc) from exc
            validated = True

    def freeze_exact_publication(files):
        if files != witness["files"] or {entry.name for entry in candidate.iterdir()} != set(files):
            raise TaskControlError("paper_review_changed", "The reviewed artifacts changed; nothing was published.")

    # Reviewer bytes already live in paper.json. Verify current selected identities at
    # the adoption boundary, and after rename verify only the installed byte inventory.
    try:
        native_snapshot.publish_snapshot(candidate, out, assembled=witness["files"],
                                         freeze=freeze_exact_publication, validate=validate_at_adoption)
    except FileExistsError as exc:
        raise TaskControlError("paper_output_exists", "The requested destination became occupied; nothing was replaced.") from exc
    except OSError as exc:
        if _installed(out, witness, flat=True):
            raise TaskControlError("paper_delivery_unconfirmed", "Inspect the same review to recover the exact installed delivery.") from exc
        raise TaskControlError("paper_install_failed", "The approved export could not be installed. No destination was replaced.") from exc
    _discard_empty_review_workspace(candidate)
    state["status"] = "complete"
    checkpoint()
    return inspect_portfolio(root, state, current=True)


def cancel_portfolio(root, state, review_id, *, checkpoint):
    if state["status"] == "quality_blocked":
        witness = state["quality"]
        if state.get("quality_id") != review_id or canonical_json_sha256([state["request"], witness]) != review_id:
            raise TaskControlError("paper_quality_changed", "Use this checkpoint's exact quality ID.")
        candidate = _sealed_candidate({**state, "publication": witness}, verify=False)
        shutil.rmtree(candidate)
        _discard_empty_review_workspace(candidate)
        state["status"] = "cancelled"
        checkpoint()
        return inspect_portfolio(root, state)
    _require_review_id(state, review_id)
    out = Path(state["request"]["out"])
    if _installed(out, state["publication"], flat=True):
        return inspect_portfolio(root, state)
    if state["status"] == "needs_review":
        candidate = _sealed_candidate(state, verify=False)
        shutil.rmtree(candidate)
        _discard_empty_review_workspace(candidate)
        state["status"] = "cancelled"
        checkpoint()
    return inspect_portfolio(root, state)

def execute_archive_paper(root: Path, state: dict[str, Any], *, checkpoint: Callable[[], None]) -> dict[str, Any]:
    request = state["request"]
    require_archive_paper_locations(root, request)
    if request.get("mode") == "review":
        return _review_portfolio(root, state, checkpoint)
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
        selected = _selection(session, request, root, logical=False)
        state["status"] = "pending"
        state.pop("blocker", None)
        checkpoint()
        out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".sciplot-paper-", dir=out.parent) as temporary:
            candidate = Path(temporary) / "figures"
            candidate.mkdir()
            items = _stage_figures(candidate, selected, out, session.project_id)
            assembled = {record["relative_path"]: record["sha256"] for item in items for record in item["exports"]}

            def freeze(files: dict[str, str]) -> None:
                state["publication"] = _publication(candidate, out, archive, session.project_id, items, observed=files)
                checkpoint()

            def validate() -> None:
                # If another legitimate operation changed only a sibling, the selected revision tokens still decide.
                if not session.matches_path(archive):
                    _current(request, root)

            native_snapshot.publish_snapshot(candidate, out, assembled=assembled, freeze=freeze, validate=validate)
    state["status"] = "complete"
    checkpoint()
    return inspect_archive_paper(root, state, current=True)
