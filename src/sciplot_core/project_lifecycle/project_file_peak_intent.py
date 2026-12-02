"""Exact observation and private native custody for archive peak labels."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from math import hypot
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.native_process import runtime_proof_scope
from sciplot_core.panel_assembly.archive_review_storage import expire_reviews, held_review, review_digest, review_root
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_document import seal_document
from sciplot_core.plot_document.requests import PatchRequest, admit_patch
from sciplot_core.plot_engine.current import require_current
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.managed_state import resolved_ir
from sciplot_core.plot_engine.peak_intent import PEAK_EDIT
from sciplot_core.plot_ir.figure_document import figure_spec

from .archive_native_review import review_native_candidate
from .attached_repository import AttachedProjectRepository
from .context import digest, load_head, project_query, repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession

_FAMILY = "peak-reviews"
_KIND = "sciplot_private_archive_peak_review"


def _point(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
           choice: dict[str, Any]) -> dict[str, Any]:
    from .project_file_observed_peaks import read_observed_peaks

    observed = read_observed_peaks(session, owner, document, choice["selector"])
    point = next((point for point in observed["candidates"] if point["candidate_id"] == choice["candidate_id"]), None)
    if point is None:
        raise EngineError("plot_intent_peak_candidate_conflict",
                          "Choose a candidate ID observed in this exact selected measurement and window.",
                          action="project.open")
    source = {}
    for axis in ("x", "y"):
        original = observed["coordinates"][axis]["original"]
        row = point["neighbors"][1]["original"][axis]
        source[axis] = {"source_id": original["source_id"], "sha256": original["sha256"],
                        "row_index": row["row_index"], "column_index": original["column_index"]}
    return {**{key: observed[key] for key in ("view_id", "x_scale", "y_scale")},
            "x": point["x"], "y": point["y"],
            "observed_peak": {"layer_id": observed["layer_id"], "point_index": point["point_index"],
                              "polarity": observed["polarity"], "source": source}}


def peak_patch(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
               request: dict[str, Any]) -> PatchRequest:
    if request["base_revision"] != document["revision"]:
        raise EngineError("document_revision_conflict", "Reopen the exact current figure before changing an observed peak.")
    identifier, choice = request["target_id"], request["value"]
    annotation = next((item for item in figure_spec(document)["annotations"] if item["id"] == identifier), None)
    operation = choice["op"]
    if operation == "add":
        if identifier in document["presentation"]["objects"]:
            raise EngineError("plot_intent_peak_target_conflict", "Choose a new stable ID for this observed peak label.")
        annotation = {"id": identifier, "space": "data", "visible": True, "style": {}}
    elif annotation is None or "observed_peak" not in annotation:
        raise EngineError("plot_intent_peak_target_conflict", "Choose an existing observed peak annotation ID.")
    if operation == "remove":
        annotation = None
    else:
        assert annotation is not None
        for field in ("text", "offset_mm"):
            if field in choice:
                annotation[field] = choice[field]
        if not annotation["text"].strip() or hypot(*annotation["offset_mm"]) < 2:
            raise EngineError("plot_intent_peak_display", "Provide text and a label offset of at least 2 mm.")
        if operation in {"add", "rebind"}:
            annotation.update(_point(session, owner, document, choice))
    return admit_patch({**{key: request[key] for key in ("idempotency_key", "plot_id", "base_revision")},
                        "intent_class": "presentation" if operation == "edit" else "scientific",
                        "changes": [{"op": "set", "target": [identifier], "property": PEAK_EDIT, "value": annotation}]})


def _scope(session: ProjectFileSession, request: dict[str, Any], baseline: RevisionToken) -> dict[str, Any]:
    return {"path": str(session.path), "project": session.project_id, "archive_sha256": session.opened_sha256,
            "generation": session.opened_generation, "baseline": baseline.to_payload(),
            "edit_sha256": digest({name: request[name] for name in ("plot_id", "base_revision", "idempotency_key",
                                                                   "property", "target_id", "value")})}


def peak_preview(service: Any, session: ProjectFileSession, owner: AttachedProjectRepository,
                 before: dict[str, Any], request: dict[str, Any], patch: PatchRequest) -> dict[str, Any]:
    from sciplot_core.project_store.runtime import project_runtime

    root = owner.attachment.root
    with project_runtime(session.store), repository_scope(service.repository, capabilities=service.capabilities), project_query(root):
        head = load_head(root)
        require_current(service.backend, head["binding"], input_document=before)
        candidate, changes, _, reexecute = prepare_current_update(root, before, patch)
        if not changes:
            return {"status": "no_change"}
        if reexecute:
            raise EngineError("plot_intent_scientific_change", "An observed peak label must not recalculate the measurements.")
        after = seal_document({**candidate, "revision": before["revision"] + 1})
        before_ir, after_ir = resolved_ir(root, before), resolved_ir(root, after)
        if before_ir["ir_hash"] != head["binding"]["ir_hash"]:
            raise EngineError("plot_intent_peak_binding", "The current figure does not reproduce its sealed baseline.")
    cache = review_root(create=True, family=_FAMILY)
    expire_reviews(cache)
    with TemporaryDirectory(dir=cache, prefix=".review-") as scratch, closing(ManagedVeuszCompiler()) as compiler:
        stage = Path(scratch)
        with compiler.native_scope(), runtime_proof_scope():
            prior = review_native_candidate(before_ir, compiler=compiler)
            later = review_native_candidate(after_ir, compiler=compiler, directory=stage)
        if prior["review"]["compiler_identity"] != later["review"]["compiler_identity"]:
            raise EngineError("plot_intent_peak_review_changed", "The native compiler changed during preview.")
        if not session.matches_path(session.path, exact=True):
            raise EngineError("project_file_save_conflict", "The project changed during peak review. Reopen the current figure.")
        later["review"]["presentation_hash"] = after["presentation_hash"]
        record = {"kind": _KIND, "nonce": uuid4().hex, "scope": _scope(session, request, RevisionToken.of(before)),
                  "review": later["review"], "after_science": after["scientific_hash"],
                  "assets": later["assets"], "patch_digest": patch.digest, "before_image": prior["preview"]["sha256"]}
        review_id = review_digest(record)
        atomic_write_json(stage / "review.json", record)
        stage.rename(cache / review_id)
    return {"status": "needs_review", "changes": changes, "before_preview": prior["preview"],
            "preview": later["preview"], "review": later["review"], "peak_review_id": review_id}


@contextmanager
def peak_selection(session: ProjectFileSession, request: dict[str, Any], baseline: RevisionToken,
                   patch: PatchRequest) -> Iterator[dict[str, Any]]:
    """Use the exact existing comparison asset verifier, not a caller's native bytes."""
    review_id = request["peak_review_id"]
    try:
        with held_review(review_id, family=_FAMILY, kind=_KIND) as held:
            assert held is not None
            stage, record = held
            if (record["scope"] != _scope(session, request, baseline) or record["review"] != request["review"]
                    or record["patch_digest"] != patch.digest):
                raise EngineError("plot_intent_peak_review_changed", "The exact peak location, text or reviewed project changed.")
            assets = record["assets"]
            yield {"baseline": baseline.to_payload(), "export": False, "changed": True, **record["review"],
                   "operation_id": review_id, "peak_review_id": review_id, "candidate_scientific_hash": record["after_science"],
                   "assets": {**assets, "directory": str(stage), "preview": {
                       "path": str(stage / assets["preview"]["file_name"]), "sha256": assets["preview"]["sha256"]}}}
            shutil.rmtree(stage, ignore_errors=True)
    except AssemblyError as exc:
        raise EngineError("plot_intent_peak_review_unavailable", "The exact native peak review is unavailable. Review again.",
                          action="plot.intent") from exc
