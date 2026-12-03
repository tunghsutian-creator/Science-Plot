"""Fold verified comparative members into the ordinary reviewed intake save."""

from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path

from sciplot_core.panel_assembly.archive_selection import PageFigureReader
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.project_store.io import STORE
from sciplot_core.project_commands import PreparedMutation

from .attachment_index import INDEX, read_index
from .attachment_sources import prepared_sources, union_comparison_sources
from .contracts import RevisionToken
from .context import digest
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_managed_group import _member_key, _prepare_group
from .project_file_measured_comparison import compare_measured
from .project_file_reference_protocol import resolve_reference_protocol
from .project_file_summary import project_file_read_session


def _comparison_sources(store, factories, snapshot):
    # Inspect only the declaration of the exact verified detached figures. The
    # native compiler later uses the same immutable paired model, no pairing rerun.
    declarations = [source for document in factories.values()
                    for source in document["scientific"]["data_sources"]]
    pins = frozenset((source["path"], source["sha256"]) for source in declarations)
    return prepared_sources(store, declarations, force=pins, snapshot=snapshot)


def _copy_ir(origin, destination, relative):
    # These are the prepared figures' derived immutable native IR files,
    # not user originals or guessed caches. The retained reader authenticates
    # each SHA, selected figure revision and declared PlotIR identity after copy.
    data = (origin.root / STORE / relative).read_bytes()
    path = destination.root / STORE / relative
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(data)
    return sha256(data).hexdigest(),len(data)


def _observed_view(session, there, prepared_store, figures, policy):
    # Reuse exact compiled native evidence in the disposable canonical Store.
    # The derived IR members are outside its logical active-file index.
    members = dict(session._manifest.members)
    manifest = replace(session._manifest,generation=there["generation"],members=members)
    observed = ProjectFileSession(session.path,session.store,manifest,session._version)
    reader = PageFigureReader(observed,authenticate_native=False)
    for figure in figures:
        if policy[figure["figure_id"]]["comparison"] != "match":
            continue
        head = reader.selected_figure(_token(figure),"current").envelope
        if head["document"]["scientific"]["provenance"]["managed"]["rule_id"] == BOUND_HEATMAP_RULE:
            relative = Path(head["binding"]["ir_path"]).relative_to(session.store.root / STORE)
            members["store/"+relative.as_posix()] = _copy_ir(prepared_store,session.store,relative)
    return observed,reader


def _token(figure):
    return RevisionToken.from_payload({"authority":"managed",**{k:v for k,v in figure.items() if k!="figure_id"}})


def comparison_outcome(item, policy, before, after, session, *, prepared_scalar_irs=None):
    options = {key: policy[key] for key in ("specimens","condition","comparison","acquisition") if key in policy}
    evidence = compare_measured(session,before,after,prepared_scalar_irs=prepared_scalar_irs,**options)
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


def prepare_comparison_members(store, snapshot, key, factories, labels, *, capabilities, review_member):
    """Use one paired native producer for established protocol and checkpoint comparisons."""
    existing = {entry["figure_id"] for entry in read_index(store, snapshot)["attachments"].values()}
    if existing & factories.keys():
        raise EngineError("project_file_protocol_comparison_exists", "Choose unused measured comparison figure IDs.")
    exact = {identifier: factory("plot:" + digest([snapshot["project_id"], _member_key(key, identifier)])[:24])
             for identifier, factory in factories.items()}
    attached = _comparison_sources(store, exact, snapshot)
    return _prepare_group(store, snapshot, key, tuple(factories), {}, attached,
                          capabilities=capabilities, catalog_names=labels, review_member=review_member,
                          measured_members={name: (lambda _identity, doc=doc: doc) for name, doc in exact.items()})


def prepare_protocol_comparison(target: Path, prepared_store, baseline, key, original, protocol, *, capabilities):
    """A single final Store generation contains both intake plots and comparisons."""
    from .project_file_group_admission import admit_reviewed_group
    from .project_file_protocol_comparison_figure import comparison_document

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
        observed_session,reader = _observed_view(work,future,prepared_store,original.result["figures"],protocol["items"])
        formats, summaries, labels = {}, [], {}
        for figure in original.result["figures"]:
            item = figure["figure_id"]
            before = reference.witnesses[item]
            after = reader.selected_figure(_token(figure),"current")
            evidence = comparison_outcome(item,protocol["items"][item],before,after,observed_session)
            summary = {"item_id":item,**{name:evidence[name] for name in (
                "kind","status","condition","axes","counts","reference_revision","observed_revision","reason",
                "acquisition_independence")
                if name in evidence}}
            if evidence["status"] == "comparable":
                identifier = "compare-"+item
                summary["figure_id"] = identifier
                factory = partial(comparison_document,evidence=evidence,reference_document=before.envelope["document"],
                                  observed_document=after.envelope["document"])
                formats[identifier] = factory
                labels[identifier] = f"Comparison | {item}"
            summaries.append(summary)
        report = {"reference_protocol":reference.disclosure,"comparisons":summaries}
        if not formats:
            return original,report,None
        def preserve_native(owner,_document,prepared):
            owner_path = Path(prepared.binding["ir_path"])
            source_path = owner.attachment.cache / "state" / owner_path.relative_to(owner.attachment.root)
            relative = source_path.relative_to(work.store.root / STORE)
            _copy_ir(work.store,prepared_store,relative)

        detached = prepare_comparison_members(work.store, future, key, formats, labels,
                                              capabilities=capabilities, review_member=preserve_native)
        if ((set(detached.writes) & set(original.writes)) - {INDEX}):
            raise EngineError("project_file_protocol_comparison_collision", "A comparison cannot overwrite an independently observed plot.")
        combined = PreparedMutation.from_values({**original.writes,**detached.writes},
            {"figures":original.result["figures"]+detached.result["figures"]},
            prepared_sources=union_comparison_sources(original.prepared_sources,detached.prepared_sources))
        page = {**protocol["comparison_page"],"rows":len(formats),"columns":1,
                "panels":[{"item_id":name,"row":i,"column":0} for i,name in enumerate(formats)]}
        return combined,report,page
