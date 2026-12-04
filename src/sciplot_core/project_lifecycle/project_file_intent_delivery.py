"""Keep the prepared local output separate from its one portable edit save."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, NamedTuple

from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.delivery.native_snapshot import require_inventory
from sciplot_core.native_process import NativeRuntimeChanged
from sciplot_core.plot_engine.legend_intent import ordinary_line_view
from sciplot_core.plot_ir.figure_document import figure_spec

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .errors import EngineError
from sciplot_core.foundation.canonical_paths import directory_identity

from .figure_handoff import FigureInstall, _handoff_location, _installed_matches
from .project_file import ProjectFileSession
from .project_file_handoff import prepare_project_file_handoff

if TYPE_CHECKING:
    from .managed_application import ManagedPlotApplication


def require_intent_delivery(session: ProjectFileSession, document: dict[str, Any],
                            selection: dict[str, Any]) -> dict[str, Any]:
    """Use the existing selected destination and science checks even during a plan."""
    if ordinary_line_view(document, figure_spec(document)) is None:
        raise EngineError("plot_intent_delivery_unsupported",
                          "Select one plain ordinary XY figure for this exact axis-label delivery.")
    if "source_data" in selection["formats"]:
        from sciplot_core.panel_assembly.archive_source_data import require_figure_source_data

        require_figure_source_data(document)
    out = _handoff_location({
        **selection, "plot_id": document["plot_id"], "revision": document["revision"] + 1,
        "formats": [item for item in selection["formats"] if item != "source_data"],
    }, allow_existing=False, prepared=False)
    if out.is_relative_to(session.path):
        raise EngineError("figure_handoff_output_overlap", "Choose a fresh output folder outside the project file.")
    return {**selection, "output_dir": str(out)}


class StagedIntentDelivery(NamedTuple):
    stage: Path
    expected: FigureInstall


def stage_intent_delivery(service: "ManagedPlotApplication", session: ProjectFileSession,
                          owner: AttachedProjectRepository, document: dict[str, Any],
                          selection: dict[str, Any], stack: ExitStack) -> StagedIntentDelivery:
    token = RevisionToken.of(document)
    try:
        workspace = Path(stack.enter_context(TemporaryDirectory(
            prefix=".sciplot-edit-delivery-", dir=Path(selection["output_dir"]).parent)))
        stage = workspace / "figure"
        stage.mkdir()
        result = prepare_project_file_handoff(service, (session, owner, document), {
            **selection, "plot_id": token.plot_id, "revision": token.revision,
            "expected_project_id": session.project_id, "expected_revision": token.to_payload(),
        }, stage, pending_edit=True)
        require_inventory(stage, {Path(record["path"]).name: record["sha256"] for record in result["exports"]})
        return StagedIntentDelivery(stage, {"directory_identity": directory_identity(stage, error="The selected output is no longer a real directory."),
                                           "revision_token": token.to_payload(), "result": result})
    except (OSError, ValueError, RuntimeError) as exc:
        reason = getattr(exc, "reason_code", "figure_handoff_publication_unready")
        if isinstance(exc, NativeRuntimeChanged):
            reason = "native_runtime_changed"
        raise EngineError("plot_intent_delivery_unprepared",
                          "The selected output could not be verified. The edit and output were not saved.",
                          action="plan_again", delivery_error=reason) from exc


def _delivery_outcome(token: RevisionToken, selection: dict[str, Any],
                      expected: FigureInstall, *, path: Path, project_id: str,
                      failed: str | None = None) -> dict[str, Any]:
    out = Path(selection["output_dir"])
    result = expected["result"]
    if (result["output_dir"] == str(out) and result["project_id"] == project_id
            and (result["plot_id"], result["revision"]) == (token.plot_id, token.revision)
            and {record["format"] for record in result["exports"]} == set(selection["formats"])
            and all(Path(record["path"]).parent == out for record in result["exports"])
            and _installed_matches(out, token, result, expected)):
        return {**result, "project_file": str(path), "plot": str(path)}
    if failed == "figure_handoff_destination_exists":
        status = "not_delivered"
    else:
        try:
            out.lstat()
        except FileNotFoundError:
            status = "not_delivered"
        except OSError:
            status = "unconfirmed"
        else:
            status = "unconfirmed"
    reason = failed or ("figure_handoff_install_changed" if status == "unconfirmed" else "figure_handoff_not_installed")
    return {"status": status, "ready_to_use": False, "output_dir": str(out), "reason_code": reason,
            "next_step": {"action": "plot.export", "plot": str(path), "choose_new_output_dir": True,
                          "handoff": {"plot_id": token.plot_id, "revision": token.revision,
                                      "expected_revision": token.to_payload(), "expected_project_id": project_id,
                                      "formats": selection["formats"], "saved_revision": True}}}


def inspect_intent_delivery(session: ProjectFileSession, journal: dict[str, Any]) -> dict[str, Any]:
    expected = journal.get("selected_intent_delivery")
    selection = journal.get("normalized_command", {}).get("original_request", {}).get("delivery")
    if selection is None or expected is None:
        return {}
    return {"delivery": _delivery_outcome(RevisionToken.of(journal["document"]), selection, expected,
                                          path=session.path, project_id=session.project_id)}


def publish_intent_delivery(session: ProjectFileSession, staged: StagedIntentDelivery,
                            selection: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    """The archive CAS is already confirmed. Never touch an existing delivery."""
    out = Path(selection["output_dir"])
    result = staged.expected["result"]
    failed = None
    try:
        if not session.matches_path(session.path, exact=True):
            failed = "figure_handoff_archive_changed"
        else:
            require_inventory(staged.stage, {Path(record["path"]).name: record["sha256"] for record in result["exports"]})
            if directory_identity(staged.stage, error="The selected output is no longer a real directory.") != staged.expected["directory_identity"]:
                failed = "figure_handoff_publication_changed"
            else:
                install_new_delivery(staged.stage, out)
    except FileExistsError:
        failed = "figure_handoff_destination_exists"
    except (OSError, ValueError, RuntimeError):
        # This cannot undo the confirmed edit. The exact output may still be
        # installed if only the success acknowledgement was lost.
        failed = "figure_handoff_install_failed"
    return _delivery_outcome(RevisionToken.of(document), selection, staged.expected,
                             path=session.path, project_id=session.project_id, failed=failed)
