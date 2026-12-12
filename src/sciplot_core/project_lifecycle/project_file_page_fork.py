"""One explicit Save As disclosure for an editable copy of a stored layout."""

from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.panel_assembly.archive_assets import asset_member_name
from sciplot_core.panel_assembly.archive_selection import SelectedPage
from sciplot_core.panel_assembly.schema import PAGE_ID, REVISION, SOURCE_POLICY
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed, project_file_revision_schema

from .context import digest
from .project_file import ProjectFileSession

if TYPE_CHECKING:
    from .project_file_fork_members import CapturedForkMember


def file_fork_selection_schema() -> dict[str, Any]:
    """Select immutable revisions or a named page with explicit source policy."""
    page = closed({"page_id": PAGE_ID, "expected_revision": REVISION,
                   "source_policy": SOURCE_POLICY}, ["page_id", "expected_revision"])
    revisions = {"type": "array", "minItems": 1, "uniqueItems": True, "items": project_file_revision_schema()}
    return {"oneOf": [closed({"revisions": revisions}), closed({"page": page})]}


def handoff_scope_schema() -> dict[str, Any]:
    edits = {"type": "array", "uniqueItems": True, "minItems": 1, "maxItems": 256, "items": {"oneOf": [
        closed({"kind": {"const": "appearance"}, "plot_id": IDENTIFIER, "property": IDENTIFIER, "target_id": IDENTIFIER}),
        closed({"kind": {"const": "science"}, "plot_id": IDENTIFIER, "target_id": IDENTIFIER}),
        closed({"kind": {"const": "layout"}, "page_id": IDENTIFIER, "panel_id": IDENTIFIER}),
    ]}}
    common = {"output_file": {"type": "string", "pattern": "^/"},
              "expected_project_id": IDENTIFIER, "expected_generation": IDENTIFIER,
              "selection": file_fork_selection_schema(), "allowed_edits": edits}
    return {"oneOf": [
        closed({**common, "mode": {"const": "plan"}}),
        closed({**common, "mode": {"const": "apply"}, "handoff_id": DIGEST}),
        closed({"mode": {"const": "lookup"}, "expected_project_id": IDENTIFIER, "handoff_id": DIGEST}),
    ]}


def page_asset_disclosure(page: SelectedPage) -> list[dict[str, Any]]:
    """Disclose the whole media behind each selected crop without disclosing bytes."""
    panels = page.document["panels"]
    assets: dict[str, dict[str, Any]] = {}
    for panel in panels:
        ref = panel["source"]
        if ref["kind"] != "archive_asset":
            continue
        binding = ref["binding"]
        sha = binding["sha256"]
        item = assets.setdefault(sha, {"sha256": sha, "media_type": binding["media_type"],
            "size_bytes": len(page.assets[asset_member_name(sha)]), "retained_as_whole_file": True, "selected_uses": []})
        item["selected_uses"].append({"panel_id": panel["id"],
            **({"crop": panel["crop"]} if panel.get("crop") is not None else {}),
            **({"citation_doi": binding["citation_doi"]} if "citation_doi" in binding else {})})
    return list(assets.values())


def page_fork_disclosure(source: ProjectFileSession, destination: Path, selection: dict[str, Any],
                         page: SelectedPage, members: list[tuple[dict[str, Any], "CapturedForkMember"]],
                         originals: list[dict[str, Any]]) -> dict[str, Any]:
    panels = page.document["panels"]
    plate = {"page_id": page.page_id, "name": page.name, "revision": page.document["revision"],
             "source_policy": page.source_policy, "document_sha256": digest(page.document), "panels": panels}
    exact = {"target": str(source.path), "output_file": str(destination), "expected_project_id": source.project_id,
             "expected_generation": source.opened_generation, "selection": selection}
    figures = [{"figure_id": entry["figure_id"], "name": entry.get("catalog_name"),
                "revision_token": captured.revision.to_payload()} for entry, captured in members]
    media = page_asset_disclosure(page)
    plan_id = digest(["selected-page-project-file-save-as-v1", exact, source.opened_sha256, plate, figures, originals, media])
    return {"kind": "sciplot_project_file_save_as_plan", "version": 1, "status": "needs_approval",
            "plan_id": plan_id, "page": plate, "figures": figures, "complete_originals": originals, "complete_assets": media,
            "disclosure": "Every listed original is copied in full, including unselected or hidden worksheets, columns and rows. "
                          "Every listed embedded image or PDF is copied in full. Cropping changes the displayed region only; "
                          "it does not redact the file. Figures not used by this page, other pages and their histories are not copied.",
            "apply_request": {**exact, "approve_plan": plan_id}}
