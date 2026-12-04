"""Review a private scientific source overlay; publish only its sealed writes."""
from contextlib import contextmanager
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import json
import shutil
from tempfile import TemporaryDirectory
from typing import Any, Iterator
from uuid import uuid4

from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.foundation.source_locations import source_location_scope
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.native_process import runtime_proof_scope, verified_runtime_identity
from sciplot_core.panel_assembly.archive_review_storage import (
    expire_reviews, held_review, read_review_file, review_digest, review_root,
)
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_backends.managed import compiler_identity
from sciplot_core.plot_document.model import seal_document
from sciplot_core.project_commands import MembershipRead, PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.runtime import project_runtime

from .attachment_index import INDEX
from .attachment_sources import AttachmentSourceResolver, prepared_sources, record_sources
from .attached_repository import AttachedProjectRepository
from .managed_creation import bind_managed_member, new_managed_member
from .context import digest, repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_correction_inputs import ReplacementSource, verify_replacement_source
from .project_file_catalog import project_file_read_session, saved_project_file_entries, saved_project_file_figure
from .project_file_source_usage import source_change_page_impact
from .project_file_page_pins import prepare_page_rebind

_FAMILY = "correction-reviews"
_KIND = "sciplot_private_source_correction_review"
_PREFIX = "archive-reviewed-source:"
_ADAPTER = "project_file_shared_source_correction"
_APPEND_FAMILY = "series-reviews"
_APPEND_KIND = "sciplot_private_source_append_review"
_APPEND_PREFIX = "archive-reviewed-series:"
_APPEND_ADAPTER = "project_file_reviewed_source_append"


def replay_correction(session: ProjectFileSession, key: str, request: dict[str, Any], *,
                      append: bool = False) -> dict[str, Any] | None:
    saved = ProjectCommands(session.store).query(key)
    if saved is None:
        return None
    metadata = saved["metadata"]["request"]
    if metadata.get("adapter") != (_APPEND_ADAPTER if append else _ADAPTER) or metadata.get("request_sha256") != digest(request):
        raise EngineError("document_idempotency_conflict", "This correction key belongs to another exact request.")
    if saved["phase"] != "complete":
        raise EngineError("project_file_save_unconfirmed", "The archive does not contain a complete correction.")
    entries = saved_project_file_entries(session)
    for token in [*saved["result"]["modified"], *saved["result"].get("created", ())]:
        owner, _ = saved_project_file_figure(session, token["plot_id"], exact_plot_id=True, entries=entries)
        root = owner.attachment.root
        with owner.query_scope(root):
            document = owner.load_revision(root, token["revision"])["document"]
        if RevisionToken.of(document).to_payload() != token:
            raise EngineError("project_file_save_unconfirmed", "A corrected revision no longer matches its receipt.")
    result: dict[str, Any] = saved["result"]
    return {**result, "status": "already_saved", "generation": saved["generation"], "project_file": str(session.path)}


@contextmanager
def _held(review_id: str, *, append: bool) -> Iterator[tuple[Path, dict[str, Any]] | None]:
    try:
        with held_review(review_id, allow_absent=True, family=_APPEND_FAMILY if append else _FAMILY,
                         kind=_APPEND_KIND if append else _KIND) as item:
            yield item
    except AssemblyError as exc:
        code = exc.code.replace("assembly", "project_file_series" if append else "project_file_correction", 1)
        message = "This exact source review is busy, missing or altered." if append else "This exact correction review is busy, missing or altered. Inspect its saved status."
        raise EngineError(code, message) from exc


def _image(stage: Path, name: str, preview: dict[str, Any]) -> dict[str, str]:
    data = read_review_file(Path(preview["path"]), expected=preview["sha256"], contents=True)
    assert data is not None
    (stage / name).write_bytes(data)
    return {"file": name, "sha256": preview["sha256"], "mime_type": "image/png"}


def _show(stage: Path, record: dict[str, Any], *, status: str = "needs_review") -> dict[str, Any]:
    images = []
    for item in record["images"]:
        row = {key: value for key, value in item.items() if key not in {"before_preview", "preview"}}
        for side in ("before_preview", "preview"):
            if side not in item:
                continue
            selected = item[side]
            path = stage / selected["file"]
            read_review_file(path, expected=selected["sha256"])
            row[side] = {"path": str(path), "sha256": selected["sha256"], "mime_type": selected["mime_type"]}
        images.append(row)
    selection = {"selection": record["selection"], "saved": False} if "selection" in record else {}
    return {**record["common"], **selection, "status": status, "generation": record["generation"], "review_id": stage.name,
            "apply_request": {"mode": "approve", "expected_project_id": record["common"]["project_id"], "review_id": stage.name},
            "images": images}


def _put(stage: Path, data: bytes) -> str:
    sha = sha256(data).hexdigest()
    path = stage / sha
    if not path.exists():
        path.write_bytes(data)
    return sha


@dataclass
class CheckpointMembers:
    retests: list[tuple[Any, dict[str, Any], dict[str, Any]]] = field(default_factory=list)
    additions: dict[str, dict[str, Any]] = field(default_factory=dict)
    addition_uses: dict[str, dict[str, Any]] = field(default_factory=dict)
    comparison_updates: list[dict[str, Any]] = field(default_factory=list)
    new_comparisons: list[dict[str, Any]] = field(default_factory=list)


def checkpoint_slot(request: dict[str, Any]) -> str:
    return f"semantic-checkpoints/{digest(request['idempotency_key'])}.json"


def checkpoint_replay(session: ProjectFileSession, request: dict[str, Any]) -> dict[str, Any] | None:
    name = checkpoint_slot(request)
    if name not in session.store.observe_members((), projection=False).selected["files"]:
        return None
    saved = json.loads(session.store.read_bytes(name))
    if saved["request_sha256"] != digest(request):
        raise EngineError("document_idempotency_conflict", "This checkpoint key belongs to different experiments.")
    result = replay_correction(session, _PREFIX + saved["review_id"], {
        "mode": "approve", "expected_project_id": session.project_id, "review_id": saved["review_id"],
    })
    if result is None:
        raise EngineError("project_file_save_unconfirmed", "The checkpoint's exact receipt is unavailable.")
    return {**result, "saved": True}


def _native_image(stage: Path, index: int, after: dict[str, Any], binding: dict[str, Any],
                  review: dict[str, Any], before: dict[str, Any] | None = None) -> dict[str, Any]:
    if (review["scientific_audit"]["status"] != "passed"
            or (before is not None and review.get("before_native", {}).get("scientific_audit") != "passed")
            or review["compiler_identity"] != compiler_identity()):
        raise EngineError("project_file_correction_review_changed", "Every changed or new figure needs an exact native review.",
                          plot_id=after["plot_id"])
    image = {"plot_id": after["plot_id"], "after_revision": RevisionToken.of(after).to_payload(),
             "scientific_audit": "passed", "native_state_hash": review["native_state_hash"], "ir_hash": binding["ir_hash"],
             "clipped_geometry": review.get("clipped_geometry", []),
             "preview": _image(stage, f"{index}-after.png", review["preview"])}
    if before is not None:
        image.update(before_revision=RevisionToken.of(before).to_payload(), before_native=review["before_native"],
                     before_preview=_image(stage, f"{index}-before.png", review["before_preview"]))
    return image


def _stage_scalar_ir(stage, owner, document, binding):
    """Keep the raw scalar's reviewed derivative for the offline archive reader."""
    from sciplot_core.plot_engine.managed_delivery_data import capture_plot_data

    ir_hash = binding["ir_hash"]
    ir = owner.runtime_path(Path(binding["ir_path"]))
    if ir != owner.attachment.cache / "state" / "ir" / (ir_hash + ".json"):
        raise EngineError("project_file_correction_review_changed", "The reviewed scalar IR has the wrong owner.")
    data = capture_plot_data(ir, expected={"ir_hash": ir_hash, **{
        key: document[key] for key in ("scientific_hash", "presentation_hash")}})
    return {"plot_id": document["plot_id"], "ir_hash": ir_hash, "file": _put(stage, data.snapshot["bytes"])}



def _source_declarations(request: dict[str, Any], sealed: dict[tuple[str, str], Path]) -> list[dict[str, Any]]:
    return [{**item, "actual": str(sealed[(item["path"], item["sha256"])]), "captured": None}
            for item in request["data_binding"]["data_sources"] if (item["path"], item["sha256"]) in sealed]


def _collect(session: ProjectFileSession, stage: Path, patches: list[Any], replacement: ReplacementSource | tuple[ReplacementSource, ...],
             repository: Any, capabilities: Any, *, append: bool, backend: Any, decide: Any,
             apply_private: Any, checkpoint: CheckpointMembers | None = None, group_key: str | None = None) -> dict[str, Any]:
    from .project_file_managed_group import _prepare_group

    writes: dict[str, bytes | None] = {}
    reads: dict[str, str | None] = {}
    prefixes: set[str] = set()
    images, modified, created, comparison_report = [], [], [], []
    new_comparisons, new_figures, corrected_groups = [], [], []
    raw_heads = {}
    scalar_irs = []
    selection = {}
    inputs = replacement if isinstance(replacement, tuple) else (replacement,)
    sealed = {(str(item.literal), item.sha256): item.read_path for item in inputs}
    private_original = sealed if not append or inputs[0].archived else None
    store = session.store
    owner = None

    def merge(new_writes, new_reads, directories=()):
        if writes.keys() & new_writes.keys() or any(name in reads and reads[name] != sha for name, sha in new_reads.items()):
            raise EngineError("project_file_correction_conflict", "The reviewed figures do not occupy one exact archive generation.")
        writes.update(new_writes)
        reads.update(new_reads)
        prefixes.update(directories)

    with project_runtime(store), repository_scope(repository, capabilities=capabilities):
        snapshot = store.snapshot()
        reads[INDEX] = snapshot["files"][INDEX]["sha256"]
        for discovered, before, patch, usage in patches:
            owner = repository.select(discovered.attachment)
            root = owner.attachment.root
            with owner.prepare_existing_member(snapshot) as batch, owner.backend_scope():
                after = apply_private(owner, before, patch, backend=backend, decide=decide, sealed=private_original, prepared_write=True)
                tx = owner.read(transaction_path(root, patch["idempotency_key"]))
                if append:
                    change, = tx["diff"]
                    if change["property"] != "source.append" or len(patches) != 1:
                        raise EngineError("project_file_series_review_changed", "Review one exact append to one saved figure.")
                    selection = change["after"]
                if usage is not None and usage.get("source_version") == "reissued":
                    from .project_file_frequency_correction import frequency_plotted_delta

                    usage["plotted_changed_layers"] = frequency_plotted_delta(owner, before, after, usage["curves"])
                image = _native_image(stage, len(images) + 1, after, tx["binding"], tx["review"], before)
                images.append(image)
                modified.append(image["after_revision"])
                raw_heads[after["plot_id"]] = after
                from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
                if after["scientific"]["provenance"]["managed"]["rule_id"] == BOUND_HEATMAP_RULE:
                    scalar_irs.append(_stage_scalar_ir(stage, owner, after, tx["binding"]))
                merge(batch.writes, batch.reads, batch.directories)

        if checkpoint is not None:
            for discovered, before, request in checkpoint.retests:
                owner = AttachedProjectRepository(discovered.attachment, new_sources=_source_declarations(request, sealed))
                root, output = owner.attachment.root, owner.attachment.output
                assert output is not None
                with owner.prepare_existing_member(snapshot) as batch, owner.backend_scope(), repository_scope(owner, capabilities=capabilities):
                    head = owner.load_head(root)
                    if RevisionToken.of(head["document"]) != RevisionToken.of(before):
                        raise EngineError("batch_revision_conflict", "Review the current exact retest figure.")
                    candidate = new_managed_member(request, before["plot_id"])
                    candidate["revision"] = before["revision"] + 1
                    after, prepared = bind_managed_member(root, seal_document(candidate), output)
                    with TemporaryDirectory(dir=stage, prefix=".render-") as folder:
                        review = backend.preview_prepared(before, head["binding"], prepared, Path(folder), compare=True)
                        image = _native_image(stage, len(images) + 1, after, prepared.binding, review, before)
                    owner.commit(root, after, prepared.binding, "archive-checkpoint-retest")
                    images.append(image)
                    modified.append(image["after_revision"])
                    raw_heads[after["plot_id"]] = after
                    merge(batch.writes, batch.reads, batch.directories)

        declarations = [source for name, data in writes.items() if data is not None
                        for source in record_sources(name, json.loads(data))]
        if checkpoint is not None:
            declarations.extend(source for request in checkpoint.additions.values()
                                for source in request["data_binding"]["data_sources"])
        incoming = [{**source, "actual": str(sealed[(source["path"], source["sha256"])]), "captured": None}
                    for source in declarations if (source["path"], source["sha256"]) in sealed]
        if owner is None:
            # New-only checkpoint has no existing writable member. The same
            # captured inputs are admitted at the project, not a donor curve.
            with source_location_scope(AttachmentSourceResolver(store, incoming)):
                sources = prepared_sources(store, declarations, snapshot=snapshot)
        else:
            with owner.backend_scope(), owner._source.get().declaration_scope(incoming):
                sources = prepared_sources(store, declarations, snapshot=snapshot)
        if checkpoint is not None and checkpoint.additions:
            assert group_key is not None

            def native_new(new_owner, document, prepared, *, offset=0):
                with TemporaryDirectory(dir=stage, prefix=".render-") as folder:
                    review = backend.preview_prepared(document, prepared.binding, prepared, Path(folder), compare=False)
                    image = _native_image(stage, len(images) + offset + 1, document, prepared.binding, review)
                images.append(image)
                created.append(image["after_revision"])
                from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
                if document["scientific"]["provenance"]["managed"]["rule_id"] == BOUND_HEATMAP_RULE:
                    scalar_irs.append(_stage_scalar_ir(stage, new_owner, document, prepared.binding))

            prepared_group = _prepare_group(store, snapshot, group_key, tuple(checkpoint.additions),
                                           checkpoint.additions, sources, capabilities=capabilities,
                                           review_member=native_new)
            merge(prepared_group.writes, {name: snapshot["files"].get(name, {}).get("sha256")
                                         for name in prepared_group.writes})
        if checkpoint is not None and (checkpoint.comparison_updates or checkpoint.new_comparisons):
            from .project_file_comparison_checkpoint import prepare_checkpoint_comparisons

            def comparison_image(index, after, binding, review, before):
                return _native_image(stage, len(images) + index + 1, after, binding, review, before)

            initial_count = len(created)
            ids = dict(zip(checkpoint.additions, created, strict=True))
            comparison_report, reviewed, batches, sources, new_group, new_comparisons, corrected_groups = prepare_checkpoint_comparisons(session, snapshot, raw=raw_heads,
                created=created,writes=writes,sources=sources,updates=checkpoint.comparison_updates,key=group_key,
                stage=stage,backend=backend,capabilities=capabilities,native_image=comparison_image,
                prepared_scalar_irs={row["plot_id"]: row["ir_hash"] for row in scalar_irs},
                new_pairs=checkpoint.new_comparisons, addition_ids=ids,
                native_new=native_new if checkpoint.new_comparisons else None)
            images.extend(reviewed)
            modified.extend(item["after_revision"] for item in reviewed)
            for batch in batches:
                merge(batch.writes,batch.reads,batch.directories)
            if new_group is not None:
                paired = dict(new_group.writes)
                writes[INDEX] = paired.pop(INDEX)
                merge(paired, {name: snapshot["files"].get(name, {}).get("sha256") for name in paired})
                new_figures = new_group.result["figures"]
                assert len(created) == initial_count + len(new_figures)
        memberships = [MembershipRead.capture(snapshot["files"], prefix).to_payload() for prefix in sorted(prefixes)]
    return {"writes": {name: None if data is None else _put(stage, data) for name, data in writes.items()},
            "reads": reads, "memberships": memberships, "images": images, "modified": modified,
            **({"created": created} if checkpoint is not None else {}),
            **({"new_comparisons": new_comparisons, "new_comparison_figures": new_figures} if new_comparisons else {}),
            **({"grouped_corrections": corrected_groups} if corrected_groups else {}),
            **({"scalar_irs": scalar_irs} if scalar_irs else {}),
            **({"comparison_impact": comparison_report} if comparison_report else {}),
            **({"selection": selection} if append else {}),
            "sources": [{**source.descriptor(), "file": _put(stage, source.data)} for source in sources]}



def stage_correction_review(session: ProjectFileSession, request: dict[str, Any], common: dict[str, Any],
                            patches: list[Any], replacement: ReplacementSource | tuple[ReplacementSource, ...], repository: Any,
                            capabilities: Any, *, append: bool = False, checkpoint: CheckpointMembers | None = None, **execute: Any) -> dict[str, Any]:
    """Only this short-lived private receipt survives the unapproved operation."""
    cache = review_root(create=True, family=_APPEND_FAMILY if append else _FAMILY)
    expire_reviews(cache)
    with TemporaryDirectory(dir=cache, prefix=".review-") as folder, runtime_proof_scope():
        stage = Path(folder)
        runtime = verified_runtime_identity()
        prepared = _collect(session, stage, patches, replacement, repository, capabilities, append=append,
                            checkpoint=checkpoint, group_key=digest(request) if checkpoint is not None else None, **execute)
        if not append:
            from sciplot_core.panel_assembly.document import archive_figure_binding

            old = {document["plot_id"]: archive_figure_binding(session.project_id, document)
                   for _, document, _, _ in patches}
            if checkpoint is not None:
                old.update({document["plot_id"]: archive_figure_binding(session.project_id, document)
                            for _, document, _ in checkpoint.retests})
            if effects := prepared.pop("comparison_impact", None):
                common["comparison_impact"] = effects
                for row in effects:
                    if row["status"] == "refreshed":
                        token = row["expected_revision"]
                        old[row["plot_id"]] = archive_figure_binding(session.project_id, token)
                        common["uses"].append({"plot_id": row["plot_id"], "action":"comparison_refresh",
                                               "revision_token":token, "changed_columns": []})
            new = {token["plot_id"]: archive_figure_binding(session.project_id, token) for token in prepared["modified"]}
            impact = common["page_impact"] = source_change_page_impact(session, old, new, include_unaffected=True)
            by_panel = {(item["page_id"], item["panel_id"]): item for item in impact}
            if checkpoint is not None:
                # Read held pages once for all corrected/retested heads. Their
                # consumers keep the respective existing wire shapes.
                bindings = {(row["page_id"], row["panel_id"]): row for row in common["page_bindings"]}
                references = {}
                for row in impact:
                    if row["status"] == "unaffected":
                        continue
                    key = row["page_id"], row["panel_id"]
                    bindings[key] = {**row, "impact": "changed"}
                    figure = row["binding"]["plot_id"]
                    pages = references.setdefault(figure, {})
                    pages.setdefault(row["page_id"], {"page_id": row["page_id"], "name": row["page_name"],
                                                        "panels": []})["panels"].append(row["panel_id"])
                common["page_bindings"] = list(bindings.values())
                for item in common["uses"]:
                    if item.get("action") == "scoped_retest":
                        item["impact"]["referencing_pages"] = list(references.get(item["plot_id"], {}).values())
            rebound = {}
            for row in request.get("page_rebinds", []):
                old_page = row["expected_page"]
                page_id = old_page["page_id"]
                if page_id in rebound:
                    raise EngineError("source_page_pin_conflict", "Select each paper page only once.", page_id=page_id)
                member, encoded, name, token = prepare_page_rebind(session, row, new, current_token=True)
                prepared["writes"][member] = _put(stage, encoded)
                prepared["reads"][member] = old_page["member_sha256"]
                rebound[page_id] = token
                for item in row["panels"]:
                    by_panel[page_id, item["panel_id"]]["action"] = "rebind"
            if rebound:
                common["rebound_pages"] = list(rebound.values())
        if checkpoint is not None:
            if grouped := prepared.pop("grouped_corrections", None):
                common["grouped_corrections"] = grouped
            if paired := prepared.pop("new_comparisons", None):
                from sciplot_core.panel_assembly.archive_pages import page_members
                from .project_file_page_pins import prepare_new_pages

                new_figures = prepared.pop("new_comparison_figures")
                layout = {**request["comparison_page"], "rows": len(new_figures), "columns": 1,
                          "panels": [{"item_id": row["figure_id"], "row": i, "column": 0}
                                     for i, row in enumerate(new_figures)]}
                before_members = session.store.observe_members(generation=session.opened_generation, projection=False).selected["files"]
                held_pages, tokens = prepare_new_pages(session.project_id, page_members(before_members), [layout], new_figures)
                for member, encoded in held_pages.items():
                    prepared["writes"][member] = _put(stage, encoded)
                    prepared["reads"][member] = None
                common.update(new_comparisons=paired, added_pages=tokens)
            new_ids = {}
            for spec, token in zip(checkpoint.addition_uses.values(), prepared["created"][:len(checkpoint.addition_uses)], strict=True):
                new_ids[spec["figure_id"]] = token["plot_id"]
                common["uses"].append({**spec, **token})
            for source in common["source_changes"]:
                if "figure_id" in source:
                    source["plot_ids"] = [new_ids[source["figure_id"]]]
        if not session.matches_path(session.path, exact=True):
            raise EngineError("project_file_generation_conflict", "The project changed while preparing its source correction.")
        with runtime_proof_scope():
            if runtime != verified_runtime_identity():
                raise EngineError("project_file_correction_runtime_changed", "The native renderer changed during review.")
        record = {"kind": _APPEND_KIND if append else _KIND, "nonce": uuid4().hex, "generation": session.opened_generation,
                  "base_sha256": session.opened_sha256, "runtime": runtime, "request": request,
                  "common": common, **prepared}
        if not append:
            record["archive_object"] = session.opened_review_object()
        review_id = review_digest(record)
        atomic_write_json(stage / "review.json", record)
        target = cache / review_id
        stage.rename(target)
    return _show(target, record)


def _exact(session: ProjectFileSession, record: dict[str, Any]) -> None:
    if (record["generation"] != session.opened_generation or record["base_sha256"] != session.opened_sha256
            or not session.matches_path(session.path, exact=True)):
        raise EngineError("project_file_generation_conflict", "The project changed after its source change was reviewed.")


def _payload(stage: Path, file: str) -> bytes:
    payload = read_review_file(stage / file, expected=file, contents=True)
    assert payload is not None
    return payload


def _publish(session: ProjectFileSession, stage: Path, record: dict[str, Any], request: dict[str, Any], *,
             append: bool, verify_source: Callable[[ProjectFileSession, dict[str, Any], str], None]) -> dict[str, Any]:
    with runtime_proof_scope():
        if verified_runtime_identity() != record["runtime"]:
            raise EngineError("project_file_correction_runtime_changed", "The native renderer changed since this review.")
    _show(stage, record)  # Confirm the requested images still have their original bytes.
    writes = {name: None if sha is None else _payload(stage, sha) for name, sha in record["writes"].items()}
    sources = [PreparedSource(row["source_id"], row["locator"], row["version"], _payload(stage, row["file"]),
                              tuple(row["aliases"]), row["mode"]) for row in record["sources"]]
    result = {**record["common"], "review_id": stage.name, "modified": record["modified"]}
    if append:
        token, = record["modified"]
        result.update({key: token[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")})
        result.update(revision_token=token, selection=record["selection"], saved=True)
        verify_source(session, record["request"], record["common"]["source_sha256"])
    else:
        result["page_bindings"] = [{**page, "status": "historical" if page["binding"]["plot_id"] in
                                   {token["plot_id"] for token in record["modified"]} else page["status"]}
                                   for page in record["common"]["page_bindings"]]
        if "operations" in record["request"]:
            from .project_file_checkpoint_inputs import verify_checkpoint_sources

            original_request = record["request"]
            verify_checkpoint_sources(session, original_request["operations"],
                                      [row["replacement_sha256"] for row in record["common"]["source_changes"]])
            result["created"] = record["created"]
            key_slot = checkpoint_slot(original_request)
            record["reads"][key_slot] = None
            writes[key_slot] = json.dumps({"review_id": stage.name, "request_sha256": digest(original_request)}).encode()
        else:
            if record["request"].get("review_native"):
                from .project_file_correction_inputs import verify_series_source

                verify_series_source(session, record["request"], record["common"]["replacement_sha256"])
                token, = record["modified"]
                result.update({key: token[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")})
                result["revision_token"] = token
            else:
                verify_source(session, record["request"], record["common"]["replacement_sha256"])
    if result.get("rebound_pages"):
        rebound = {(row["page_id"], row["panel_id"]) for row in result["page_impact"] if row["action"] == "rebind"}
        result["page_bindings"] = [{**page, "status": "current"} if (page["page_id"], page["panel_id"]) in rebound else page
                                   for page in result["page_bindings"]]
    def restore_reviewed() -> None:
        for proof in record.get("scalar_irs", ()):
            owner, _ = saved_project_file_figure(session, proof["plot_id"], exact_plot_id=True)
            # This is the existing disposable cache in the approval's temporary
            # Store. Its reviewed content is packed by the normal archive CAS.
            ir = owner.attachment.cache / "state" / "ir" / (proof["ir_hash"] + ".json")
            ir.parent.mkdir(parents=True, exist_ok=True)
            data = _payload(stage, proof["file"])
            try:
                with ir.open("xb") as file:
                    file.write(data)
            except FileExistsError:
                read_review_file(ir, expected=proof["file"])

    mutation = PreparedMutation.from_values(writes, result, prepared_sources=sources)
    saved = publish_correction(session, (_APPEND_PREFIX if append else _PREFIX) + stage.name, request, mutation,
                               generation=session.opened_generation, reads=record["reads"], append=append,
                               memberships=tuple(MembershipRead(**value) for value in record["memberships"]),
                               restore_reviewed=restore_reviewed)
    shutil.rmtree(stage, ignore_errors=True)
    return {**saved, "saved": True}


def publish_correction(session: ProjectFileSession, key: str, request: dict[str, Any], mutation: PreparedMutation, *,
                       generation: str, reads: dict[str, str | None],
                       memberships: tuple[MembershipRead, ...] = (), append: bool = False,
                       restore_reviewed: Callable[[], None] | None = None) -> dict[str, Any]:
    command = ProjectCommand.create("semantic_record", key, project_id=session.project_id,
        expected_generation=generation, read_set=reads, write_set=sorted(mutation.writes),
        request={"adapter": _APPEND_ADAPTER if append else _ADAPTER, "prepared_digest": mutation.prepared_digest, "request_sha256": digest(request)},
        read_memberships=memberships)
    try:
        receipt = ProjectCommands(session.store).publish_prepared(command, mutation)
        if receipt["phase"] != "complete":
            raise EngineError("project_file_save_unconfirmed", "The private correction did not publish its exact receipt.")
        if restore_reviewed is not None:
            restore_reviewed()
        session.save(expected_generation=receipt["generation"])
    except ProjectFileSaveUnconfirmed as exc:
        repair = {"action": "lookup", "review_id": request["review_id"]} if "review_id" in request else {}
        raise EngineError("project_file_save_unconfirmed", "Use the same correction to read its exact saved receipt.",
                          **repair) from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise EngineError("project_file_save_conflict", "The project changed; none of these candidates replaced it.") from exc
    return {**mutation.result, "status": "saved", "generation": receipt["generation"]}


def use_correction_review(path: Path, request: dict[str, Any], *, append: bool = False,
                          verify_source: Callable[[ProjectFileSession, dict[str, Any], str], None] = verify_replacement_source
                          ) -> dict[str, Any]:
    mode, review_id = request["mode"], request["review_id"]
    with project_file_read_session(path) as session:
        if session.project_id != request["expected_project_id"]:
            raise EngineError("project_file_identity_conflict", "Open the same project chosen for this source review.")
        applied = {**request, "mode": "approve"}
        with session.store._validation_window():
            saved = replay_correction(session, (_APPEND_PREFIX if append else _PREFIX) + review_id, applied, append=append)
        if saved is not None:
            if append:
                saved["next_step"]["arguments"]["target"] = str(session.path)
            return {**saved, "saved": True}
        with _held(review_id, append=append) as item:
            if item is None:
                if mode == "lookup":
                    return {"status": "missing", "review_id": review_id, "saved": False}
                if append:
                    raise EngineError("project_file_series_review_missing",
                                      "Review this exact addition again; its private review expired or was discarded.",
                                      action="review_again")
                raise EngineError("project_file_correction_review_missing", "Prepare the exact correction again; this review expired or was discarded.")
            stage, record = item
            origin = record["common"]["project_file"]
            moved = origin != str(session.path)
            def original_custody() -> bool:
                return session.bind_held_path(path, origin, None if append else record.get("archive_object"),
                                              archive_sha256=record["base_sha256"], generation=record["generation"])

            if record["common"]["project_id"] != session.project_id or not original_custody():
                raise EngineError("project_file_identity_conflict", "Open the exact project selected for this source review.")
            if moved:
                record = {**record, "common": {**record["common"], "project_file": str(session.path)}}
                preview = _show(stage, record) if mode == "review_preview" else None
                _exact(session, record)
                if not original_custody():
                    raise EngineError("project_file_identity_conflict",
                                      "The moved project changed while reading its held correction.")
                if preview is not None:
                    return preview
            if mode == "cancel":
                shutil.rmtree(stage)
                return {"status": "cancelled", "review_id": review_id, "saved": False}
            if mode == "lookup":
                return {"status": "pending", "review_id": review_id, "saved": False,
                        **({"project_file": str(session.path)} if moved else {})}
            if not moved:
                _exact(session, record)
            if mode == "review_preview":
                return _show(stage, record)
            return _publish(session, stage, record, applied, append=append, verify_source=verify_source)
