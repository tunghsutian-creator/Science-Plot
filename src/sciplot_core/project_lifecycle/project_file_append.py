"""Save admitted Managed figures through the standalone archive owner."""

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.foundation.source_locations import source_location_scope
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.plot_document.schema import PROJECT_FILE_RULES
from sciplot_core.plot_document.stress_relaxation import EVIDENCE, RULE as RELAXATION, validate_relaxation_binding
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_engine.legend_intent import ordinary_line_view
from sciplot_core.plot_document.replicates import CATEGORICAL_OUTPUT_PREFIX
from sciplot_core.plot_engine.contracts import validate_create
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.locators import source_matches
from sciplot_core.project_store.io import STORE
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.source_tables.read_session import table_read_session

from .attached_repository import AttachedProjectRepository
from .attachment_import import entry_for
from .attachment_sources import AttachmentSourceResolver, capture_source
from .attachment_index import Attachment, attachment_id, read_index
from .context import digest, repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .managed_creation import committed_managed_creation
from .project_file import ProjectFileSaveUnconfirmed, create_project_file, open_project_file
from .project_file_summary import axis_edit_targets
from .targets import ManagedCreationLocation


def _admit_project_figure(request: dict[str, Any], *, reviewed_dma: bool = False, reviewed_ftir_stack: bool = False) -> dict[str, Any]:
    request = validate_create(request)
    rules = (*PROJECT_FILE_RULES, *CATEGORICAL_OUTPUT_PREFIX, BOUND_HEATMAP_RULE)
    rule = request.get("rule_id")
    relaxation = rule == RELAXATION and validate_relaxation_binding(request["data_binding"]) is not None
    measured_dma = reviewed_dma and rule == DMA_TEMPERATURE_RULE_ID
    if (rule not in rules and not (relaxation or measured_dma)) or request.get("storage") != "project_store_v2":
        raise EngineError("project_file_append_unsupported", "Supply a resolved archive-supported Managed creation request.",
                          supported_rules=list(rules))
    views = request["template_definition"]["figure_spec"]["views"]
    if any("display_stack" in view for view in views) != (reviewed_ftir_stack and rule == "ftir_spectrum"):
        raise EngineError("ftir_stack_archive_review_required", "Review the exact original FTIR pairs before saving a spectral stack.")
    return request


def _saved(store: FileProjectStore, entry: dict[str, Any], request: dict[str, Any], *,
           archived: bool = False) -> dict[str, Any]:
    owner = AttachedProjectRepository(Attachment(store, entry))
    root = owner.attachment.root
    with owner.query_scope(root):
        state = owner.read(root / "managed-creation.json")
        recorded = (state["request"]["data_binding"]["provenance"]["semantic_task"]["archived_append_request_sha256"]
                    if archived else state["request_hash"])
        if recorded != digest(request):
            raise EngineError("document_idempotency_conflict", "This key belongs to a different request.",
                              action="use_original_request")
        document: dict[str, Any] = owner.load_revision(root, 0)["document"]
        if state["phase"] != "committed" or document["plot_id"] != entry["plot_id"]:
            raise EngineError("project_file_append_unconfirmed", "The saved entry does not identify a completed figure.",
                              action="inspect_project_file")
    return document


@contextmanager
def _relaxation_original(store: FileProjectStore, source: dict[str, Any]) -> Iterator[Path]:
    path, version = Path(source["path"]), source["sha256"]
    try:
        data, _ = capture_source(path)
    except OSError as exc:
        raise EngineError("stress_relaxation_original_unavailable",
                          "Restore the original CSV/TSV selected for this relaxation figure.") from exc
    if sha256(data).hexdigest() != version:
        raise EngineError("stress_relaxation_original_changed",
                          "The original bytes differ from the selected SHA. Review the current source before saving.")
    with TemporaryDirectory(prefix=".relaxation-original-", dir=store.root / STORE) as temporary:
        admitted = Path(temporary) / path.name
        admitted.write_bytes(data)
        admitted.chmod(0o400)
        yield admitted


def _seal(store: FileProjectStore, snapshot: dict[str, Any], key: str, request: dict[str, Any],
          capabilities: dict[str, Any] | None, *, read_path: Path | None = None) -> dict[str, Any]:
    identity = attachment_id(snapshot["project_id"], key)
    namespace = Path(".sciplot_semantic") / identity
    origin = Path(snapshot["locators"][""])
    plot_id = "plot:" + digest([snapshot["project_id"], key])[:24]
    entry = entry_for(store, key=key, figure_id=plot_id, plot_id=plot_id, origin=origin / namespace,
                      managed_output=str(origin / STORE / "semantic-derived" / identity / "output"))
    entry["output_owner"] = "derived"
    attachment = Attachment(store, entry)
    sources = request["data_binding"]["data_sources"]
    original = (_relaxation_original(store, sources[0])
                if request["rule_id"] == RELAXATION and read_path is None else nullcontext(read_path))
    with original as admitted_path:
        pending = tuple(dict(source, actual=str(admitted_path)) if admitted_path is not None else source for source in sources)
        owner = AttachedProjectRepository(attachment, new_sources=pending)
        location = ManagedCreationLocation(attachment.root, attachment.cache / "output", plot_id)
        # One held source scope records the exact bytes and revision in the
        # same ProjectCommands batch that registers this figure.
        with (table_read_session(), repository_scope(owner, capabilities=capabilities), owner.backend_scope(),
              owner.storage_batch(location.root), committed_managed_creation(request, location=location) as head):
            document: dict[str, Any] = head["document"]
            return document


def _result(kind: str, status: str, path: Path, project_id: str, generation: str,
            document: dict[str, Any], *, store: FileProjectStore, key: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if EVIDENCE in document["scientific"]["provenance"]:
        entry = read_index(store)["attachments"][attachment_id(project_id, key)]
        owner = AttachedProjectRepository(Attachment(store, entry))
        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root):
            result["stress_relaxation"] = resolve_provenance_value(root, document, EVIDENCE)["analysis"]
    target = str(path)
    token = RevisionToken.of(document).to_payload()
    if status in {"saved", "already_saved"}:
        # The exact current manifest already owns these preserved originals. The
        # witness is a locator, not a substitute for fresh resume validation.
        manifest = store.observe_members((), generation=generation, projection=False).selected
        originals = {}
        for source in document["scientific"]["data_sources"]:
            locator, raw = source["path"], source["sha256"]
            matches = source_matches(manifest, locator, expected_sha256=raw, source_id=source["source_id"])
            if len(matches) == 1:
                identity = matches[0][0]
                originals[identity, raw, locator] = {"source_id": identity, "sha256": raw, "recorded_source": locator}
        if originals:
            result["saved_witnesses"] = [{"project_id": project_id, "revision_token": token,
                                          "original": original} for original in originals.values()]
    return {"kind": kind, "version": 1, "status": status, "project_file": target,
            "project_id": project_id, "generation": generation,
            "revision_token": token, **result,
            **{name: document[name] for name in ("plot_id", "revision", "scientific_hash", "presentation_hash")},
            "next_step": {"action": "project.open", "arguments": {"target": target, "figure_id": document["plot_id"],
                                                                  "description": {"scope": "summary"}}}}


def project_file_create_xy(path: Path, request: dict[str, Any], *,
                           capabilities: dict[str, Any] | None, reviewed_dma: bool = False, reviewed_ftir_stack: bool = False) -> dict[str, Any]:
    """Build the first figure in private storage and publish one new file."""
    request = _admit_project_figure(request, reviewed_dma=reviewed_dma, reviewed_ftir_stack=reviewed_ftir_stack)
    key = "project-file-create:" + request["idempotency_key"]
    kind = "sciplot_project_file_create"
    if path.exists():
        # Retry from the saved archive before touching sources (which may now
        # be offline). Never adopt or replace a competing save.
        try:
            with open_project_file(path) as session:
                index = read_index(session.store)
                entry = index["attachments"].get(attachment_id(session.project_id, key))
                if entry is not None:
                    return _result(kind, "already_saved", session.path, session.project_id, session.opened_generation,
                                   _saved(session.store, entry, request), store=session.store, key=key)
        except EngineError:
            raise
        except (OSError, ValueError):
            pass  # Not readable as this operation's saved archive; never replace it.
        raise EngineError("project_file_destination_exists", "Choose a new .sciplot filename. The existing destination was not changed.",
                          action="choose_project_file")
    with TemporaryDirectory(prefix="sciplot-create-") as temporary:
        store = FileProjectStore(Path(temporary).resolve())
        initial = store.snapshot(import_legacy=True)
        document = _seal(store, initial, key, request, capabilities)
        generation = store.snapshot()["generation"]
        try:
            receipt = create_project_file(path, store, expected_generation=generation)
        except FileExistsError as exc:
            raise EngineError("project_file_destination_exists", "The .sciplot destination was taken before save. It was not changed.",
                              action="choose_project_file") from exc
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("project_file_save_unconfirmed",
                              "The file may contain this figure. Retry the same request to check its saved key.",
                              action="retry_same_request", plot_id=document["plot_id"]) from exc
        result = _result(kind, "saved", path, receipt.project_id, receipt.generation, document, store=store, key=key)
        if request["rule_id"] == "ordinary_xy":
            spec = figure_spec(document)
            if ordinary_line_view(document, spec) is not None:
                result["edit_targets"] = axis_edit_targets(document, spec)
        return result


def project_file_append_xy(path: Path, request: dict[str, Any], *, expected_generation: str,
                           capabilities: dict[str, Any] | None, expected_project_id: str | None = None,
                           reviewed_dma: bool = False, reviewed_ftir_stack: bool = False) -> dict[str, Any]:
    """Seal one new figure in a private Store batch and publish the accepted generation."""
    from sciplot_core.plot_document.validation import validate_wire

    archived = "archived_source" in request
    named = archived and "mode" in request
    if archived:
        from .project_file_archived_append import archived_append_schema

        validate_wire(request, archived_append_schema(), code="project_file_archived_append_invalid")
    else:
        request = _admit_project_figure(request, reviewed_dma=reviewed_dma, reviewed_ftir_stack=reviewed_ftir_stack)
        if (reviewed_ftir_stack or request["rule_id"] in {RELAXATION, DMA_TEMPERATURE_RULE_ID}) and expected_project_id is None:
            raise EngineError("project_file_identity_conflict", "This measured-science append needs the exact project ID and generation.")

    with open_project_file(path) as session:
        store = session.store
        identity = request["expected_project_id"] if named else expected_project_id
        if identity is not None and identity != session.project_id:
            raise EngineError("project_file_identity_conflict", "Open the project that supplied the exact sealed original.")
        snapshot = store.snapshot()
        generation = snapshot["generation"]
        prefix = "project-file-append-sealed:" if archived else "project-file-append:"
        key = prefix + request["idempotency_key"]
        index = read_index(store, snapshot)
        entry = index["attachments"].get(attachment_id(session.project_id, key))
        status = "already_saved"
        mode = request.get("mode") if named else None
        if mode == "lookup":
            if entry is None:
                if not session.matches_path(session.path):
                    raise EngineError("project_file_generation_conflict", "Read the latest project before checking this approval.")
                return {"kind": "sciplot_project_file_append", "version": 1, "status": "not_found",
                        "project_id": session.project_id, "generation": generation}
            request = {**request, "mode": "apply"}
        if entry is not None:
            if mode == "plan":
                raise EngineError("document_idempotency_conflict", "Check the saved approval or use a different new operation key.")
            document = _saved(store, entry, request, archived=archived)
            if named and not session.matches_path(session.path):
                raise EngineError("project_file_generation_conflict", "Read the latest project before checking the saved figure.")
        else:
            if generation != expected_generation:
                raise EngineError("project_file_generation_conflict", "Read the current project generation before appending.",
                                  action="inspect_project_file", current_generation=generation)
            if archived:
                from .project_file_archived_append import compile_archived_append, named_archived_selection
                from .project_file_sources import archived_source

                selector = request["archived_source"]
                with archived_source(session, selector["source_id"], selector["sha256"]) as (literal, read_path):
                    pending = {**selector, "path": str(literal), "actual": str(read_path)}
                    with source_location_scope(AttachmentSourceResolver(store, (pending,), generation=generation)):
                        prepared = (named_archived_selection(request, literal=literal, read_path=read_path, generation=generation)
                                    if named else compile_archived_append(request, literal=literal, read_path=read_path))
                    if mode == "plan":
                        if not session.matches_path(session.path):
                            raise EngineError("project_file_generation_conflict", "The project changed while reviewing the original.")
                        return {"kind": "sciplot_project_file_append", "version": 1, "project_id": session.project_id,
                                "generation": generation, **prepared}
                    admitted = _admit_project_figure(prepared, reviewed_dma=named and request["rule_id"] == DMA_TEMPERATURE_RULE_ID,
                                                     reviewed_ftir_stack=named and request.get("curve_display") == "stacked_offset")
                    document = _seal(store, snapshot, key, admitted, capabilities, read_path=read_path)
            else:
                document = _seal(store, snapshot, key, request, capabilities)
            generation = store.snapshot()["generation"]
            try:
                session.save(expected_generation=generation)
            except ProjectFileSaveUnconfirmed as exc:
                raise EngineError("project_file_save_unconfirmed",
                                  "The file may contain this figure. Retry the same request to check its saved key.",
                                  action="retry_same_request", plot_id=document["plot_id"]) from exc
            except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
                raise EngineError("project_file_save_conflict", "The project file changed or another writer holds its save lease.",
                                  action="inspect_project_file") from exc
            except (OSError, ValueError) as exc:
                raise EngineError("project_file_save_failed", "The append could not be saved.",
                                  action="retry_same_request") from exc
            status = "saved"
        return _result("sciplot_project_file_append", status, session.path, session.project_id, generation, document, store=store, key=key)
