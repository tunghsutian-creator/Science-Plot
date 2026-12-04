"""Prepare selected measured comparison revisions inside the correction's private Store."""
from dataclasses import replace
from functools import partial
from pathlib import Path
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol
from copy import deepcopy
from tempfile import TemporaryDirectory

from sciplot_core.panel_assembly.archive_selection import PageFigureReader
from sciplot_core.plot_document import seal_document
from sciplot_core.plot_document.measured_comparison import RULE, SIDES
from sciplot_core.plot_document.replicates import RULE as REPLICATES
from sciplot_core.plot_engine.content_store import intern_document
from sciplot_core.plot_engine.managed_state import require_inputs
from sciplot_core.plot_ir.figure_document import figure_spec, store_spec
from sciplot_core.project_commands import PreparedMutation, PreparedSource

from .attachment_sources import prepared_sources, union_comparison_sources
from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .errors import EngineError
from .managed_creation import bind_managed_member
from .project_file import ProjectFileSession
from .project_file_comparison_dependencies import (
    affected_operand, comparison_dependency_impact, comparison_descriptor, comparison_evidence,
)
from .project_file_comparison_refresh import prepare_comparison_refresh
from .project_file_group_admission import admit_reviewed_group
from .project_file_measured_comparison import MEASURED_KEYS, MEASURED_VALUES, Measurements, compare_measured, read_group_measurements
from .project_file_protocol_comparison_figure import comparison_document, measured_member
from .project_file_managed_group import prepare_comparison_members
from .project_file_existing_revision import continued_presentation, prepare_existing_revision
from .project_file_catalog import saved_project_file_entries


if TYPE_CHECKING:
    from sciplot_core.plot_engine.backend_router import BackendRouter
    from sciplot_core.plot_engine.managed_state import ManagedPreparation
    from .attached_repository import _Batch


class _NewMemberPreview(Protocol):
    def __call__(self, owner: AttachedProjectRepository, document: dict[str, Any], prepared: "ManagedPreparation",
                 /, *, offset: int = 0) -> None: ...


def _blocked(code: str, message: str, *, action: str = "inspect_document", **details: object) -> EngineError:
    return EngineError("checkpoint_comparison_" + code, message, action=action, **details)


class _SelectedComparison(NamedTuple):
    update: dict[str, Any]
    before: dict[str, Any]
    evidence: dict[str, Any]
    impact: list[dict[str, Any]]


def _selected_comparisons(reader: PageFigureReader, raw: Mapping[str, dict[str, Any]],
                          updates: Sequence[dict[str, Any]]) -> list[_SelectedComparison]:
    requested = {item["expected_revision"]["plot_id"]: item for item in updates}
    ready = []
    if reader.entries is None:
        reader.entries = saved_project_file_entries(reader.session, logical=True)
    for entry in reader.entries:
        identity = entry["plot_id"]
        current = reader._head(identity)
        if current is None:
            raise _blocked("stale", "Select the current comparison revision again.", plot_id=identity)
        before = current.envelope["document"]
        if before["scientific"]["provenance"]["managed"]["rule_id"] != RULE:
            continue
        binding = comparison_descriptor(current)
        touches = affected_operand(binding, raw)
        choice = requested.pop(identity, None)
        if choice is None and not touches:
            continue
        if choice is None:
            raise _blocked("disposition_required", "Choose refresh or keep exact historical for each affected comparison.",
                           plot_id=identity, expected_revision=RevisionToken.of(before).to_payload())
        if RevisionToken.of(before).to_payload() != choice["expected_revision"]:
            raise _blocked("stale", "Select the current comparison revision again.", plot_id=identity)
        exact = comparison_evidence(reader, current, binding)
        evidence, _ = exact
        for side in SIDES:
            operand = reader._head(evidence[side + "_revision"]["plot_id"])
            if operand is None or RevisionToken.of(operand.envelope["document"]).to_payload() != choice["operands"][side]:
                raise _blocked("stale", "Select the exact current measured operands again.", plot_id=identity, role=side)
        impact = comparison_dependency_impact(reader,current,replacements=raw,witnessed=exact)
        if not impact:
            raise _blocked("unchanged", "No selected measured operand requires a refreshed comparison.", plot_id=identity)
        ready.append(_SelectedComparison(choice, before, evidence, impact))
    if requested:
        raise _blocked("selection_invalid", "Choose an existing exact measured comparison.", plot_ids=sorted(requested))
    return ready


def _current_observation(session: ProjectFileSession, initial: dict[str, Any], raw: Mapping[str, object],
                         created: Sequence[dict[str, Any]], writes: Mapping[str, bytes | None],
                         sources: tuple[PreparedSource, ...], key: str) -> tuple[ProjectFileSession, dict[str, Any]]:
    """Admit the prospective raw overlay once into the already disposable Store."""
    if not writes:
        return session,initial
    ids = {token["plot_id"] for token in created} | set(raw)
    names = {row["plot_id"]:row["figure_id"] for row in saved_project_file_entries(session,logical=True)}
    figures = [{"figure_id": names.get(plot_id,plot_id)} for plot_id in sorted(ids)]
    mutation = PreparedMutation.from_values(writes, {"figures": figures}, prepared_sources=sources)
    admit_reviewed_group(session.store,initial,key+":measured-inputs",mutation,candidate_id="prospective")
    observed = session.store.snapshot()
    manifest = replace(session._manifest,generation=observed["generation"])
    return ProjectFileSession(session.path,session.store,manifest,session._version),observed


def _same_unrecorded_scalar(evidence: Mapping[str, Any]) -> bool:
    if evidence["kind"] != "scalar" or "acquisition_independence" in evidence:
        return False
    # A changed footprint, missing rows or extra blanks alone does not add
    # measured evidence of a new run. True recorded acquisition supersedes it.
    return (all(pair["delta"] == 0 for pair in evidence["pairs"])
            and all(row["reason"] == "blank_z" for row in evidence["unmatched"]["observed"]))


def _new_checkpoint_pairs(reader: PageFigureReader, state: dict[str, Any], pairs: Sequence[dict[str, Any]],
                          ids: Mapping[str, dict[str, Any]], key: str, *, hashes: Mapping[str, str],
                          capabilities: dict[str, object] | None,
                          native_new: Callable[[AttachedProjectRepository, dict[str, object], "ManagedPreparation"], None],
                          ) -> tuple[PreparedMutation, list[dict[str, object]]]:
    reports: list[dict[str, object]] = []
    factories, names = {}, {}
    for pair in pairs:
        figure_id = pair["figure_id"]
        reference = reader._head(pair["reference_revision"]["plot_id"])
        if reference is None:
            raise _blocked("stale", "Select the exact current comparison reference again.", figure_id=figure_id)
        token = RevisionToken.from_payload(ids[pair["observed_figure_id"]])
        observed = reader.selected_figure(token, "current")
        options = {name: pair[name] for name in ("condition", "specimens", "acquisition") if name in pair}
        evidence = compare_measured(reader.session, reference, observed, prepared_scalar_irs=hashes, **options)
        if evidence["status"] == "incompatible":
            raise _blocked("new_acquisition_incompatible", "Choose exact independently acquired compatible measurements.",
                           figure_id=figure_id, comparison_reason=evidence["reason"])
        if evidence["status"] != "comparable" or (evidence["kind"] == "dma" and "acquisition_independence" not in evidence):
            raise _blocked("new_acquisition_unconfirmed", "Supply the exact compatible, independently recorded new measurement.",
                           figure_id=figure_id)
        if _same_unrecorded_scalar(evidence):
            raise _blocked("same_scalar_acquisition", "The selected scalar observations are indistinguishable from the retained reference. Use a genuinely new acquisition or verify its distinct recorded run.",
                           figure_id=figure_id)
        report: dict[str, object] = {name: evidence[name] for name in (
            "kind", "status", "axes", "condition", "counts", "reference_revision", "observed_revision",
            "acquisition_independence", "measurement_scope") if name in evidence}
        kind = evidence["kind"]
        ordinate = MEASURED_VALUES[kind][0]
        examples = []
        for row in evidence["pairs"][:3]:
            example: dict[str, object] = {name: row[name] for name in MEASURED_KEYS[kind]}
            example.update(reference=row["reference"][ordinate], observed=row["observed"][ordinate], delta=row["delta"])
            examples.append(example)
        reports.append({**report, "figure_id": figure_id, "reference_before": pair["reference_revision"], "examples": examples})
        factories[figure_id] = measured_member(evidence, reference, observed)
        names[figure_id] = f"Comparison | {figure_id}"
    mutation = prepare_comparison_members(reader.session.store, state, key, factories, names,
                                          capabilities=capabilities, review_member=native_new)
    return mutation, reports


def _grouped_measurements(reader: PageFigureReader, raw: Mapping[str, dict[str, Any]]) -> dict[str, Measurements]:
    groups = {}
    for plot_id, document in raw.items():
        if document["scientific"]["provenance"]["managed"]["rule_id"] == REPLICATES:
            witness = reader._head(plot_id)
            if witness is None:
                raise _blocked("stale", "Select the exact current grouped measurements again.", plot_id=plot_id)
            groups[plot_id] = read_group_measurements(reader.session, witness)
    return groups


def _grouped_changes(originals: Mapping[str, Measurements], revised: Mapping[str, Measurements]) -> list[dict[str, object]]:
    result = []
    for plot_id, original in originals.items():
        current = revised[plot_id]
        by_group = {(row["sample"], row["condition"]): row for row in current.rows}
        changed = []
        for old in original.rows:
            key = old["sample"], old["condition"]
            new = by_group[key]
            before, after = ({name: row[name] for name in MEASURED_VALUES["grouped"]} for row in (old, new))
            if before != after:
                changed.append({"sample": key[0], "condition": key[1], "before": before, "after": after,
                                "mean_change": after["mean"] - before["mean"]})
        result.append({"plot_id": plot_id, "axes": original.axes, "changed_groups": len(changed), "examples": changed[:4]})
    return result


def _generated_scalar_range(revision: dict[str, object], calculated: dict[str, object]) -> dict[str, object]:
    """Carry visual choices but never render a new measured difference on the prior generated range."""
    continued = deepcopy(figure_spec(revision))
    expected = figure_spec(calculated)
    def scalar_marks(spec: dict[str, Any]) -> dict[str, dict[str, object]]:
        return {mark["id"]: mark for view in spec["views"] for layer in view["layers"]
                for mark in layer["marks"] if mark["type"] == "scalar_grid"}

    old, new = scalar_marks(continued), scalar_marks(expected)
    if not old or old.keys() != new.keys() or any(old[key]["grid"] != new[key]["grid"] for key in new):
        raise ValueError("The exact scalar comparison grid is not preserved.")
    for key, mark in old.items():
        # Unlike raw heatmaps, measured comparison colors are generated from
        # the signed difference. The editor exposes no manual Z range for them.
        mark["color_range"] = new[key]["color_range"]
    return store_spec(revision, continued)



def prepare_checkpoint_comparisons(
    session: ProjectFileSession, initial: dict[str, Any], *, raw: Mapping[str, dict[str, Any]],
    created: Sequence[dict[str, Any]], writes: Mapping[str, bytes | None], sources: tuple[PreparedSource, ...],
    updates: Sequence[dict[str, Any]], key: str, stage: Path, backend: "BackendRouter", capabilities: dict[str, object] | None,
    native_image: Callable[[int, dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]], dict[str, object]],
    prepared_scalar_irs: Mapping[str, str], new_pairs: Sequence[dict[str, Any]] = (),
    addition_ids: Mapping[str, dict[str, Any]] | None = None, native_new: _NewMemberPreview | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]], list["_Batch"], tuple[PreparedSource, ...],
           PreparedMutation | None, list[dict[str, object]], list[dict[str, object]]]:
    with session.store._validation_window():
        prior = PageFigureReader(session, authenticate_native=False)
        selected = _selected_comparisons(prior, raw, updates)
        before_groups = {}
        if new_pairs:
            for pair in new_pairs:
                prior.selected_figure(RevisionToken.from_payload(pair["reference_revision"]), "current")
            before_groups = _grouped_measurements(prior, raw)
    if not new_pairs and not any(item.update["action"] == "refresh" for item in selected):
        prospective, state = session,initial
    else:
        prospective,state = _current_observation(session,initial,raw,created,writes,sources,key)
    reader = PageFigureReader(prospective,authenticate_native=False)
    images: list[dict[str, object]] = []
    reports, deltas, comparison_sources = [], [], []
    for update,before,evidence,impact in selected:
        identity = before["plot_id"]
        report: dict[str, object] = {"plot_id":identity,"expected_revision":update["expected_revision"],
                  "roles":impact,"action":update["action"],"status":"historical_only",
                  "before": {side + "_revision": evidence[side + "_revision"] for side in SIDES}}
        reports.append(report)
        if update["action"] == "keep_historical":
            continue
        required = {side: evidence[side + "_revision"]["plot_id"] for side in SIDES}
        required["comparison"] = identity
        heads = {}
        for role, plot_id in required.items():
            head = reader._head(plot_id)
            if head is None:
                raise _blocked("stale", "Reopen the project and review the comparison with both measured operands.",
                               action="project.open", plot_id=identity, role=role, missing_plot_id=plot_id)
            heads[role] = head
        reference, observed = heads["reference"], heads["observed"]
        witness = heads["comparison"]
        result = prepare_comparison_refresh(prospective, evidence, reference, observed, update,
                                            prepared_scalar_irs=prepared_scalar_irs)
        candidate = comparison_document(identity, result["evidence"], reference.envelope["document"],
                                        observed.envelope["document"])
        # Keep the user's supported viewport/appearance; if the reviewed scientific
        # shape cannot carry it, explicitly keep the old comparison instead.
        science = candidate["scientific"]
        revision = seal_document({**before,"scientific":science,"revision":before["revision"]+1})
        try:
            if result["evidence"]["kind"] == "scalar":
                revision = _generated_scalar_range(revision, candidate)
            revision = continued_presentation(revision,science["provenance"]["datasets"])
        except ValueError as exc:
            raise _blocked("appearance_incompatible", "The exact local appearance does not fit the new comparisons.",
                           plot_id=identity) from exc
        # A retained paired document gives its operands stable local aliases.
        # Register only missing aliases for the already verified original, not
        # copies or inferred locators. Bind against those bytes during preview.
        aliases = prepared_sources(session.store,science["data_sources"],snapshot=state)
        comparison_sources.append(aliases)
        pending = tuple({"path": source.locator,"sha256":source.version,"source_id":alias,
                         "actual":str(session.store.resolve_source(source.source_id,source.version,
                                                                   generation=state["generation"]))}
                        for source in aliases for alias in source.aliases)
        owner = AttachedProjectRepository(witness.owner.attachment,new_sources=pending)
        root, output = owner.attachment.root, owner.attachment.output
        assert output is not None
        with prepare_existing_revision(owner,state,before,capabilities=capabilities) as batch:
            # The native measured comparator supplies resolved scientific
            # datasets, as in reviewed initial comparative intake.
            require_inputs(revision)
            revision = intern_document(root,revision)
            after, prepared = bind_managed_member(root,revision,output,already_resolved=True)
            with TemporaryDirectory(dir=stage,prefix=".render-comparison-") as folder:
                review = backend.preview_prepared(before,witness.envelope["binding"],prepared,Path(folder),compare=True)
                images.append(native_image(len(images),after,prepared.binding,review,before))
            owner.commit(root,after,prepared.binding,"archive-checkpoint-measured-comparison")
        deltas.append(batch)
        report.update(status="refreshed",before=result["before"],after=result["after"],revision_token=RevisionToken.of(after).to_payload())
    new_group = None
    new_reports: list[dict[str, object]] = []
    if new_pairs:
        assert addition_ids is not None and native_new is not None
        new_group, new_reports = _new_checkpoint_pairs(reader, state, new_pairs, addition_ids, key,
            hashes=prepared_scalar_irs, capabilities=capabilities, native_new=partial(native_new, offset=len(images)))
        comparison_sources.append(new_group.prepared_sources)
    corrected_groups = _grouped_changes(before_groups, _grouped_measurements(reader, raw)) if before_groups else []
    return reports,images,deltas,union_comparison_sources(sources,*comparison_sources),new_group,new_reports,corrected_groups
