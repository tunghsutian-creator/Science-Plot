"""Resolve exactly the scientific members selected from independent donors."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from sciplot_core.panel_assembly.archive import hold_selected_page
from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness, SelectedPage

from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .legacy_transfer_coordinates import SavedNativeCoordinates, saved_native_coordinates
from .project_file import ProjectFileSession
from .project_file_fork_members import CapturedForkMember, _read_original, capture_fork_member
from .project_file_page_fork import page_asset_disclosure
from .project_file_save_as import _originals_for_members
from .project_file_catalog import project_file_read_session


@dataclass(frozen=True)
class SelectedDonor:
    session: ProjectFileSession
    reader: PageFigureReader
    snapshot: dict[str, Any]
    members: tuple[tuple[dict[str, Any], CapturedForkMember], ...]
    pages: tuple[tuple[str, str, SelectedPage], ...]
    selected_sources: dict[tuple[str, str], set[str]]
    originals: list[dict[str, Any]]
    disclosure: dict[str, Any]
    seal: dict[str, Any]
    saved_coordinates: dict[RevisionToken, SavedNativeCoordinates]

    def figure_disclosure(self, revision: RevisionToken, originals: list[dict[str, Any]]) -> dict[str, object]:
        """Describe only the selected figure and the whole originals admitted for it."""
        pin = revision.to_payload()
        return {"project_id": self.session.project_id, "project_file": str(self.session.path),
                "items": [item for item in self.disclosure["items"] if item["revision_token"] == pin],
                "complete_originals": originals, "complete_assets": [], "disclosure": self.disclosure["disclosure"]}


def _select(session: ProjectFileSession, request: dict[str, Any], *, seal_only: bool, saved_native_xy: bool) -> SelectedDonor:
    reader = PageFigureReader(session, authenticate_native=not seal_only)
    members: dict[RevisionToken, tuple[dict[str, Any], CapturedForkMember]] = {}
    pages: list[tuple[str, str, SelectedPage]] = []
    effects: list[dict[str, Any]] = []
    assets: dict[str, dict[str, Any]] = {}
    native: dict[RevisionToken, SavedNativeCoordinates] = {}

    def member(witness: PanelWitness, *, allow_saved_native: bool = False) -> dict[str, object]:
        revision = RevisionToken.of(witness.envelope["document"])
        if revision not in members:
            if saved_native_xy and allow_saved_native and witness.owner.attachment.entry.get("legacy_coordinate_authority"):
                native[revision] = saved_native_coordinates(session, witness)
            members[revision] = capture_fork_member(session, witness, native=native.get(revision))
        elif revision in native:
            if allow_saved_native:
                raise EngineError("transfer_saved_native_selection_repeated",
                                  "Select each exact converted native figure once per transfer. Remove the duplicate selection.")
            raise EngineError("transfer_saved_native_page_unsupported",
                              "Select an exact converted native figure directly before placing it in a new layout.")
        return revision.to_payload()

    with session.store._validation_window():
        snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
        for item in request["items"]:
            if item["kind"] == "figure":
                expected = RevisionToken.from_payload(item["expected_revision"])
                if item["plot_id"] != expected.plot_id:
                    raise EngineError("transfer_figure_identity_conflict", "Select one exact donor figure; its token names a different figure.")
                token = member(reader.selected_figure(expected, item["policy"]), allow_saved_native=True)
                effects.append({**item, "revision_token":token})
                continue
            page = hold_selected_page(session, item["expected_page"], policy=item["policy"], reader=reader)
            figures = [{"panel_id":panel_id,"revision_token":member(witness)} for panel_id,witness in page.selected.items()]
            if not figures:
                raise EngineError("transfer_page_no_editable_figures", "Select a saved donor page with at least one editable scientific figure.")
            pages.append((item["destination_page_id"], item["destination_name"], page))
            for art in page_asset_disclosure(page):
                entry = assets.setdefault(art["sha256"], {**art,"selected_uses":[]})
                entry["selected_uses"].extend({"page_id": page.page_id, "page_revision": page.document["revision"],
                                              "destination_page_id":item["destination_page_id"], **use}
                                             for use in art["selected_uses"])
            effects.append({**item,"name":page.name,"document_sha256":digest(page.document),"figures":figures})
        selected, originals = _originals_for_members(snapshot,list(members.values()),exact_revisions=True)
        derived = {(item.source_identity, item.authority["coordinate_sha256"]) for item in native.values()}
        originals = [item for item in originals if (item["source_id"], item["sha256"]) not in derived]

    disclosure: dict[str, Any] = {"project_id":session.project_id,"project_file":str(session.path),"items":effects,
                  "complete_originals":originals,"complete_assets":list(assets.values()),
                  "members":[{"revision_token":c.revision.to_payload(),"ir_hash":c.ir_hash} for _,c in members.values()],
                  "disclosure":"The listed original files are copied in full, including unselected or hidden worksheets, columns, and rows. "
                               "Each listed image or PDF is copied in full. A crop changes display only; it does not redact the original."}
    if native:
        disclosure["saved_native_coordinates"] = [item.disclosure for item in native.values()]
        disclosure["disclosure"] += (" Selected converted figures additionally carry the complete unchanged VSZ and its saved XY "
                                    "coordinate table in full. The table is derived from a saved figure, not original instrument data.")
    # Do not bind the current head generation of a donor whose unrelated work advanced.
    # Exact page items already bind their originating generation, file digest, and pins.
    seal = {"project_id":session.project_id,"project_file":str(session.path),
            "selection_sha256":digest(disclosure)}
    return SelectedDonor(session,reader,snapshot,tuple(members.values()),tuple(pages),selected,originals,disclosure,seal,native)


@contextmanager
def select_donors(request: dict[str, Any], *, seal_only: bool = False, verify_originals: bool = False) -> Iterator[tuple[SelectedDonor, ...]]:
    """Hold one logical observation per authorized donor until preparation closes."""
    if request.get("include_whole_originals") is not True:
        raise EngineError("transfer_original_disclosure_required",
                          "Review whole-original and crop disclosure before copying any scientific members.")
    recipient = Path(request["recipient"]).resolve()
    ids = {request["expected_project_id"]}
    paths = {recipient}
    page_ids = set()
    for donor in request["donors"]:
        path = Path(donor["project_file"])
        if not path.is_absolute() or path.is_symlink():
            raise EngineError("transfer_donor_path_invalid", "Use an absolute, regular donor .sciplot file, not a symbolic link.")
        resolved = path.resolve()
        identity = donor["expected_project_id"]
        if identity in ids or resolved in paths:
            raise EngineError("transfer_duplicate_project", "Each donor must be independent of the receiving project and other donors.")
        ids.add(identity)
        paths.add(resolved)
        for item in donor["items"]:
            if item["kind"] == "page":
                page_id = item["destination_page_id"]
                if page_id in page_ids:
                    raise EngineError("transfer_duplicate_page", "Give every selected layout a different destination page ID.")
                page_ids.add(page_id)
    with ExitStack() as reads:
        selections = []
        for donor in request["donors"]:
            session = reads.enter_context(project_file_read_session(Path(donor["project_file"]),logical=seal_only))
            if session.project_id != donor["expected_project_id"]:
                raise EngineError("transfer_donor_identity_conflict", "This file no longer contains the selected donor project.")
            selected = _select(session,donor,seal_only=seal_only,saved_native_xy=request["version"] == 1)
            if verify_originals or seal_only:
                for identity, version in selected.selected_sources:
                    try:
                        valid = sha256(_read_original(session,identity,version)).hexdigest() == version
                    except (OSError, KeyError, ValueError) as exc:
                        raise EngineError("transfer_donor_source_changed",
                                          "The donor has lost an approved original version.", source_id=identity) from exc
                    if not valid:
                        raise EngineError("transfer_donor_source_changed",
                                          "The donor original differs from the approved version.", source_id=identity)
            selections.append(selected)
        yield tuple(selections)
