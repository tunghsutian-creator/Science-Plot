"""An explicitly issued, original-owned return grant for a selected editable copy."""
from pathlib import Path
from typing import Any

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.archive import compose_archive
from sciplot_core.panel_assembly.archive_selection import PageFigureReader
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.project_commands import PreparedMutation, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectStoreError

from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession, open_project_file
from .project_file_metadata import _path
from .project_file_save_as import file_fork_selection_schema, save_project_file_as
from .project_file_catalog import project_file_read_session

_PREFIX = "project-file-editable-handoff:"
_CHILD = "project-file-save-as"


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


def read_handoff_receipt(session: ProjectFileSession, handoff_id: str) -> dict[str, Any]:
    record = session.store.observe_command(_PREFIX + handoff_id)
    if record is None or record["phase"] != "complete":
        raise EngineError("editable_handoff_receipt_missing", "No matching committed handoff was issued by this original.")
    result = record["result"]
    if (result.get("handoff_id") != handoff_id or result.get("parent_project_id") != session.project_id
            or record["metadata"]["request"].get("adapter") != "editable_handoff_v1"):
        raise EngineError("editable_handoff_receipt_missing", "No matching committed handoff was issued by this original.")
    return {**result, "receipt_generation": record["generation"]}


def _page(path: Path, page_id: str) -> dict[str, Any]:
    return compose_archive({"action": "archive-inspect", "project_file": str(path), "page_id": page_id})


def _require_scope(plan: dict[str, Any], edits: list[dict[str, Any]]) -> None:
    from sciplot_core.plot_engine.managed_updates import SPECIAL

    plot_ids = {item["revision_token"]["plot_id"] for item in plan["figures"]}
    page = plan.get("page")
    panels = {panel["id"] for panel in page["panels"] if panel["source"]["kind"] == "archive_figure"} if page else set()
    for item in edits:
        kind = item["kind"]
        if kind == "layout":
            valid = bool(page and item["page_id"] == page["page_id"] and item["panel_id"] in panels)
        else:
            valid = item["plot_id"] in plot_ids and (kind != "appearance" or item["property"] not in SPECIAL)
        if not valid:
            raise EngineError("editable_handoff_scope_invalid", "Authorize an exact selected plot or figure panel, not an unselected edit.", edit=item)


def _child_base_proof(child: ProjectFileSession, generation: str, handoff_id: str) -> str:
    issue = child.store.observe_command(_CHILD)
    if (not issue or issue["phase"] != "complete" or issue["generation"] != generation
            or issue["metadata"]["request"].get("editable_handoff_id") != handoff_id):
        raise EngineError("editable_handoff_child_base_unverified", "The selected archive lacks the original approved copy receipt.")
    try:
        state = child.store.observe_members(generation=generation, projection=False).selected
    except ProjectStoreError as exc:
        raise EngineError("editable_handoff_child_base_unverified", "The original approved copy generation is not retained.") from exc
    # The portable reader verifies the physical closure; hash its exact saved
    # Store state, rather than the changed byte order or ZIP of a descendant.
    # The public command also includes per-open materialization paths
    # (staged_root, artifact_root); none is part of the issued identity.
    return digest(["editable-handoff-child-base-v1", child.project_id, generation, state,
                   {key: issue[key] for key in ("command_digest", "decision_id", "result")}])


def verify_handoff_branch(child: ProjectFileSession, receipt: dict[str, Any]) -> None:
    """Prove the original-issued base is still reachable inside this moved descendant."""
    if (child.project_id != receipt["child_project_id"]
            or _child_base_proof(child, receipt["child_generation"], receipt["handoff_id"])
            != receipt.get("child_base_digest")):
        raise EngineError("editable_handoff_child_base_unverified", "The retained copy is not the exact base authorized by the original.")


def _issued_copy(path: Path, handoff_id: str, plan: dict[str, Any]) -> dict[str, Any]:
    with project_file_read_session(path, logical=True) as child:
        record = child.store.observe_command(_CHILD)
        if (not record or record["phase"] != "complete"
                or record["metadata"]["request"].get("editable_handoff_id") != handoff_id
                or record["generation"] != child.opened_generation):
            raise EngineError("project_file_destination_exists", "The destination is not the unchanged copy for this exact approval.")
        rows = record["result"]["figures"]
        parent = [item["revision_token"] for item in plan["figures"]]
        if len(rows) != len(parent):
            raise EngineError("editable_handoff_scope_invalid", "The selected copy has a different figure set.")
        figures = []
        reader = PageFigureReader(child, authenticate_native=False)
        for original, copied in zip(parent, rows, strict=True):
            if (original["plot_id"], original["revision"]) != (copied["original"]["plot_id"], copied["original"]["revision"]):
                raise EngineError("editable_handoff_scope_invalid", "The selected copy does not prove the approved original figure.")
            witness = reader._head(copied["plot_id"])
            if witness is None:
                raise EngineError("editable_handoff_scope_invalid", "The selected copy has no bound child figure.")
            current = RevisionToken.of(witness.envelope["document"]).to_payload()
            if current["revision"] != 0 or any(current[key] != original[key]
                    for key in ("authority", "scientific_hash", "presentation_hash")):
                raise EngineError("editable_handoff_scope_invalid", "The child base does not match the approved scientific and presentation evidence.")
            figures.append({"parent": original, "child": current})
        return {"child_project_id": child.project_id, "child_generation": child.opened_generation,
                "child_sha256": child.opened_sha256,
                "child_base_digest": _child_base_proof(child, child.opened_generation, handoff_id), "figures": figures}


def handoff_scope(path: Path, request: dict[str, Any]) -> dict[str, Any]:
    validate_wire(request, handoff_scope_schema(), code="editable_handoff_request_invalid")
    path = _path(path)
    mode, pid = request["mode"], request["expected_project_id"]
    with project_file_read_session(path, logical=True) as session:
        if session.project_id != pid:
            raise EngineError("project_file_identity_conflict", "Choose the original study.")
        if mode in {"lookup", "apply"}:
            try:
                saved = read_handoff_receipt(session, request["handoff_id"])
            except EngineError:
                if mode == "lookup":
                    raise
            else:
                if mode == "apply" and saved["request_digest"] != digest({k: v for k, v in request.items()
                                                                          if k not in {"mode", "handoff_id"}}):
                    raise EngineError("editable_handoff_approval_changed", "The same handoff cannot approve altered input.")
                return {**saved, "status": "saved", "replay": True}
        generation = request["expected_generation"]
        if session.opened_generation != generation:
            raise EngineError("project_file_save_as_stale", "Review the original's current saved generation.")
    destination = _path(Path(request["output_file"]))
    if destination.is_symlink():
        raise EngineError("project_file_destination_exists", "Use a fresh regular project-file path.")
    params = {"expected_project_id": pid, "expected_generation": generation, "selection": request["selection"]}
    # The helper's private handoff discriminator permits inspecting a present
    # path only to recover the exact unchanged orphan on an approved retry.
    plan = save_project_file_as(path, destination, **params, handoff_id=request.get("handoff_id"))
    _require_scope(plan, request["allowed_edits"])
    scope = {k: v for k, v in request.items() if k not in {"mode", "handoff_id"}}
    request_digest = digest(scope)
    handoff_id = digest(["editable-handoff-v1", plan["plan_id"], request_digest])
    if mode == "plan":
        return {**plan, "kind": "sciplot_project_file_handoff", "handoff_id": handoff_id,
                "allowed_edits": request["allowed_edits"],
                "apply_request": {**scope, "mode": "apply", "handoff_id": handoff_id}}
    if request["handoff_id"] != handoff_id:
        raise EngineError("editable_handoff_approval_changed", "Review the exact originals, media and allowed edits again.")
    if not destination.exists():
        save_project_file_as(path, destination, **params, approve_plan=plan["plan_id"], handoff_id=handoff_id)
    child = _issued_copy(destination, handoff_id, plan)
    pages = []
    if "page" in plan:
        page_id = plan["page"]["page_id"]
        pages.append({"parent": _page(path, page_id)["page_token"],
                      "child": _page(destination, page_id)["page_token"]})
    result = {"handoff_id": handoff_id, "parent_project_id": pid, "parent_generation": generation, **child,
              "pages": pages, "selection": request["selection"], "allowed_edits": request["allowed_edits"],
              "complete_originals": plan["complete_originals"], "complete_assets": plan.get("complete_assets", []),
              "request_digest": request_digest}
    with open_project_file(path) as session:
        if session.project_id != pid or session.opened_generation != generation:
            raise EngineError("editable_handoff_parent_changed", "The parent changed. The issued file is an independent copy without return rights.")
        if file_sha256(destination) != child["child_sha256"]:
            raise EngineError("editable_handoff_copy_changed", "The issued copy changed before the original recorded it.")
        prepared = PreparedMutation.from_values({}, result)
        command = ProjectCommand.create("semantic_record", _PREFIX + handoff_id, project_id=pid,
            expected_generation=generation, read_set={}, write_set=[],
            request={"adapter": "editable_handoff_v1", "prepared_digest": prepared.prepared_digest})
        accepted = ProjectCommands(session.store).publish_prepared(command, prepared)
        try:
            session.save(expected_generation=accepted["generation"])
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("editable_handoff_save_unconfirmed", "Look up the approved handoff before retrying.",
                              handoff_id=handoff_id) from exc
        return {**result, "receipt_generation": accepted["generation"], "status": "saved"}
