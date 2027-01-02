"""Review the whole paper in grid order. Only retire the annotations a proposal saw."""

from sciplot_core.current import project
from sciplot_core.current.addresses import catalog
from .inspection import resolve_pins

KINDS = {"adjust", "replace", "revise"}
CANDIDATE_KINDS = KINDS | {"remove", "rename", "batch"}
FIELDS = ("panel_notes", "panel_feedback", "panel_pins")


def check_scope(before, after, candidate_ids):
    """Compare identities, so name swaps cannot expand a review to accepted panels."""

    def protected(doc):
        return [f for f in doc["figures"] if f["plot_id"] not in candidate_ids]

    if protected(before) != protected(after):
        raise ValueError("This change also requires panels outside the pending proposal.")


def queue(state, ctx, figures=None, *, study=None):
    """Keep pending notes in their proposal's grid, even when names coincide."""
    from . import proposals, previews

    rows = panel_rows(state, ctx, figures)
    for key, notes in ctx.get("proposal_annotations", {}).items():
        record = proposals.pending(study, key)
        drawings = None
        if figures is not None:
            doc, _ = proposals.candidate_document(study, record)
            drawings = previews.panels(doc)
        for row in panel_rows(
            dict(grid=record["grid"], locked_panels=state["locked_panels"]), notes, drawings
        ):
            rows.append(dict(row, proposal_id=key))
    return rows


def focus(study, ctx, pending, figures):
    """Inline one review only. More panels and Pins remain in the paged queue."""
    from . import proposals, previews
    from .inspection import edit_targets

    key, panel = ctx["selected_proposal"], ctx["selected_panel"]
    matches = [
        p
        for p in pending
        if not (p.get("stale") or p.get("blocked_panels")) and (not key or p["proposal_id"] == key)
    ]
    if len(matches) != 1:
        return
    row = matches[0]
    if not row["panels"]:  # A preference or grid-only review has no drawing to inspect.
        return
    if not key and (panel or not figures.keys().isdisjoint(row["panels"])):
        return
    key = row["proposal_id"]
    notes = ctx.get("proposal_annotations", {}).get(key, {})
    with study.locked(readonly=True):
        record = proposals.pending(study, key)
        doc, _ = proposals.candidate_document(study, record)
    drawings = previews.panels(doc)
    names = [n for n in row["panels"] if n in drawings and (not panel or n == panel)]
    names.sort(key=lambda n: n not in notes.get("panel_pins", {}))
    row["generation"] = record["generation"]
    row["edit_targets"] = {n: edit_targets(drawings[n], current=True) for n in names[:6]}
    remaining = 12
    for name in names[:6]:
        if note := notes.get("panel_notes", {}).get(name):
            row.setdefault("panel_notes", {})[name] = note
        pins = notes.get("panel_pins", {}).get(name, [])[:remaining]
        if pins:
            ast = drawings[name]["declaration"]
            row.setdefault("panel_pins", {})[name] = resolve_pins(catalog(ast), pins, ast["layout"])
            for pin in pins:
                resolved = pin["resolved_target"]
                if resolved["target"] in pin.get("targets_config", {}):
                    resolved["config"] = pin["targets_config"].pop(resolved["target"])
            remaining -= len(pins)
    if len(names) > 6 or sum(len(notes.get("panel_pins", {}).get(n, [])) for n in names) > 12:
        row["more"] = "scope=revision_queue or panel_inspect"
    return True


def take_candidate(ctx, key):
    by_id = ctx.get("proposal_annotations", {})
    notes = by_id.pop(key, None)
    if not by_id:
        ctx.pop("proposal_annotations", None)
    return notes


def split_candidate(ctx, key, successor, names):
    """Move the latest notes and Pins under the same lease as the decision."""
    notes = ctx.get("proposal_annotations", {}).get(key)
    if notes:
        left = {
            field: {n: values.pop(n) for n in names if n in values}
            for field, values in notes.items()
        }
        if any(left.values()):
            ctx["proposal_annotations"][successor] = left
        if not any(notes.values()):
            take_candidate(ctx, key)


def finish_candidate(ctx, key, *, accept):
    notes = take_candidate(ctx, key)
    if not notes or not accept:
        return
    for name, pins in notes["panel_pins"].items():
        ctx.setdefault("panel_pins", {}).setdefault(name, []).extend(pins)
    for name, note in notes["panel_notes"].items():
        previous = ctx["panel_notes"].get(name)
        ctx["panel_notes"][name] = previous + "\n" + note if previous else note


def revise_candidate(ctx, key, successor, frozen, changed):
    """Keep concurrent edits. Move surviving normalized markers to the new panel size."""
    from .regions import box_mm

    notes = take_candidate(ctx, key)
    if not notes:
        return 0, {}
    archived = {}
    count = 0
    moves = {}
    for name, figure in changed.items():
        if figure is None:
            count += retire(notes, name, archive=archived)
            continue
        moves[name] = figure["name"]
        count += retire(notes, name, frozen, archive=archived)
        layout = figure["declaration"]["layout"]
        for pin in notes["panel_pins"].get(name, []):
            if "at_mm" in pin:
                pin["at_mm"] = [pin["x"] * layout["width_mm"], pin["y"] * layout["height_mm"]]
            if pin.get("kind") == "box":
                pin["box_mm"] = box_mm(pin["box"], layout)
    for field, entries in notes.items():
        notes[field] = {moves.get(name, name): value for name, value in entries.items()}
    if any(notes.values()):
        ctx.setdefault("proposal_annotations", {})[successor] = notes
    return count, archived


def panel_rows(state, ctx, figures=None):
    rows = []
    for group in state["grid"]:
        for name in group["panels"]:
            note, reason, pins = (ctx.get(key, {}).get(name) for key in FIELDS)
            if not (note or reason or pins):
                continue
            row = dict(
                panel=name,
                group=group["id"],
                locked=name in state["locked_panels"],
                pins=pins or [],
            )
            if note:
                row["panel_notes"] = note
            if reason:
                row["last_feedback"] = reason
            if figures is not None and pins:
                ast = figures[name]["declaration"]
                layout = ast["layout"]
                for pin in resolve_pins(catalog(ast), pins, layout):
                    if pin.get("kind") == "box":
                        continue
                    # Markers follow normalized panel coordinates after a resize.
                    pin["at_mm"] = [pin["x"] * layout["width_mm"], pin["y"] * layout["height_mm"]]
                    pin.setdefault("data_at", None)
            rows.append(row)
    return rows


def summary(rows):
    return dict(
        panel_count=len(rows),
        pin_count=sum(len(row["pins"]) for row in rows),
        panels=[row["panel"] for row in rows],
    )


def freeze(ctx, affected, req):
    """Seal IDs and individual digests so an intervening edit never gets discarded."""
    pins = {
        pin["id"]: project.digest(pin)
        for name in affected
        for pin in ctx.get("panel_pins", {}).get(name, [])
    }
    if "resolve_pins" in req:
        ids = req["resolve_pins"]
        if (
            not isinstance(ids, list)
            or not all(isinstance(i, str) and i in pins for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Use unique resolve_pins IDs from panels changed by this revision.")
        pins = {i: pins[i] for i in ids}
    return dict(
        pins=pins,
        **{
            key: {
                name: project.digest(value)
                for name, value in ctx.get(key, {}).items()
                if name in affected
            }
            for key in FIELDS[:2]
        },
    )


def retire(ctx, name, frozen=None, *, archive=None):
    count = 0
    for key in FIELDS[:2]:
        entries = ctx.get(key, {})
        if name in entries and (
            frozen is None or frozen[key].get(name) == project.digest(entries[name])
        ):
            value = entries.pop(name)
            if archive is not None:
                archive.setdefault(key, {})[name] = value
            count += 1
            if (
                key == "panel_feedback"
                and ctx.get("last_feedback") == value
                and value not in entries.values()
            ):
                ctx.pop("last_feedback", None)
    pins = ctx.get("panel_pins", {})
    if name in pins:
        before = pins.pop(name)
        keep = [
            p
            for p in before
            if frozen is not None and frozen["pins"].get(p["id"]) != project.digest(p)
        ]
        if keep:
            pins[name] = keep
        if archive is not None and len(keep) != len(before):
            remaining = {pin["id"] for pin in keep}
            archive.setdefault("panel_pins", {})[name] = [
                p for p in before if p["id"] not in remaining
            ]
        count += len(before) - len(keep)
    return count


def restore(ctx, archived):
    """Keep edits made since acceptance and recover the original marker order by ID."""
    for key, items in archived.items():
        for name, value in items.items():
            entries = ctx.setdefault(key, {})
            if key == "panel_pins":
                by_id = {p["id"]: p for p in value}
                by_id.update({p["id"]: p for p in entries.get(name, [])})
                entries[name] = list(by_id.values())
            else:
                entries.setdefault(name, value)
                if key == "panel_feedback":
                    ctx.setdefault("last_feedback", entries[name])
