"""Select the retained figure or page and stage its PDF for an archive decision."""
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

from sciplot_core.panel_assembly.archive import hold_selected_page
from sciplot_core.panel_assembly.archive_review_storage import read_review_file, stage_review_bytes
from sciplot_core.panel_assembly.archive_selection import PageFigureReader
from sciplot_core.task_paper_archive_evidence import PortfolioItem

from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession

if TYPE_CHECKING:
    from .project_file_transfer_selection import SelectedDonor


def figure_claim(reader: PageFigureReader, revision: dict[str, Any], policy: str, label: str) -> PortfolioItem:
    token = RevisionToken.from_payload(revision)
    witness = reader.selected_figure(token, policy)
    exact = witness if witness.ir_sha256 else reader.retained_witness(witness.owner, witness.envelope, token)
    return ((reader.session, witness.owner, witness.envelope["document"]), exact,
            {"kind": "figure", "label": label, "revision_token": revision})


def native_claims(session: ProjectFileSession, result: dict[str, Any], *, generation: str | None = None) -> list[PortfolioItem]:
    """Select exact existing or already prepared private receiver views once."""
    reader = PageFigureReader(session)
    claims: list[PortfolioItem] = []
    for row in result["figures"]:
        local = row.get("before_revision") if generation is None else row["revision_token"]
        if local is None:
            continue
        claims.append(figure_claim(reader, local, "exact", row["preview_label"]))
    for row in result["pages"]:
        page_token = row["origin_page"] if generation is None else {**row["page_token"],"generation":generation}
        page = hold_selected_page(session,page_token,policy="exact",reader=reader)
        claims.append((page,None,{"kind":"page","label":row["preview_label"]}))
    return claims


def stage_review_previews(session: ProjectFileSession, items: Sequence[PortfolioItem], stage: Path) -> list[dict[str, Any]]:
    from sciplot_core.task_paper_archive_evidence import stage_figure, stage_fresh_portfolio

    if not items:
        return []
    selected: list[PortfolioItem] = [(proof,historical,{**item,"stem":f"review-{number}","formats":["pdf"]})
                for number,(proof,historical,item) in enumerate(items)]
    with TemporaryDirectory(prefix="sciplot-transfer-preview-") as native:
        folder = Path(native).resolve()
        previews = []
        for item in stage_fresh_portfolio(folder, selected, folder / "reviewed", session, stage_figure=stage_figure):
            artifact, = item["exports"]
            data = read_review_file(folder / artifact["relative_path"], expected=artifact["sha256"], contents=True)
            previews.append({"label": item["label"], "kind":item["kind"], "file": stage_review_bytes(stage, data),
                             "sha256": artifact["sha256"], "mime_type": "application/pdf",
                             **({"physical_markers": item["physical_markers"]} if item.get("physical_markers") else {})})
        return previews


def stage_donor_previews(donors: Sequence["SelectedDonor"], stage: Path) -> list[dict[str, Any]]:
    previews = []
    for donor in donors:
        pages = {pid: page for pid, _, page in donor.pages}
        items: list[PortfolioItem] = []
        for item in donor.disclosure["items"]:
            label = item.get("destination_page_id", item.get("label"))
            if item["kind"] == "page":
                items.append((pages[label], None, {"kind": "page", "label": label}))
            else:
                revision = RevisionToken.from_payload(item["revision_token"])
                items.append(figure_claim(donor.reader, revision.to_payload(), item["policy"], label))
        previews.extend(stage_review_previews(donor.session,items,stage))
    return previews


class _StoredPreview(TypedDict):
    file: str
    sha256: str
    label: str
    mime_type: str
    kind: NotRequired[str]
    physical_markers: NotRequired[object]
    before_file: NotRequired[str]
    before_sha256: NotRequired[str]


def verified_transfer_previews(stage: Path, entries: Sequence[_StoredPreview]) -> tuple[list[dict[str, object]], set[str]]:
    """Return the displayed views and exactly the staged files authenticated for those views."""
    previews = []
    files = set()
    for entry in entries:
        path = stage / entry["file"]
        read_review_file(path, expected=entry["sha256"])
        files.add(entry["file"])
        preview: dict[str, object] = {"label":entry["label"],"kind":entry.get("kind","figure"),"path":str(path),
                   "sha256":entry["sha256"],"mime_type":entry["mime_type"],
                   **({"physical_markers": entry["physical_markers"]} if entry.get("physical_markers") else {})}
        if "before_file" in entry:
            old = stage / entry["before_file"]
            read_review_file(old,expected=entry["before_sha256"])
            files.add(entry["before_file"])
            preview.update(before_path=str(old),before_sha256=entry["before_sha256"])
        previews.append(preview)
    return previews, files


def pair_transfer_previews(before: Sequence[dict[str, object]], after: Sequence[dict[str, object]]) -> None:
    """Associate each prior native view with its exact receiving item, allowing newly added items."""
    prior = {(item["kind"], item["label"]): item for item in before}
    for entry in after:
        match = prior.pop((entry["kind"], entry["label"]), None)
        if match:
            entry.update(before_file=match["file"], before_sha256=match["sha256"])
    if prior:
        raise EngineError("project_file_transfer_review_changed",
                          "Native preview did not produce an exact after view for each changed receiver.")
