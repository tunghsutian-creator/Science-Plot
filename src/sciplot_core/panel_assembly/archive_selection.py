"""Exact figure and page source witnesses held by one read-only archive session."""

from typing import Any, NamedTuple

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_catalog import (
    observe_project_file_revision, saved_project_file_entries, saved_project_file_figure,
)

from sciplot_core.project_store.errors import ProjectStoreError

from .archive_assets import asset_issues, asset_member_name
from .archive_pages import _page_token, decode_page, page_member, page_source_issues
from .document import archive_figure_binding, page_pin_fact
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


class SelectedPanel(NamedTuple):
    """One audited occurrence, in the original solved page coordinate space."""

    page: SelectedPage
    panel: dict[str, Any]
    solved_panel: dict[str, Any]
    page_token: dict[str, Any]


def selected_panel_inputs(selection: SelectedPanel) -> dict[str, Any]:
    """Return only the exact held occurrence, not neighbor paths or evidence."""
    panel, placement = selection.panel, selection.solved_panel
    return {"page_token": dict(selection.page_token), "panel_id": panel["id"],
            **{"page_" + key: list(placement[key]) if placement[key] is not None else None for key in ("cell_mm", "content_mm", "label_mm")},
            "label": placement["label"], "crop": list(panel["crop"]) if panel["crop"] is not None else None,
            "source": {"kind": panel["source"]["kind"], "binding": dict(panel["source"]["binding"])}}


def selected_page_inputs(page: SelectedPage, expected_page: dict[str, Any]) -> dict[str, Any]:
    """Project the held page's exact display and scientific inputs for issue comparison.

    Call only after hold_selected_page admits that token. Archive location,
    generation and read policy are authorization concerns, not content inputs:
    an unrelated save or a moved archive must not force an identical redraw.
    Runtime, output format, destination and on-disk artifact seals belong to
    the issuing caller; this projection alone never authorizes artifact reuse.
    """
    page_id = expected_page["page_id"]
    project_id = expected_page["project_id"]
    if page_id != page.page_id or expected_page["revision"] != page.document["revision"]:
        raise AssemblyError("assembly_revision_conflict", "The page input proof requires the same held page and revision.")
    panels = []
    for panel in page.document["panels"]:
        panel_id = panel["id"]
        source = panel["source"]
        binding = source["binding"]
        if source["kind"] == "archive_figure":
            witness = page.selected.get(panel_id)
            if witness is None or archive_figure_binding(project_id, witness.envelope["document"]) != binding:
                raise AssemblyError("assembly_archive_source_stale", "The page input proof requires the exact selected native figure.")
            document = witness.envelope["document"]
            panels.append({"panel_id": panel_id, "kind": source["kind"], "binding": dict(binding),
                           "source_versions": [{key: data[key] for key in ("source_id", "sha256")}
                                               for data in document["scientific"]["data_sources"]]})
        elif source["kind"] == "archive_asset":
            if asset_member_name(binding["sha256"]) not in page.assets:
                raise AssemblyError("assembly_archive_asset_invalid", "The page input proof requires the full admitted artwork.")
            panels.append({"panel_id": panel_id, "kind": source["kind"], "binding": dict(binding)})
        else:
            raise AssemblyError("assembly_archive_layout_invalid", "The page input proof requires a saved native panel or embedded artwork.")
    return {"project_id": project_id, "page_id": page_id, "revision": page.document["revision"],
            "member_sha256": expected_page["member_sha256"],
            "semantic_layout_sha256": canonical_json_sha256({"name": page.name, "document": page.document}),
            "panels": panels}


def stale_figure_issue(panel_id: str, bound: dict[str, Any], current: dict[str, Any] | None) -> dict[str, Any]:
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
        self._comparison: dict[RevisionToken, list[dict[str, Any]]] = {}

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

    def comparison_impact(self, witness: PanelWitness) -> list[dict[str, Any]]:
        from sciplot_core.project_lifecycle.project_file_comparison_dependencies import comparison_dependency_impact

        token = RevisionToken.of(witness.envelope["document"])
        if token not in self._comparison:
            self._comparison[token] = comparison_dependency_impact(self, witness)
        return self._comparison[token]

    def selected_figure(self, token: RevisionToken, policy: str) -> PanelWitness:
        """Use the same exact revision witness for an exhibit as a saved panel."""
        head = self._head(token.plot_id)
        if head is not None:
            actual = RevisionToken.of(head.envelope["document"])
            if actual == token:
                if policy == CURRENT and (impact := self.comparison_impact(head)):
                    from sciplot_core.project_lifecycle.project_file_comparison_dependencies import MESSAGE, PENDING

                    raise AssemblyError(PENDING, MESSAGE, issues=impact)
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
        from sciplot_core.plot_engine.managed_delivery_data import retained_or_reconstructed_ir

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
                if policy == CURRENT and (impact := self.comparison_impact(head)):
                    from sciplot_core.project_lifecycle.project_file_comparison_dependencies import PENDING

                    mismatches.append({"code": PENDING, "panel_id": panel["id"], "plot_id": plot,
                                       "bound_revision": bound["revision"], "operands": impact})
                    continue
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


def require_current_measurements(session: ProjectFileSession, owner: AttachedProjectRepository,
                                 document: dict[str, Any]) -> None:
    """Current selectors must not present an older measured comparison as freshly sourced."""
    from sciplot_core.plot_document.measured_comparison import RULE

    if document["scientific"]["provenance"]["managed"]["rule_id"] == RULE:
        from sciplot_core.project_lifecycle.project_file_comparison_dependencies import MESSAGE, PENDING

        with session.store._validation_window():
            reader = PageFigureReader(session, authenticate_native=False)
            if impact := reader.comparison_impact(PanelWitness(owner, {"document": document}, None, None)):
                error = EngineError(PENDING, MESSAGE, plot_id=document["plot_id"], operands=impact)
                error.issues = impact
                raise error


def require_current(mismatches: list[dict[str, Any]]) -> None:
    if mismatches:
        from sciplot_core.project_lifecycle.project_file_comparison_dependencies import MESSAGE, PENDING

        if any(issue["code"] == PENDING for issue in mismatches):
            raise AssemblyError(PENDING, MESSAGE, issues=mismatches)
        raise AssemblyError("assembly_archive_source_stale",
                            "A panel no longer matches its saved source. Review its exact current binding or select the retained historical page explicitly.",
                            issues=mismatches)


def select_saved_layout(session: ProjectFileSession, page_id: str, *, generation: str, revision: int,
                         member_sha256: str | None, source_policy: str, reader: PageFigureReader,
                         panel_id: str | None = None) -> SelectedPage:
    member = page_member(page_id)
    try:
        observation = session.store.observe_members((member,), generation=generation, projection=False)
    except ProjectStoreError as exc:
        raise AssemblyError("assembly_revision_conflict", "The saved page generation is not available.") from exc
    files = observation.selected["files"]
    if member not in files:
        raise AssemblyError("assembly_archive_layout_not_found", "This generation has no such saved layout.")
    raw = observation.members[member].data
    if raw is None:
        raise AssemblyError("assembly_revision_conflict", "The saved page bytes differ from the selected layout.")
    name, document, solved = decode_page(raw,page_id)
    token = _page_token(session, page_id, document, files[member]["sha256"], generation=generation)
    if (member_sha256 is not None and token["member_sha256"]!=member_sha256) or document["revision"]!=revision:
        issues = ([] if source_policy==EXACT_SAVED else page_source_issues(
            [{"code":"assembly_revision_conflict","bound_revision":revision}],name,token))
        raise AssemblyError("assembly_revision_conflict", "The selected layout changed. Review the intended saved page again.",issues=issues)
    if not document["panels"]:
        raise AssemblyError("assembly_empty", "Add at least one panel before using this saved page.")
    panels = document["panels"]
    if panel_id is not None:
        panels = [panel for panel in panels if panel["id"] == panel_id]
        if not panels:
            raise AssemblyError("assembly_panel_not_found", "Choose an exact panel ID in this saved page.",
                                issues=page_source_issues([{"code":"assembly_panel_not_found","panel_id":panel_id}],name,token))
    # Keep the actual whole page solution (including original auto labels),
    # while admitting exactly the requested occurrence's source when scoped.
    selected, mismatches = reader.figures(panels, source_policy)
    assets: dict[str, bytes] = {}
    mismatches.extend(asset_issues(session.store, panels, files, {}, generation=generation, verified=assets))
    require_current(page_source_issues(mismatches,name,token))
    return SelectedPage(page_id, name, document, solved, selected, assets, source_policy)
