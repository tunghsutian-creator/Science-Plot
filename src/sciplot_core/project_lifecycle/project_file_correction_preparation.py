"""Prepare scientific corrections inside a disposable archive and seal their native evidence."""
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.source_locations import source_location_scope
from sciplot_core.panel_assembly.archive_review_storage import read_review_file, stage_review_bytes, stage_review_writes
from sciplot_core.plot_backends.managed import compiler_identity
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.plot_document.model import seal_document
from sciplot_core.project_commands import MembershipRead, PreparedMutation
from sciplot_core.project_store.runtime import project_runtime

from .attached_repository import AttachedProjectRepository
from .attachment_index import INDEX
from .attachment_sources import AttachmentSourceResolver, member_sources, prepared_sources
from .context import repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .managed_creation import bind_managed_member, new_managed_member
from .project_file import ProjectFileSession
from .project_file_correction_inputs import ReplacementSource


if TYPE_CHECKING:
    from sciplot_core.plot_engine.managed_state import ManagedPreparation
    from .repository_router import ComposedProjectRepository


@dataclass
class CheckpointMembers:
    retests: list[tuple[AttachedProjectRepository, dict[str, Any], dict[str, Any]]] = field(default_factory=list)
    additions: dict[str, dict[str, Any]] = field(default_factory=dict)
    addition_uses: dict[str, dict[str, Any]] = field(default_factory=dict)
    comparison_updates: list[dict[str, Any]] = field(default_factory=list)
    new_comparisons: list[dict[str, Any]] = field(default_factory=list)


def _image(stage: Path, name: str, preview: dict[str, Any]) -> dict[str, str]:
    data = read_review_file(Path(preview["path"]), expected=preview["sha256"], contents=True)
    assert data is not None
    (stage / name).write_bytes(data)
    return {"file": name, "sha256": preview["sha256"], "mime_type": "image/png"}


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


def _stage_scalar_ir(stage: Path, owner: AttachedProjectRepository, document: dict[str, Any],
                     binding: dict[str, Any]) -> dict[str, str]:
    """Keep the raw scalar's reviewed derivative for the offline archive reader."""
    from sciplot_core.plot_engine.managed_delivery_data import capture_plot_data

    ir_hash = binding["ir_hash"]
    ir = owner.runtime_path(Path(binding["ir_path"]))
    if ir != owner.attachment.cache / "state" / "ir" / (ir_hash + ".json"):
        raise EngineError("project_file_correction_review_changed", "The reviewed scalar IR has the wrong owner.")
    data = capture_plot_data(ir, expected={"ir_hash": ir_hash, **{
        key: document[key] for key in ("scientific_hash", "presentation_hash")}})
    return {"plot_id": document["plot_id"], "ir_hash": ir_hash, "file": stage_review_bytes(stage, data.snapshot["bytes"])}


def _source_declarations(sources: Iterable[dict[str, Any]], sealed: dict[tuple[str, str], Path]) -> tuple[dict[str, Any], ...]:
    return tuple({**item, "actual": str(sealed[(item["path"], item["sha256"])]), "captured": None}
            for item in sources if (item["path"], item["sha256"]) in sealed)


def prepare_correction_members(
    session: ProjectFileSession, stage: Path,
    patches: Sequence[tuple[AttachedProjectRepository, dict[str, Any], dict[str, Any], dict[str, Any] | None]],
    replacement: ReplacementSource | tuple[ReplacementSource, ...], repository: "ComposedProjectRepository",
    capabilities: dict[str, Any] | None, *, append: bool, backend: Any,
    decide: Callable[[Path, dict[str, Any]], dict[str, Any]], apply_private: Any,
    checkpoint: CheckpointMembers | None = None, group_key: str | None = None,
) -> dict[str, Any]:
    from .project_file_managed_group import _prepare_group

    writes: dict[str, bytes | None] = {}
    reads: dict[str, str | None] = {}
    prefixes: set[str] = set()
    images: list[dict[str, Any]] = []
    comparison_report: list[dict[str, object]] = []
    new_comparisons: list[dict[str, object]] = []
    new_figures = []
    corrected_groups: list[dict[str, object]] = []
    raw_heads: dict[str, dict[str, Any]] = {}
    scalar_irs = []
    selection = {}
    inputs = replacement if isinstance(replacement, tuple) else (replacement,)
    sealed = {(str(item.literal), item.sha256): item.read_path for item in inputs}
    private_original = sealed if not append or inputs[0].archived else None
    store = session.store
    owner = None

    def changed(document: dict[str, Any], image: dict[str, Any]) -> None:
        images.append(image)
        raw_heads[document["plot_id"]] = document

    def revisions(*, existing: bool) -> list[dict[str, Any]]:
        return [image["after_revision"] for image in images if ("before_revision" in image) == existing]

    def merge(new_writes: Mapping[str, bytes | None], new_reads: Mapping[str, str | None],
              directories: Iterable[str] = ()) -> None:
        if writes.keys() & new_writes.keys() or any(name in reads and reads[name] != sha for name, sha in new_reads.items()):
            raise EngineError("project_file_correction_conflict", "The reviewed figures do not occupy one exact archive generation.")
        writes.update(new_writes)
        reads.update(new_reads)
        prefixes.update(directories)

    def merge_group(group: PreparedMutation, *, extends_index: bool = False) -> None:
        members: dict[str, bytes | None] = {}
        for name, data in group.writes.items():
            if data is not None and not isinstance(data, bytes):
                raise EngineError("project_file_correction_conflict", "A reviewed figure group requires captured member bytes.")
            members[name] = data
        if extends_index:
            # The comparison group extends the already prepared acquisition index.
            writes[INDEX] = members.pop(INDEX)
        merge(members, {name: snapshot["files"].get(name, {}).get("sha256") for name in members})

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
                changed(after, image)
                if after["scientific"]["provenance"]["managed"]["rule_id"] == BOUND_HEATMAP_RULE:
                    scalar_irs.append(_stage_scalar_ir(stage, owner, after, tx["binding"]))
                merge(batch.writes, batch.reads, batch.directories)

        if checkpoint is not None:
            for discovered, before, request in checkpoint.retests:
                owner = AttachedProjectRepository(discovered.attachment, new_sources=_source_declarations(request["data_binding"]["data_sources"], sealed))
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
                    changed(after, image)
                    merge(batch.writes, batch.reads, batch.directories)

        declarations = member_sources(writes.items())
        if checkpoint is not None:
            declarations.extend(source for request in checkpoint.additions.values()
                                for source in request["data_binding"]["data_sources"])
        incoming = _source_declarations(declarations, sealed)
        if owner is None:
            # New-only checkpoint has no existing writable member. The same
            # captured inputs are admitted at the project, not a donor curve.
            with source_location_scope(AttachmentSourceResolver(store, incoming)):
                sources = prepared_sources(store, declarations, snapshot=snapshot)
        else:
            with owner.backend_scope():
                resolver = owner._source.get()
                assert resolver is not None
                with resolver.declaration_scope(incoming):
                    sources = prepared_sources(store, declarations, snapshot=snapshot)
        if checkpoint is not None and checkpoint.additions:
            assert group_key is not None

            def native_new(new_owner: AttachedProjectRepository, document: dict[str, Any],
                           prepared: "ManagedPreparation", *, offset: int = 0) -> None:
                with TemporaryDirectory(dir=stage, prefix=".render-") as folder:
                    review = backend.preview_prepared(document, prepared.binding, prepared, Path(folder), compare=False)
                    image = _native_image(stage, len(images) + offset + 1, document, prepared.binding, review)
                images.append(image)
                if document["scientific"]["provenance"]["managed"]["rule_id"] == BOUND_HEATMAP_RULE:
                    scalar_irs.append(_stage_scalar_ir(stage, new_owner, document, prepared.binding))

            prepared_group = _prepare_group(store, snapshot, group_key, tuple(checkpoint.additions),
                                           checkpoint.additions, sources, capabilities=capabilities,
                                           review_member=native_new)
            merge_group(prepared_group)
        if checkpoint is not None and (checkpoint.comparison_updates or checkpoint.new_comparisons):
            from .project_file_comparison_checkpoint import prepare_checkpoint_comparisons

            def comparison_image(index: int, after: dict[str, Any], binding: dict[str, Any],
                                 review: dict[str, Any], before: dict[str, Any]) -> dict[str, Any]:
                return _native_image(stage, len(images) + index + 1, after, binding, review, before)

            assert group_key is not None  # Every checkpoint is bound to its request digest.
            created = revisions(existing=False)
            initial_count = len(created)
            ids = dict(zip(checkpoint.additions, created, strict=True))
            comparison_report, reviewed, batches, sources, new_group, new_comparisons, corrected_groups = prepare_checkpoint_comparisons(session, snapshot, raw=raw_heads,
                created=created,writes=writes,sources=sources,updates=checkpoint.comparison_updates,key=group_key,
                stage=stage,backend=backend,capabilities=capabilities,native_image=comparison_image,
                prepared_scalar_irs={row["plot_id"]: row["ir_hash"] for row in scalar_irs},
                new_pairs=checkpoint.new_comparisons, addition_ids=ids,
                native_new=native_new if checkpoint.new_comparisons else None)
            images.extend(reviewed)
            for batch in batches:
                merge(batch.writes,batch.reads,batch.directories)
            if new_group is not None:
                merge_group(new_group, extends_index=True)
                new_figures = new_group.result["figures"]
                assert len(revisions(existing=False)) == initial_count + len(new_figures)
        memberships = [MembershipRead.capture(snapshot["files"], prefix).to_payload() for prefix in sorted(prefixes)]
    return {"writes": stage_review_writes(stage, writes),
            "reads": reads, "memberships": memberships, "images": images, "modified": revisions(existing=True),
            **({"created": revisions(existing=False)} if checkpoint is not None else {}),
            **({"new_comparisons": new_comparisons, "new_comparison_figures": new_figures} if new_comparisons else {}),
            **({"grouped_corrections": corrected_groups} if corrected_groups else {}),
            **({"scalar_irs": scalar_irs} if scalar_irs else {}),
            **({"comparison_impact": comparison_report} if comparison_report else {}),
            **({"selection": selection} if append else {}),
            "sources": [{**source.descriptor(), "file": stage_review_bytes(stage, source.data)} for source in sources]}
