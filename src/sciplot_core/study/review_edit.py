"""Revise the reviewed snapshot without publishing it or re-authoring its other panels."""

from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sciplot_core.current import project, publication, scale_groups
from . import adjust, consistency, derivation, history, lineage, previews, proposals, revisions
from .proposal_review import Report
from .state import install, now, read


def stage(study, folder, parent, changed):
    """Keep the original comparison and all unrelated assets, including import evidence."""
    source = proposals.proposal_dir(study, parent["proposal_id"])
    replaced = {"candidate.sciplot", "proposal.json"}
    for name in changed:
        after = parent["panels"][name]["after_png"]
        replaced.add(after)
        replaced.update(f"figures/{Path(after).stem}.{ext}" for ext in ("pdf", "svg", "tiff"))
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        target = folder / relative
        if path.is_symlink():
            raise ValueError("Linked proposal file.")
        if path.is_dir():
            target.mkdir()
        elif str(relative) not in replaced:
            os.link(study.path(path, ".sciplot"), target)


def replace(study, parent, record, folder, frozen, changed):
    """Recheck identity after rendering and move the surviving comments atomically."""
    old = parent["proposal_id"]
    key = record["proposal_id"] = project.digest(record)[:32]
    (folder / "proposal.json").write_bytes(project.encode(record))
    with study.locked():
        if proposals.pending(study, old) != parent:
            raise project.Conflict("Review changed during adjustment.")
        state, ctx = read(study.state), read(study.context)
        proposals.check_base(study, state, record)
        resolved, archived = revisions.revise_candidate(ctx, old, key, frozen, changed)
        if ctx["selected_proposal"] == old:
            ctx["selected_proposal"] = key
        ctx["updated_at"] = now()
        files = {study.proposals / key: folder, study.context: ctx}
        if archived:
            files.update(history.resolved_candidates(study, old, key, archived))
        if state.get("renewals", {}).pop(old, None):
            files[study.state] = state
        with study.publish():
            install(study.meta, files, retire=[study.proposals / old])
    return resolved


def update(study, req, resolution, renderer, review):
    key = req["proposal_id"]
    edits = req.get("request", req)["edits"]
    with study.locked(readonly=True):
        state, ctx = read(study.state), read(study.context)
        parent = proposals.pending(study, key)
        if req.get("base_generation") not in (
            None,
            parent["generation"],
            parent["base_generation"],
        ):
            raise project.Conflict("Reopen the pending proposal.")
        base = proposals.check_base(study, state, parent)
        if any(not parent["panels"].get(name, {}).get("after_size") for name in edits):
            raise ValueError("Select candidate panels from this proposal.")
        original, _ = proposals.candidate_document(study, parent)
        frozen = revisions.freeze(
            ctx.get("proposal_annotations", {}).get(key, {}), edits, resolution
        )
    doc = deepcopy(original)
    grid = state["grid"] if parent["kind"] == "adjust" else parent["grid"]
    paths = {k: v["path"] for k, v in parent["tables"].items()}
    scale_groups.release(doc)
    authorized = proposals.draw(study, doc, parent["generation"], req, grid, paths, state)
    cascade = scale_groups.synchronize(original, doc)
    authorized.update(cascade)
    proposals.check_scale_locks(state, cascade)
    changed = proposals.compare(original, doc)
    if not changed or not changed.keys() <= parent["panels"].keys():
        raise ValueError("This change also requires panels outside the pending proposal.")
    tables = lineage.tables(doc, paths)
    evidence = derivation.freeze(study, state, original, doc, tables, changed, "adjust")
    drawings = previews.panels(doc)
    selected = {n: drawings[n] for n in changed}
    report = review or Report([])
    report.ready.update(selected)
    report.consistency = consistency.by_panel(doc, changed)
    report.check_capacity(doc, base)
    if review:
        return
    if report.issues:
        report.reject()

    # Keep the original proposal kind, input seals, approval requirements and accepted
    # annotation scope. The new edit is relative to the candidate, not the paper.
    record = deepcopy(parent)
    del record["proposal_id"]
    record.update(
        supersedes=key,
        focus_panel=next(iter(edits)),
        nonce=uuid4().hex,
        created_at=now(),
        grid=grid,
        tables=tables,
    )
    for field in ("agent", "title", "note"):
        if field in req:
            record[field] = req[field]
    if "edits" in record:
        for name, patch in edits.items():
            prior = record["edits"].get(name)
            record["edits"][name] = (
                adjust.operations(prior) + adjust.operations(patch) if prior else patch
            )
    record["inputs"].update(evidence)
    record["inputs"].update(
        {v["path"]: v["sha256"] for k, v in tables.items() if v != parent["tables"].get(k)}
    )
    kinds = proposals.compare(base, doc, restoring=parent["kind"] in ("rollback", "batch"))
    if kinds.keys() != parent["panels"].keys():
        raise ValueError("The revision must still change the reviewed panels.")
    linked = {
        n: True
        for n, p in parent["panels"].items()
        if p["change_kinds"] == ["linked_scale_sync"] and n not in edits
    }
    proposals.review_kinds(kinds, linked, parent["kind"])
    before, accepted = previews.panels(original), previews.panels(base)
    with TemporaryDirectory(dir=study.meta) as temp, publication.worker(renderer) as worker:
        folder = Path(temp) / "review"
        folder.mkdir()
        stage(study, folder, parent, changed)

        def render(lane, name):
            info = parent["panels"][name]
            dest = folder / "figures" / Path(info["after_png"]).stem
            formats = ("tiff",) if "tiff_300_sha256" in info["receipt"] else ()
            return proposals.render_candidate(
                study, doc, drawings[name], lane, dest, "adjust", formats
            )

        painted = previews.batch(worker, changed, render)
        for name, output in zip(changed, painted, strict=True):
            info = parent["panels"][name]
            for warning in info["warnings"]:
                if warning in record["warnings"]:
                    record["warnings"].remove(warning)
            record["warnings"] = [
                w
                for w in record["warnings"]
                if not (w.get("panel") == name and w.get("code") == "unexpected_drift")
            ]
            old_image = proposals.artifact(study, parent, name, "after")
            proof = before[name], authorized[name], grid, old_image
            proposals.record_panel(
                record,
                folder,
                drawings[name],
                accepted.get(name),
                kinds[name],
                Path(info["after_png"]).stem,
                info["before_sha256"],
                output,
                report.consistency,
                proof=proof,
            )
        raw, record["generation"] = project.pack(doc)
        project.unpack(raw)
        (folder / "candidate.sciplot").write_bytes(raw)
        resolved = replace(study, parent, record, folder, frozen, selected)
    return dict(proposals.receipt_for(record, selected.values()), resolved_annotations=resolved)
