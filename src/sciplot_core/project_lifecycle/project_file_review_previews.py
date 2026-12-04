"""Select the retained figure or page and stage its PDF for an archive decision."""
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.panel_assembly.archive import hold_selected_page
from sciplot_core.panel_assembly.archive_review_storage import read_review_file, stage_review_bytes
from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness, SelectedPage

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .project_file import ProjectFileSession

ReviewItem = tuple[tuple[ProjectFileSession, AttachedProjectRepository, dict[str, Any]] | SelectedPage,
                   PanelWitness | None, dict[str, Any]]


def figure_claim(reader: PageFigureReader, revision: dict[str, Any], policy: str, label: str) -> ReviewItem:
    token = RevisionToken.from_payload(revision)
    witness = reader.selected_figure(token, policy)
    exact = witness if witness.ir_sha256 else reader.retained_witness(witness.owner, witness.envelope, token)
    return ((reader.session, witness.owner, witness.envelope["document"]), exact,
            {"kind": "figure", "label": label, "revision_token": revision})


def native_claims(session: ProjectFileSession, result: dict[str, Any], *, generation: str | None = None) -> list[ReviewItem]:
    """Select exact existing or already prepared private receiver views once."""
    reader = PageFigureReader(session)
    claims: list[ReviewItem] = []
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


def stage_review_previews(session: ProjectFileSession, items: Sequence[ReviewItem], stage: Path) -> list[dict[str, Any]]:
    from sciplot_core.task_paper_archive_evidence import stage_figure, stage_fresh_portfolio

    if not items:
        return []
    selected = [(proof,historical,{**item,"stem":f"review-{number}","formats":["pdf"]})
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
