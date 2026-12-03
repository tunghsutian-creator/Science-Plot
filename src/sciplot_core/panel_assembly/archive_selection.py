"""Exact figure and page source witnesses held by one read-only archive session."""

from pathlib import Path
from typing import Any, NamedTuple

from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_summary import (
    observe_project_file_revision, saved_project_file_entries, saved_project_file_figure,
)

from .document import archive_figure_binding
from .errors import AssemblyError

CURRENT = "current"
EXACT_SAVED = "exact_saved_bindings"


class PanelWitness(NamedTuple):
    owner: AttachedProjectRepository
    envelope: dict[str, Any]
    ir: dict[str, Any] | None
    ir_sha256: str | None


class SelectedPage(NamedTuple):
    page_id: str
    name: str
    document: dict[str, Any]
    solved: dict[str, Any]
    selected: dict[str, PanelWitness]
    assets: dict[str, bytes]
    source_policy: str


def stale_figure_issue(panel_id: str, bound: dict[str, Any], current: dict[str, Any] | None) -> dict[str, Any]:
    from sciplot_core.project_lifecycle.project_file_source_usage import page_pin_fact

    fact = page_pin_fact(bound,current)
    changed = fact["changed"]
    change = ("missing" if current is None else "scientific" if changed["scientific"]
              else "presentation" if changed["presentation"] else "revision")
    return {**fact,"code":"assembly_archive_source_stale","panel_id":panel_id,
            "plot_id":bound["plot_id"],"bound_revision":bound["revision"],
            "current_source":current,"change":change,
            "status":fact["status"] if current is not None else "unavailable",
            "action":"review_current_binding" if current is not None else "inspect_saved_binding"}


def bound_revision_token(document: dict[str, Any], binding: dict[str, Any]) -> RevisionToken:
    return RevisionToken.from_payload({**{key: value for key, value in binding.items() if key != "project_id"},
                                       "authority": RevisionToken.of(document).authority.value})


class PageFigureReader:
    """Deduplicate selected physical figure members only within this held session."""

    def __init__(self, session: ProjectFileSession, *, authenticate_native: bool = True):
        self.session = session
        self.authenticate_native = authenticate_native
        self.entries: list[dict[str, Any]] | None = None
        self.current: dict[str, PanelWitness | None] = {}
        self.historical: dict[RevisionToken, PanelWitness] = {}
        self._members: dict[str, str] | None = None

    def _head(self, plot_id: str) -> PanelWitness | None:
        if plot_id not in self.current:
            if self.entries is None:
                self.entries = saved_project_file_entries(self.session, logical=True)
            matches = [entry for entry in self.entries if entry["plot_id"] == plot_id]
            if not matches:
                self.current[plot_id] = None
            else:
                owner, envelope = saved_project_file_figure(self.session, plot_id, exact_plot_id=True,
                    entries=matches, logical=True, envelope=True)
                self.current[plot_id] = PanelWitness(owner, envelope, None, None)
        return self.current[plot_id]

    def _saved(self, current: PanelWitness, bound: dict[str, Any]) -> PanelWitness:
        head = current.envelope["document"]
        token = bound_revision_token(head, bound)
        if token not in self.historical:
            envelope = observe_project_file_revision(self.session, current.owner, head,
                expected_project_id=bound["project_id"], expected_revision=token)
            self.historical[token] = self.retained_witness(current.owner, envelope, token)
        return self.historical[token]

    def selected_figure(self, token: RevisionToken, policy: str) -> PanelWitness:
        """Use the same exact revision witness for an exhibit as a saved panel."""
        head = self._head(token.plot_id)
        if head is not None:
            actual = RevisionToken.of(head.envelope["document"])
            if actual == token:
                return head
            if policy == "exact":
                if token not in self.historical:
                    envelope = observe_project_file_revision(
                        self.session, head.owner, head.envelope["document"],
                        expected_project_id=self.session.project_id, expected_revision=token)
                    self.historical[token] = self.retained_witness(head.owner, envelope, token)
                return self.historical[token]
        raise AssemblyError("assembly_archive_source_stale", "The requested exact figure is not current or retained.")

    def retained_witness(self, owner: AttachedProjectRepository, envelope: dict[str, Any],
                         token: RevisionToken) -> PanelWitness:
        """Authenticate retained native input for an already verified revision envelope."""
        from sciplot_core.project_lifecycle.project_file_handoff import retained_or_reconstructed_ir

        if RevisionToken.of(envelope["document"]) != token:
            raise EngineError("project_file_revision_conflict", "The retained envelope does not match the selected figure.")
        if not self.authenticate_native:
            return PanelWitness(owner, envelope, None, None)
        if self._members is None:
            self._members = self.session.opened_member_hashes()
        ir, ir_sha = retained_or_reconstructed_ir(self.session, owner, envelope, inventory=self._members)
        return PanelWitness(owner, envelope, ir, ir_sha)

    def figures(self, panels: list[dict[str, Any]], policy: str = CURRENT) -> tuple[
        dict[str, PanelWitness], list[dict[str, Any]],
    ]:
        selected: dict[str, PanelWitness] = {}
        mismatches = []
        for panel in panels:
            if panel["source"]["kind"] != "archive_figure":
                continue
            bound = panel["source"]["binding"]
            plot = bound["plot_id"]
            head = self._head(plot) if bound["project_id"] == self.session.project_id else None
            actual = archive_figure_binding(self.session.project_id, head.envelope["document"]) if head is not None else None
            if head is not None and actual == bound:
                selected[panel["id"]] = head
            elif policy == EXACT_SAVED:
                try:
                    if head is None or bound["revision"] >= head.envelope["document"]["revision"]:
                        raise EngineError("project_file_revision_conflict", "The panel does not name a retained figure revision.")
                    selected[panel["id"]] = self._saved(head, bound)
                except (EngineError, OSError, ValueError, KeyError, TypeError) as exc:
                    raise AssemblyError("assembly_archive_saved_source_unavailable",
                        "This panel's exact saved figure or its retained scientific evidence is unavailable.",
                        issues=[{"code": getattr(exc, "reason_code", "assembly_archive_saved_source_unavailable"),
                                 "panel_id": panel["id"], "plot_id": plot, "bound_revision": bound["revision"]}]) from exc
            else:
                mismatches.append(stale_figure_issue(panel["id"], bound, actual))
        return selected, mismatches
