"""Revise the reviewed snapshot without publishing it or re-authoring its other panels."""

from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sciplot_core.current import external_stats, figure, project, publication, scale_groups
from . import (
    adjust,
    composer,
    consistency,
    derivation,
    history,
    lifecycle,
    lineage,
    previews,
    proposals,
    revisions,
    selection,
)
from .proposal_review import Report
from .state import install, now, read


def resolve(study, state, gen, names):
    """Under the study lease, match every target to the same editable snapshot."""
    if not names:
        return None
    accepted = names.intersection(n for group in state["grid"] for n in group["panels"])
    choices, current, scanned = [], [], {}
    for record in proposals.listing(study, pending=True):
        matched = sorted(n for n in names if record["panels"].get(n, {}).get("after_size"))
        if not matched:
            continue
        key = record["proposal_id"]
        option = dict(proposal_id=key, generation=record["generation"], panels=matched)
        status = selection.status(study, state, gen, record, scanned)
        if status["stale"] or status["blocked_panels"]:
            option.update(stale=status["stale"], blocked_panels=status["blocked_panels"])
        else:
            current.append(option)
            if names == set(matched):
                option["repair"] = dict(proposal_id=key)
        choices.append(option)
    if not choices:
        return None
    if not accepted and len(current) == 1 and "repair" in current[0]:
        return current[0]["proposal_id"]
    if accepted:
        paper = dict(generation=gen, panels=sorted(accepted), accepted=True)
        if names == accepted:
            paper["repair"] = dict(base_generation=gen)
        choices.append(paper)
    from .diagnostics import rejected
    from .proposal_review import problem

    message = "Choose one version for all named panels. Do not assume the latest."
    repair = "Use one repair at the top level. Split targets belonging to different versions."
    if not current and not accepted:
        message = "No editable pending review for these panels."
        repair = "Check study_brief for locks, source drift or a changed paper."
    issue = problem(
        None,
        "ambiguous_review" if current or accepted else "stale_review",
        message,
        field="proposal_id",
        panels=sorted(names),
        choices=choices,
        repair=repair,
    )
    raise rejected(message, [issue], code=issue["code"])


def _note_basis(panel):
    # Automatic padding can vary with the panel size. Fixed endpoints live in domain_rule.
    return figure.token(panel)["scientific_hash"], [
        (scale["domain_rule"], scale["transform"], scale["direction"])
        for scale in panel["spec"]["scales"]
    ]


def stage(study, folder, parent, changed, kinds):
    """Link survivors, never write through an old link when names move or swap."""
    source = proposals.proposal_dir(study, parent["proposal_id"])
    replaced = {"candidate.sciplot", "proposal.json"}
    for name, info in parent["panels"].items():
        if name not in kinds and info.get("before_png"):
            replaced.add(info["before_png"])
        if name in changed and (after := info.get("after_png")):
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


def replace(study, parent, record, folder, frozen, changed, doc, targets):
    """Recheck identity after rendering and move the surviving comments atomically."""
    old = parent["proposal_id"]
    key = record["proposal_id"] = project.digest(record)[:32]
    (folder / "proposal.json").write_bytes(project.encode(record))
    with study.locked():
        if proposals.pending(study, old) != parent:
            raise project.Conflict("Review changed during revision.")
        state, ctx = read(study.state), read(study.context)
        proposals.check_base(study, state, record)
        if targets and resolve(study, state, record["base_generation"], targets) != old:
            raise project.Conflict("Review selection changed during revision.")
        notices = proposals.profile_advice(study, state, record, doc, replacing=old)
        resolved, archived = revisions.revise_candidate(ctx, old, key, frozen, changed)
        if ctx["selected_proposal"] == old:
            ctx["selected_proposal"] = key
            name = ctx["selected_panel"]
            if name:
                name = record.get("renames", {}).get(name, name)
                ctx["selected_panel"] = (
                    name if record["panels"].get(name, {}).get("after_size") else None
                )
        ctx["updated_at"] = now()
        files = {study.proposals / key: folder, study.context: ctx}
        if archived:
            files.update(history.resolved_candidates(study, old, key, archived))
        if state.get("renewals", {}).pop(old, None):
            files[study.state] = state
        with study.publish():
            install(study.meta, files, retire=[study.proposals / old])
    return resolved, notices


def dependencies(study, state, doc, record, names, evidence):
    """Rebuild the seals of the final review, including unchanged panels' sidecars."""
    tables = record["tables"]
    if "import_files" in record or "rebuild" in record or record["kind"] == "rollback":
        # Retain the additional source and publication guards of special reviews.
        inputs = record["inputs"]
    else:
        _, inputs = proposals.evidence_inputs(
            dict(state, tables=tables), doc, names, record["inputs"]
        )
    inputs.update(evidence)
    record["inputs"] = inputs
    record.pop("equivalent_inputs", None)
    if state.get("equivalent_inputs"):
        if alternatives := lineage.alternatives(state, doc, tables, inputs):
            record["equivalent_inputs"] = alternatives
    if state.get("import_batches"):
        for path, digest in inputs.items():
            if lineage.frozen_only(study, state, path, digest):
                inputs[path] = None


def update_review(record, parent, base, doc, changed, kinds, remaining):
    """Maintain the before/after comparison and warnings after structural edits."""
    pending = external_stats.pending(base)
    record["review_panels"] = sorted(
        {r["name"] for r in external_stats.pending(doc) if r not in pending}
    )
    record["panels"] = {
        n: dict(p, change_kinds=kinds[n]) for n, p in record["panels"].items() if n in kinds
    }
    for name in changed:
        for warning in parent["panels"][name]["warnings"]:
            if warning in record["warnings"]:
                record["warnings"].remove(warning)
        record.get("invariance_report", {}).pop(name, None)
        if name in kinds and name not in remaining:
            prev = record["panels"][name]
            record["panels"][name] = dict(
                change_kinds=kinds[name],
                before_size=prev["before_size"],
                before_png=prev["before_png"],
                before_sha256=prev["before_sha256"],
                after_size=None,
                changes=[],
                warnings=[],
            )
    record["warnings"] = [
        w
        for w in record["warnings"]
        if w.get("panel") not in changed and w.get("code") != "statistics_pending"
    ]
    record["warnings"].extend(
        dict(code="statistics_pending", message=f"{n} 的统计表需要复核")
        for n in record["review_panels"]
    )


def update(study, req, resolution, renderer, review, *, submitted, targets):
    key, kind = req["proposal_id"], req["kind"]
    body = req.get("request", req)
    appending = kind == "batch" and any(
        isinstance(step, dict) and step.get("kind") == "create" for step in body.get("steps", [])
    )
    with study.locked(readonly=True):
        state, ctx = read(study.state), read(study.context)
        parent = proposals.pending(study, key)
        if req.get("base_generation") not in (
            None,
            parent["generation"],
            parent["base_generation"],
        ):
            raise project.Conflict("Reopen the pending proposal.")
        if appending and (
            "import_files" in parent or "rebuild" in parent or parent["kind"] == "rollback"
        ):
            raise ValueError(
                "Review imports, rebuilds or history separately before adding drawings."
            )
        base = proposals.check_base(
            study, state, parent, rebinding=not appending and kind in {"revise", "replace", "batch"}
        )
        original, _ = proposals.candidate_document(study, parent)

    before = previews.panels(original)
    ids = {before[n]["plot_id"] for n, info in parent["panels"].items() if info["after_size"]}
    doc = deepcopy(original)
    prior_grid = state["grid"] if proposals.follows_plate(parent) else parent["grid"]
    grid = deepcopy(prior_grid)
    paths = {k: v["path"] for k, v in parent["tables"].items()}
    working = dict(state, tables=parent["tables"])
    authorized = {}
    if kind == "batch":
        steps, _ = proposals.batch(
            study,
            doc,
            parent["generation"],
            body,
            grid,
            paths,
            working,
            candidate_ids=ids,
            append_edits=authorized if appending else None,
            review=review,
            wrapped="request" in req,
        )
        if review and review.issues:
            return
    else:
        groups = {}
        scale_groups.release(doc)
        result = proposals.draw(
            study,
            doc,
            parent["generation"],
            req,
            grid,
            paths,
            working,
            groups,
            review=review,
            submitted=submitted,
        )
        if review and review.issues:
            return
        cascade = scale_groups.synchronize(original, doc, groups)
        proposals.check_scale_locks(state, cascade)
        if kind == "adjust":
            authorized = result | cascade
        revisions.check_scope(original, doc, ids)

    # Names belong to the gallery. Stable plot IDs identify surviving annotations,
    # even when a batch reuses a removed name or exchanges two names.
    by_id = {f["plot_id"]: f for f in doc["figures"]}
    changed = {
        name: by_id.get(f["plot_id"]) for name, f in before.items() if f != by_id.get(f["plot_id"])
    }
    added = {}
    if appending:
        if changed.keys() - authorized.keys():
            raise ValueError("Appending panels cannot change other reviewed drawings.")
        added = {f["name"]: f for f in doc["figures"] if f["name"] not in before}
    if not changed and not added:
        raise ValueError("No change to review.")
    edited = {
        name for name, f in changed.items() if not f or f["revision"] != before[name]["revision"]
    }
    if kind == "adjust":
        edited = set(body["edits"])
    frozen = revisions.freeze(
        ctx.get("proposal_annotations", {}).get(key, {}),
        changed if resolution else edited,
        resolution,
    )
    selected = {f["name"]: f for f in changed.values() if f}
    selected.update(added)
    tables = lineage.tables(doc, paths)
    direct = proposals.direct_sources(study, doc, tables, selected)
    evidence = derivation.freeze(
        study, state, original, doc, tables, selected, "adjust" if appending else kind
    )
    report = review or Report([])
    report.ready.update(selected)
    report.consistency = consistency.by_panel(doc, selected)
    report.check_capacity(doc, base)
    if report.issues and not review:
        report.reject()

    # The comparison stays against the accepted paper. Keep the original panel
    # dependency seals when independent display edits gain new drawings.
    record = deepcopy(parent)
    del record["proposal_id"]
    if "edits" in record:
        if kind == "adjust":
            for name, patch in body["edits"].items():
                prior = record["edits"].get(name)
                record["edits"][name] = (
                    adjust.operations(prior) + adjust.operations(patch) if prior else patch
                )
        else:
            record.pop("edits")
            record.update(
                kind="batch",
                base_grid_hash=project.digest(state["grid"]),
                registration_hash=project.digest([state["raw_files"], state["scripts"]]),
            )
    if record["kind"] == "batch" and "dependencies" in record and kind != "adjust":
        if not appending or not selection.independent(parent):
            record.pop("dependencies")
        elif not isinstance(record["dependencies"], dict):
            record["dependencies"] = proposals.panel_dependencies(state, base, parent["panels"])[0]
    if kind == "batch":
        record.setdefault("steps", []).extend(steps)
    elif "steps" in record or record["kind"] == "batch":
        record.setdefault("steps", []).append(dict(kind=kind, panels=list(changed)))
    for field in ("agent", "title", "note"):
        if field in req:
            record[field] = req[field]
    kinds = proposals.compare(base, doc, restoring=record["kind"] in ("rollback", "batch"))
    if not selected.keys() <= kinds.keys():
        raise ValueError("The revision must still change the reviewed panels.")
    linked = {
        n: True
        for n, p in parent["panels"].items()
        if p["change_kinds"] == ["linked_scale_sync"] and n in kinds and n not in edited
    }
    proposals.review_kinds(kinds, linked, record["kind"])
    record.pop("renames", None)
    if moves := lifecycle.moves_by_id(base, doc):
        record["renames"] = moves
    remaining = kinds.keys() & previews.panels(doc).keys()
    record.update(
        supersedes=key,
        focus_panel=next(iter(selected), next((n for n in kinds if n in remaining), None)),
        nonce=uuid4().hex,
        created_at=now(),
        grid=grid,
        tables=tables,
    )
    if grid != parent["grid"]:
        record["base_grid_hash"] = project.digest(state["grid"])
        record.pop("plates", None)
        record["before_grid"] = state["grid"]
        if plates := composer.difference(state["grid"], grid):
            record["plates"] = plates
    update_review(record, parent, base, doc, changed, kinds, remaining)
    proposals.tray_warnings(record, state["grid"], changed.keys() & remaining)
    dependencies(study, state, doc, record, remaining, evidence)
    proposals.seal_sources(state, base, doc, record, remaining)
    with study.locked(readonly=True):
        proposals.check_base(study, read(study.state), record)
    if review:
        return

    accepted = previews.panels(base)
    slugs = {n: previews.pdf_path(study, doc, f).stem for n, f in selected.items()}
    with TemporaryDirectory(dir=study.meta) as temp, publication.worker(renderer) as worker:
        folder = Path(temp) / "review"
        folder.mkdir()
        with study.locked(readonly=True):
            stage(study, folder, parent, changed, kinds)
            prior_images = {n: proposals.artifact(study, parent, n, "after") for n in authorized}

        readback = {name: {} for name in selected}

        def render(lane, name):
            dest = folder / "figures" / slugs[name]
            formats = state["submission_formats"] if "submission_hash" in record else ()
            return proposals.render_candidate(
                study, doc, selected[name], lane, dest, kind, formats, readback[name]
            )

        painted = (
            proposals.paint_panels(worker, selected, render, submitted or req) if selected else []
        )
        for name, output in zip(selected, painted, strict=True):
            info = parent["panels"].get(name, {})
            proof = None
            if name in authorized:
                proof = before[name], authorized[name], prior_grid, prior_images[name]
            proposals.record_panel(
                record,
                folder,
                selected[name],
                accepted.get(name),
                kinds[name],
                slugs[name],
                info.get("before_sha256"),
                output,
                report.consistency,
                proof=proof,
            )
            if info.get("before_png"):
                record["panels"][name]["before_png"] = info["before_png"]
        raw, record["generation"] = project.pack(doc)
        project.unpack(raw)
        (folder / "candidate.sciplot").write_bytes(raw)
        # Compute advisory fields before swapping the reviewed snapshot.
        receipt = proposals.receipt_for(
            record, selected.values(), state, readback, direct, added_names=added
        )
        if parent.get("note") and "note" not in req:
            changed_data = [
                f["name"]
                for name, f in changed.items()
                if f and _note_basis(f) != _note_basis(before[name])
            ]
            if changed_data:
                receipt["check_inherited_note"] = changed_data
        resolved, notices = replace(study, parent, record, folder, frozen, changed, doc, targets)
        receipt["warnings"] = record["warnings"] + notices
    return dict(
        receipt,
        proposal_id=record["proposal_id"],
        resolved_annotations=resolved,
        revised_panels=list(changed),
    )
