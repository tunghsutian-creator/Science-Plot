"""Fold verified comparative members into the ordinary reviewed intake save."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from collections.abc import Iterable, Sequence, Mapping
from typing import TYPE_CHECKING, Any, TypedDict

from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.project_store.io import STORE
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_commands import PreparedMutation

from .attached_repository import AttachedProjectRepository
from .attachment_index import INDEX
from .attachment_sources import union_comparison_sources
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_managed_group import prepare_comparison_members
from .project_file_measured_comparison import compare_measured
from .project_file_reference_protocol import group_revision, resolve_reference_protocol
from .project_file_catalog import project_file_read_session


if TYPE_CHECKING:
    from sciplot_core.plot_engine.managed_state import ManagedPreparation


def _copy_ir(origin: FileProjectStore, destination: FileProjectStore, relative: Path) -> tuple[str, int]:
    # These are the prepared figures' derived immutable native IR files,
    # not user originals or guessed caches. The retained reader authenticates
    # each SHA, selected figure revision and declared PlotIR identity after copy.
    data = (origin.root / STORE / relative).read_bytes()
    path = destination.root / STORE / relative
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(data)
    return sha256(data).hexdigest(),len(data)


def _observed_view(session: ProjectFileSession, generation: str, prepared_store: FileProjectStore,
                   selected: Iterable[RevisionToken]) -> tuple[ProjectFileSession, PageFigureReader]:
    # Reuse exact compiled native evidence in the disposable canonical Store.
    # The derived IR members are outside its logical active-file index.
    members = dict(session._manifest.members)
    manifest = replace(session._manifest,generation=generation,members=members)
    observed = ProjectFileSession(session.path,session.store,manifest,session._version)
    reader = PageFigureReader(observed,authenticate_native=False)
    for token in selected:
        head = reader.selected_figure(token,"current").envelope
        if head["document"]["scientific"]["provenance"]["managed"]["rule_id"] == BOUND_HEATMAP_RULE:
            relative = Path(head["binding"]["ir_path"]).relative_to(session.store.root / STORE)
            members["store/"+relative.as_posix()] = _copy_ir(prepared_store,session.store,relative)
    return observed,reader


class _ComparisonPolicy(TypedDict, total=False):
    specimens: Sequence[Mapping[str, str]]
    condition: dict[str, str]
    comparison: str
    acquisition: object


def _outcome(item: str, policy: _ComparisonPolicy, before: PanelWitness, after: PanelWitness,
             session: ProjectFileSession) -> dict[str, Any]:
    evidence = compare_measured(session, before, after, specimens=policy.get("specimens", ()),
                                condition=policy.get("condition"), comparison=policy.get("comparison", "match"),
                                acquisition=policy.get("acquisition"))
    if (evidence["kind"] is None and policy.get("comparison") == "match"
            and ("acquisition" not in policy and evidence["reason"] == "unsupported_or_different_measurement_family")):
        # The other reviewed families independently repeat the same scientific
        # recipe, but this release has no paired numerical operator for them.
        # They remain valid individually, never represented as an aligned delta.
        evidence = {**evidence,"status":"repeated","reason":"individual_replication_only"}
    if evidence["status"] == "incompatible":
        raise EngineError("project_file_protocol_incompatible",
                          f"'{item}' is not an exact measured comparison. Confirm equivalent observations or explicitly keep it separate.",
                          item_id=item, comparison_reason=evidence["reason"], cases=evidence.get("ambiguous_keys",())[:10])
    return evidence


def prepare_protocol_comparison(
    target: Path, prepared_store: FileProjectStore, baseline: dict[str, object], key: str,
    original: PreparedMutation, protocol: dict[str, Any], *, capabilities: dict[str, object] | None,
) -> tuple[PreparedMutation, dict[str, object], dict[str, object] | None]:
    """A single final Store generation contains both intake plots and comparisons."""
    from .project_file_group_admission import admit_reviewed_group
    from .project_file_protocol_comparison_figure import measured_member

    # Both source owners require an exact normal retained evidence reader. This
    # one disposable existing-Store observation contains only the prepared raw
    # branches. The final original Store receives the merged bytes once.
    with project_file_read_session(target) as work:
        initial = work.store.snapshot()
        if initial != baseline:
            raise EngineError("project_file_protocol_stale", "The referenced project changed during comparative preparation.")
        reference = resolve_reference_protocol(work,protocol)
        admit_reviewed_group(work.store,initial,key+":observed-proof",original,candidate_id="prospective")
        future = work.store.snapshot()
        figures = original.result["figures"]
        selected = (RevisionToken.from_payload(group_revision(figure)) for figure in figures
                    if protocol["items"][figure["figure_id"]]["comparison"] == "match")
        observed_session,reader = _observed_view(work,future["generation"],prepared_store,selected)
        formats, summaries, labels = {}, [], {}
        for figure in figures:
            item = figure["figure_id"]
            before = reference.witnesses[item]
            after = reader.selected_figure(RevisionToken.from_payload(group_revision(figure)),"current")
            evidence = _outcome(item,protocol["items"][item],before,after,observed_session)
            summary: dict[str, object] = {"item_id":item,**{name:evidence[name] for name in (
                "kind","status","condition","axes","counts","reference_revision","observed_revision","reason",
                "acquisition_independence")
                if name in evidence}}
            if evidence["status"] == "comparable":
                identifier = "compare-"+item
                summary["figure_id"] = identifier
                formats[identifier] = measured_member(evidence, before, after)
                labels[identifier] = f"Comparison | {item}"
            summaries.append(summary)
        report: dict[str, object] = {"reference_protocol":reference.disclosure,"comparisons":summaries}
        if not formats:
            return original,report,None
        def preserve_native(owner: AttachedProjectRepository, _document: dict[str, object], prepared: "ManagedPreparation") -> None:
            owner_path = Path(prepared.binding["ir_path"])
            source_path = owner.attachment.cache / "state" / owner_path.relative_to(owner.attachment.root)
            relative = source_path.relative_to(work.store.root / STORE)
            _copy_ir(work.store,prepared_store,relative)

        detached = prepare_comparison_members(work.store, future, key, formats, labels,
                                              capabilities=capabilities, review_member=preserve_native)
        if ((set(detached.writes) & set(original.writes)) - {INDEX}):
            raise EngineError("project_file_protocol_comparison_collision", "A comparison cannot overwrite an independently observed plot.")
        combined = PreparedMutation.from_values({**original.writes,**detached.writes},
            {"figures":figures+detached.result["figures"]},
            prepared_sources=union_comparison_sources(original.prepared_sources,detached.prepared_sources))
        page = {**protocol["comparison_page"],"rows":len(formats),"columns":1,
                "panels":[{"item_id":name,"row":i,"column":0} for i,name in enumerate(formats)]}
        return combined,report,page
