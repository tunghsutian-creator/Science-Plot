"""Save one original XY change in an exact existing project-file figure."""
from pathlib import Path
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from typing import Any

from sciplot_core.data_mapping.original_tables import source_table_snapshot
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_document.schema import closed, project_file_edit_guards_schema
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.backend import PlotBackend
from sciplot_core.plot_engine.append_source_regions import append_source_candidates
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.managed_source_append import append_curve_display_schema, append_targets
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.runtime import project_runtime
from sciplot_core.source_tables.read_session import with_table_reads

from .admission import admitted
from .attachment_admission import incoming_table_observation, live_series_source_sha, scientific_sources
from .context import repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .head_observation import observe_plot_head
from .journal_identity import saved_command
from .patch_execution import execute_patch
from .ports import ProjectRepository
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_sources import archived_source
from .project_file_page_pins import page_rebinds_schema
from .project_file_summary import project_file_figure
from .repository_router import ComposedProjectRepository

def project_file_series_schema(*, replace: bool = False) -> dict[str, Any]:
    single = _single_series_schema(replace=replace)
    if not replace:
        return {"oneOf": [single, _grouped_series_schema(single), _reviewed_series_approval_schema()]}
    from .project_file_source_correction import correction_schema

    return {"oneOf": [single, correction_schema()]}


def _single_series_schema(*, replace: bool) -> dict[str, Any]:
    string = {"type": "string", "minLength": 1}
    index = {"type": "integer", "minimum": 0}
    proof = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
    schema = closed({
        "plot_id": string, "base_revision": index, "expected_generation": string,
        "source": {**string, "pattern": "^/"},
        "archived_source": closed({"source_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                                   "sha256": proof}),
        "mode": {"enum": ["plan", "apply"]},
        "sheet": string, "x_column": index, "y_column": index,
        **({"replace_layer": string, "review_native": {"const": True}, "page_rebinds": page_rebinds_schema(),
            "conditions": {"type": "object", "additionalProperties": {"type": ["string", "integer", "number"]}}} if replace else {"sample": string, "label": string, "block_id": string}),
        "plan_id": proof, "source_sha256": proof,
    }, ["plot_id", "base_revision", "expected_generation", "mode",
        "x_column", "y_column", "replace_layer" if replace else "sample"])
    schema["oneOf"] = [{"required": ["source"]}, {"required": ["archived_source"]}]
    schema["allOf"] = [{"if": {"properties": {"mode": {"const": "apply"}}},
                        "then": {"required": ["plan_id", "source_sha256"], "not": {"required": ["review_native"]}}}]
    if replace:
        schema["dependentRequired"] = {"page_rebinds": ["review_native"]}
    return schema


def _grouped_series_schema(single: dict[str, Any]) -> dict[str, Any]:
    fields = single["properties"]
    common = ("plot_id", "base_revision", "expected_generation", "source", "archived_source", "source_sha256", "sheet", "block_id")
    axes = ("x_column", "y_column", "sample")
    curve = closed({**{key: fields[key] for key in (*axes, "label")},
                    "display": append_curve_display_schema()}, list(axes))
    guards = project_file_edit_guards_schema()
    schema = closed({**{key: fields[key] for key in common}, **guards, "mode": {"const": "plan"},
                     "curves": {"type": "array", "minItems": 1, "maxItems": 32, "items": curve}},
                    ["mode", "plot_id", "base_revision", "expected_generation", "curves", *guards])
    return {**schema, "oneOf": single["oneOf"]}


def _reviewed_series_approval_schema() -> dict[str, Any]:
    return closed({"mode": {"enum": ["approve", "lookup", "cancel", "review_preview"]},
                   "expected_project_id": project_file_edit_guards_schema()["expected_project_id"],
                   "review_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"}})


def _identity(request: dict[str, Any], project_id: str, source_sha256: str) -> str:
    return canonical_json_sha256([project_id, source_sha256, {key: value for key, value in request.items()
                                if key not in {"mode", "plan_id", "source_sha256"}}])


def _saved(owner: Any, plan_id: str, *, replace: bool) -> dict[str, Any] | None:
    root = owner.attachment.root
    path = transaction_path(root, "archive-series:" + plan_id)
    with owner.query_scope(root):
        if not owner.exists(path):
            return None
        transaction = owner.read(path)
        command = saved_command(transaction)
        expected = "source.sha256" if replace else "source.append"
        if (command is None or command.kind != "patch" or transaction["phase"] != "complete"
                or transaction["request"]["changes"][0]["property"] != expected):
            raise EngineError("project_file_series_unconfirmed", "Reopen the project before retrying this series.",
                              action="inspect_project_file")
        document: dict[str, Any] = transaction["document"]
        accepted = owner.load_revision(root, document["revision"])["document"]
        if any(document[key] != accepted[key] for key in ("plot_id", "scientific_hash", "presentation_hash")):
            raise EngineError("project_file_series_unconfirmed", "The recorded series is not a saved revision of this project.",
                              action="inspect_project_file")
        return document


@contextmanager
def _series_source(session: ProjectFileSession, owner: Any, request: dict[str, Any]) -> Iterator[tuple[Path, Path | None]]:
    if "archived_source" in request:
        selector = request["archived_source"]
        with archived_source(session, selector["source_id"], selector["sha256"]) as (literal, sealed):
            if not literal.is_absolute():
                raise EngineError("project_file_source_not_original",
                                  "Choose a saved version with its exact original locator.")
            yield literal, sealed
    else:
        path = Path(request["source"])
        with incoming_table_observation(owner, path, expected_sha256=request.get("source_sha256")):
            yield path, None


def verify_series_source(session: ProjectFileSession, request: dict[str, Any], expected_sha256: str) -> None:
    """Check the same source authority again at the final reviewed save boundary."""
    if "archived_source" not in request:
        live_series_source_sha(Path(request["source"]), expected_sha256=expected_sha256)
        return
    selector = request["archived_source"]
    if selector["sha256"] != expected_sha256:
        raise EngineError("managed_append_source_changed", "Read the same exact saved original version again.")
    with archived_source(session, selector["source_id"], expected_sha256):
        return


def _patch(request: dict[str, Any], document: dict[str, Any], root: Path,
           project_id: str, path: Path, sealed: Path | None) -> tuple[dict[str, Any], str, str, dict[str, Any], dict[str, Any] | None]:
    if document["scientific"]["provenance"]["managed"].get("rule_id") != "ordinary_xy":
        raise EngineError("project_file_series_unsupported", "Choose a saved ordinary XY figure for adding a source series.")
    targets = append_targets(document, root=root)
    if len(targets) != 1:
        raise EngineError("project_file_series_unsupported", "Choose an ordinary XY figure with one unambiguous original-value view.")
    sheet = request.get("sheet")
    snapshot = source_table_snapshot(path, rule_id="ordinary_xy", sheets=[sheet] if sheet is not None else None,
                                     expected_sha256=request.get("archived_source", {}).get("sha256") if sealed is not None else None,
                                     read_path=sealed)
    if snapshot is None:
        raise EngineError("managed_append_source_unsupported", "Choose an original CSV, TSV or Excel table.")
    sha = snapshot["file_sha256"]
    if request.get("source_sha256", sha) != sha:
        raise EngineError("managed_append_source_changed", "The original table changed after it was planned. Plan against its current bytes.")
    grouped = "curves" in request
    pairs = request["curves"] if grouped else [request]
    indices = {pair[axis] for pair in pairs for axis in ("x_column", "y_column")}
    candidates = append_source_candidates(snapshot, read_path=sealed)
    block_id = request.get("block_id")
    column_matches = [candidate for candidate in candidates
                      if indices <= {column["index"] for column in candidate["columns"]}]
    plan_id = _identity(request, project_id, sha)
    if "replace_layer" in request:
        from .project_file_series_replacement import replacement_change

        change, selection, witness = replacement_change(request, document, root, snapshot, column_matches, literal=path, read_path=sealed)
        return {"plot_id": document["plot_id"], "base_revision": document["revision"],
                "idempotency_key": "archive-series:" + plan_id, "intent_class": "scientific",
                "changes": [change]}, plan_id, sha, selection, witness
    matches = [candidate for candidate in column_matches if block_id is None or candidate["block_id"] == block_id]
    # Generic ordinary input can contain adjacent blocks with identical bounds
    # and metadata. A physical sheet/region, not a candidate label, owns rows.
    selections = {canonical_json_sha256(item["table_selection"]): item["table_selection"] for item in matches}
    if len(selections) != 1:
        message = "Choose the exact worksheet and original physical X and Y columns."
        details: dict[str, Any] = {"candidates": candidates[:32]}
        message += " For multiple row blocks with those columns, choose a returned block_id on the selected sheet."
        if any(candidate not in details["candidates"] for candidate in column_matches):
            details["block_choices"] = [
                {"block_id": candidate["block_id"], "test_name": candidate.get("test_name"),
                 **{key: candidate["table_selection"][key] for key in ("sheet", "data_start_row", "data_end_row")}}
                for candidate in column_matches
            ]
            message += " See block_choices for all matching original blocks and row ranges."
        raise EngineError("managed_append_table_ambiguous", message, action="select_source_columns", **details)
    selection = next(iter(selections.values()))
    curves = []
    scientific_curves = []
    for pair in pairs:
        curve = {"sample": pair["sample"], "x_column_index": pair["x_column"], "y_column_index": pair["y_column"]}
        scientific_curves.append(curve)
        display = {**pair.get("display", {}), **({"label": pair["label"]} if "label" in pair else {})}
        curves.append({**curve, **({"display": display} if grouped and display else display)})
    source_key = canonical_json_sha256([document["plot_id"], str(path), sha, selection, scientific_curves]) if grouped else plan_id
    value = {"source": {"path": str(path), "sha256": sha,
                        "source_id": "raw:added:" + source_key[:24], "table_selection": selection},
             "curves": curves}
    change = {"op": "set", "target": [next(iter(targets))], "property": "source.append", "value": value}
    return {"plot_id": document["plot_id"], "base_revision": document["revision"],
            "idempotency_key": "archive-series:" + plan_id, "intent_class": "scientific",
            "changes": [change]}, plan_id, sha, selection, None


def _result(status: str, session: Any, document: dict[str, Any], generation: str,
            *, replace: bool, **details: Any) -> dict[str, Any]:
    target, plot = str(session.path), document["plot_id"]
    kind = "sciplot_project_file_replace_series_source" if replace else "sciplot_project_file_add_series"
    return {"kind": kind, "version": 1, "status": status,
            "project_file": target, "project_id": session.project_id, "generation": generation,
            **({"revision_token": RevisionToken.of(document).to_payload()} if details.get("saved") else {}),
            **{key: document[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")},
            "next_step": {"action": "project.open", "arguments": {"target": target, "figure_id": plot,
                                                                   "description": {"scope": "summary"}}},
            **details}


def apply_private_source_patch(owner: Any, before: dict[str, Any], patch: dict[str, Any], *,
                               backend: PlotBackend, decide: Callable[[Path, dict[str, Any]], dict[str, Any]],
                               sealed: dict[tuple[str, str], Path] | None = None,
                               prepared_write: bool = False) -> dict[str, Any]:
    """Run the existing scientific native owner, without writing a portable file."""
    root = owner.attachment.root
    read_window = owner.attachment.store._validation_window
    with scientific_sources(owner, patch, sealed=sealed):
        with owner.lease(root), ExitStack() as admission:
            # The exact private attachment is fixed during each metadata
            # observation; native attempts and writes stay between read windows.
            with read_window():
                admission.enter_context(admitted(root, "patch", patch))
            prepared = execute_patch(root, patch, backend, defer_export=True, prepared_write=prepared_write,
                                     read_window=read_window)
        edited = (decide(root, {"decision_id": prepared["decision_id"], "base_revision": before["revision"],
                                "accept": True}) if prepared.get("status") == "needs_review" else prepared)
    if edited.get("status") != "complete":
        raise EngineError("project_file_series_not_saved",
                          "The series change did not pass native preview and commit; the file was not replaced.",
                          native_error=(edited.get("error") or {}).get("reason_code"))
    head = observe_plot_head(root, owner=owner)
    if head is None or head["document"]["revision"] != before["revision"] + 1:
        raise EngineError("project_file_series_not_saved", "The private transaction did not advance the selected figure by one revision.")
    # This disposable derivative is evidence for the previous revision only.
    owner.runtime_path(root / "export-cache.json").unlink(missing_ok=True)
    result: dict[str, Any] = head["document"]
    return result


@with_table_reads
def add_project_file_series(path: Path, request: dict[str, Any], *, repository: ProjectRepository,
                            capabilities: dict[str, Any] | None, backend: PlotBackend,
                            decide: Callable[[Path, dict[str, Any]], dict[str, Any]], replace: bool = False) -> dict[str, Any]:
    """Plan against exact source bytes, then save the audited scientific delta."""
    validate_wire(request, project_file_series_schema(replace=replace), code="project_file_series_invalid_request")
    if replace and ("shared_source" in request or "review_id" in request or "operations" in request):
        from .project_file_source_correction import correct_shared_source

        return correct_shared_source(path, request, repository=repository, capabilities=capabilities,
                                     backend=backend, decide=decide, apply_private=apply_private_source_patch)
    if "review_id" in request:
        from .project_file_correction_review import use_correction_review

        return use_correction_review(path, request, append=True, verify_source=verify_series_source)
    grouped = "curves" in request
    if "source" in request:
        request = {**request, "source": str(canonical_path(Path(request["source"])))}
    elif "source_sha256" in request and request["source_sha256"] != request["archived_source"]["sha256"]:
        raise EngineError("project_file_series_plan_changed", "Plan again for this exact saved original version.")
    with project_file_figure(path, request["plot_id"], exact_plot_id=True) as (session, opened_owner, before):
        root = opened_owner.attachment.root
        if grouped and request["expected_project_id"] != session.project_id:
            raise EngineError("project_file_identity_conflict", "Open the exact project selected for this source review.")
        apply = request["mode"] == "apply"
        if apply:
            plan_id = _identity(request, session.project_id, request["source_sha256"])
            if plan_id != request["plan_id"]:
                raise EngineError("project_file_series_plan_changed", "Plan again for this exact figure, source and column selection.")
            published = _saved(opened_owner, plan_id, replace=replace)
            if published is not None:
                return _result("already_saved", session, published, session.opened_generation, replace=replace, saved=True)
        if (before["revision"] != request["base_revision"]
                or session.opened_generation != request["expected_generation"]
                or grouped and RevisionToken.of(before).to_payload() != request["expected_revision"]):
            raise EngineError("project_file_series_revision_conflict", "Reopen the exact figure and plan against its current revision and project generation.",
                              action="inspect_project_file", current_revision=before["revision"],
                              current_generation=session.opened_generation)
        with project_runtime(session.store), repository_scope(repository, capabilities=capabilities):
            # The path-bound backend and transaction writer must share one
            # archive attachment and invocation-local source declarations.
            if not isinstance(repository, ComposedProjectRepository):
                raise EngineError("project_file_series_unsupported", "Adding a series requires the composed Managed runtime.")
            owner = repository.select(opened_owner.attachment)
            if replace and request.get("review_native"):
                from .project_file_correction_inputs import replacement_source
                from .project_file_correction_review import stage_correction_review

                with replacement_source(session, request, expected_sha256=request.get("source_sha256")) as source:
                    with owner.backend_scope(), owner.lease(root):
                        patch, _, sha, selection, witness = _patch(
                            request, before, root, session.project_id, source.literal, source.read_path)
                    return stage_correction_review(session, request,
                        _result("needs_review", session, before, session.opened_generation, replace=True, saved=False,
                                replacement_sha256=sha, page_bindings=[], selection=selection,
                                uses=[{"plot_id": before["plot_id"], "rule_id": "ordinary_xy",
                                       "revision_token": RevisionToken.of(before).to_payload()}],
                                selection_witnesses=[witness]),
                        [(opened_owner, before, patch, None)], source, repository, capabilities,
                        backend=backend, decide=decide, apply_private=apply_private_source_patch)
            with owner.backend_scope():
                with _series_source(session, owner, request) as (literal, sealed):
                    with owner.lease(root):
                        patch, plan_id, sha, selection, witness = _patch(request, before, root, session.project_id, literal, sealed)
                if not grouped:
                    originals = {(str(literal), sha): sealed} if sealed is not None else None
                    if not apply:
                        with scientific_sources(owner, patch, sealed=originals), owner.lease(root):
                            _, diff, _, _ = prepare_current_update(root, before, patch)
                        extra: dict[str, Any] = {}
                        if replace:
                            from sciplot_core.panel_assembly.document import archive_figure_binding
                            from .project_file_source_usage import source_change_page_impact

                            old = archive_figure_binding(session.project_id, before)
                            # Legacy plan has no saved prospective revision; only native review supplies that binding.
                            extra = {"selection_witnesses": [witness], "page_impact": source_change_page_impact(
                                session, {old["plot_id"]: old}, include_unaffected=True)}
                        return _result("ready", session, before, session.opened_generation, replace=replace, saved=False,
                                       selection={**diff[0]["after"], **({"table_selection": selection,
                                           "layer_id": request["replace_layer"], "x_column": request["x_column"],
                                           "y_column": request["y_column"]} if replace else {})},
                                       apply_request={**request, "mode": "apply", "plan_id": plan_id, "source_sha256": sha}, **extra)
                    saved = apply_private_source_patch(owner, before, patch, backend=backend, decide=decide, sealed=originals)
        if grouped:
            from .project_file_correction_inputs import ReplacementSource
            from .project_file_correction_review import stage_correction_review

            common = _result("needs_review", session, before, session.opened_generation,
                             replace=False, saved=False, source_sha256=sha,
                             before_revision=RevisionToken.of(before).to_payload())
            return stage_correction_review(session, request, common, [(opened_owner, before, patch, None)],
                ReplacementSource(literal, sealed or literal, sha, sealed is not None), repository, capabilities,
                append=True, backend=backend, decide=decide, apply_private=apply_private_source_patch)
        generation = session.store.snapshot()["generation"]
        if not replace:
            verify_series_source(session, request, sha)
        try:
            session.save(expected_generation=generation)
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("project_file_save_unconfirmed", "Retry this exact request to check whether the series was saved.",
                              action="retry_same_request") from exc
        except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
            raise EngineError("project_file_save_conflict", "The project changed before save; this request did not replace it.",
                              action="inspect_project_file") from exc
        return _result("saved", session, saved, generation, replace=replace, saved=True)
