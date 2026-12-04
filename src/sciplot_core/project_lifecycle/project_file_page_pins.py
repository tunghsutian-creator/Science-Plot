"""Prepare exact named page pin replacements for one existing archive mutation."""

from copy import deepcopy
from hashlib import sha256
from typing import Any

from sciplot_core.panel_assembly.document import archive_figure_binding, validate_and_resolve
from sciplot_core.panel_assembly.archive_pages import PANEL_DEFAULTS, decode_page, encode_page, new_archive_layout, page_member
from sciplot_core.panel_assembly.schema import saved_page_token_schema
from sciplot_core.plot_document.schema import IDENTIFIER, closed
from sciplot_core.project_store.errors import ProjectStoreError

from .errors import EngineError
from .project_file import ProjectFileSession


def page_rebinds_schema() -> dict[str, Any]:
    expected = saved_page_token_schema()
    panel = closed({"panel_id": IDENTIFIER, "recipient_plot_id": IDENTIFIER})
    return {"type": "array", "maxItems": 16, "items": closed(
        {"expected_page": expected, "panels": {"type": "array", "minItems": 1, "maxItems": 64, "items": panel}})}


def prepare_page_rebind(session: ProjectFileSession, row: dict[str, Any], targets: dict[str, dict[str, Any]],
                        *, current_token: bool = False) -> tuple[str, bytes, str, dict[str, Any]]:
    """Prepare one named page with only selected existing archive-bound panels changed.

    A prior identical layout may already have been authenticated by reconciliation;
    fresh source reviews use the exact current generation supplied by the caller.
    """
    old = row["expected_page"]
    page_id = old["page_id"]
    if old["project_id"] != session.project_id or current_token and old["generation"] != session.opened_generation:
        raise EngineError("source_page_revision_conflict", "Review the page in the selected current archive generation.",
                          page_id=page_id)
    member = page_member(page_id)
    try:
        observed = session.store.observe_members((member,), generation=session.opened_generation, projection=False)
        entry = observed.selected["files"].get(member)
        raw = observed.members[member].data
    except ProjectStoreError as exc:
        raise EngineError("source_page_revision_conflict", "The exact selected layout is not available.", page_id=page_id) from exc
    if entry is None or raw is None or entry["sha256"] != old["member_sha256"]:
        raise EngineError("source_page_revision_conflict", "The page bytes no longer match the review token.", page_id=page_id)
    name, document, _ = decode_page(raw, page_id)
    if old["revision"] != document["revision"]:
        raise EngineError("source_page_revision_conflict", "The page revision did not match.", page_id=page_id)
    selection = {item["panel_id"]: item["recipient_plot_id"] for item in row["panels"]}
    if len(selection) != len(row["panels"]):
        raise EngineError("source_page_pin_conflict", "Choose each physical panel a single time.", page_id=page_id)
    layout = deepcopy(document)
    layout["revision"] += 1
    found = set()
    for panel in layout["panels"]:
        if (panel_id := panel["id"]) not in selection:
            continue
        source = panel["source"]
        plot = selection[panel_id]
        if (source["kind"] != "archive_figure" or source["binding"]["project_id"] != session.project_id
                or source["binding"]["plot_id"] != plot or plot not in targets):
            raise EngineError("source_page_pin_conflict", "Only an explicitly changed local figure may replace the selected existing pin.",
                              page_id=page_id, panel_id=panel_id)
        source["binding"] = targets[plot]
        found.add(panel_id)
    if found != set(selection):
        raise EngineError("source_page_pin_conflict", "The exact selected page does not contain those panels.", page_id=page_id)
    encoded = encode_page(page_id, name, layout)
    decode_page(encoded, page_id)
    token = {key: value for key, value in old.items() if key != "generation"}
    return member, encoded, name, {**token, "revision": layout["revision"], "member_sha256": sha256(encoded).hexdigest()}


def prepare_new_pages(project: str, existing: dict[str, str], rows: list[dict[str, Any]],
                      figures: list[dict[str, Any]]) -> tuple[dict[str, bytes], list[dict[str, Any]]]:
    by_item = {row["figure_id"]: row for row in figures}
    writes, result = {}, []
    for row in rows:
        page_id = row["id"]
        if page_id in existing or page_member(page_id) in writes:
            raise EngineError("project_file_group_review_page_exists", "Give each new paper layout its own unused page ID.")
        document = new_archive_layout(row)
        document["panels"] = [{**PANEL_DEFAULTS, "id": panel.get("id", panel["item_id"]),
            **{field: panel[field] for field in ("row", "column", "row_span", "column_span", "label")
               if field in panel}, "source": {"kind": "archive_figure",
            "binding": archive_figure_binding(project, by_item[panel["item_id"]])}}
            for panel in row["panels"]]
        document, _ = validate_and_resolve(document, archive=True)
        raw = encode_page(page_id, row["name"], document)
        writes[page_member(page_id)] = raw
        result.append({"page_id": page_id, "name": row["name"], "revision": document["revision"],
                       "project_id": project, "member_sha256": sha256(raw).hexdigest()})
    return writes, result
