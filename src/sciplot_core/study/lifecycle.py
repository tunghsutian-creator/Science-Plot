"""Identity-preserving panel transactions on a private study snapshot."""

from copy import deepcopy
from sciplot_core.current import changes, project, publication, scale_groups
from . import composer, lineage, previews


def targets(kind, body):
    """Only named existing panels identify a review. Never infer one from a new name or table."""
    if kind in ("batch", "revise") and isinstance(body.get("steps"), list):
        names, created = [], set()
        for step in body["steps"]:
            if not isinstance(step, dict):
                continue
            action = step.get("kind", "revise")
            if action == "create":
                created.update(targets("replace", step))
            else:
                names.extend(n for n in targets(action, step) if n not in created)
        return names
    if kind in ("adjust", "revise"):
        return [body["panel"]] if "panel" in body else list(body.get("edits", {}))
    if kind == "replace":
        return [f.get("name") if isinstance(f, dict) else None for f in body.get("figures", [])]
    if kind == "rename":
        return list(body.get("renames", {}))
    return body.get("panels", []) if kind == "remove" else []


def select(kind, body, existing, state, grid):
    names = targets(kind, body)
    if (
        not isinstance(names, list)
        or not names
        or not all(isinstance(n, str) and n in existing for n in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError("Select each existing panel once.")
    composer.check_locks(state["locked_panels"], composer.positions(state["grid"]), grid, names)
    return set(names)


def clear(cell):
    cell.pop("panel")
    cell.pop("height_mm", None)
    cell["kind"] = "empty"


def remove(doc, grid, names, state):
    for name, dependencies in lineage.graph(state, doc)["panels"].items():
        if name not in names and (upstream := names.intersection(dependencies["reviews"])):
            raise ValueError(
                f"{name} depends on {sorted(upstream)} through review_with. Include it in remove or replace it first."
            )
    scale_groups.update_references(doc, removed=names)
    doc["figures"] = [f for f in doc["figures"] if f["name"] not in names]
    for group in grid:
        group["panels"] = [n for n in group["panels"] if n not in names]
        for c in group.get("plate", []):
            if c.get("panel") in names:
                clear(c)
    changes.finalize(doc)


def restore_slots(doc, grid, existing, added):
    by_name = {f["name"]: f for f in added}
    doc["figures"] = [by_name.get(name, f) for name, f in existing.items()]
    release_resized(grid, existing, doc, by_name)
    changes.finalize(doc)


def release_resized(grid, existing, doc, changed):
    """A size change may empty its old slot. Never move a neighbouring cell."""
    if not any("plate" in group for group in grid):
        return
    old = composer.sizes(dict(figures=list(existing.values())))
    new = composer.sizes(doc)
    for group in grid:
        for cell in group.get("plate", ()):
            name = cell.get("panel")
            if name in changed and old[name] != new[name]:
                clear(cell)


def rename(doc, grid, moves):
    if not isinstance(moves, dict) or not all(
        isinstance(n, str) and n and n == n.strip() and n != k for k, n in moves.items()
    ):
        raise ValueError("Map existing names to distinct, nonempty new panel names.")
    for f in doc["figures"]:
        f["name"] = moves.get(f["name"], f["name"])
        f["declaration"]["name"] = f["name"]
        for src in f["sources"]:
            link = src.get("link", {})
            if link.get("review_panel") in moves:
                link["review_panel"] = moves[link["review_panel"]]
    scale_groups.update_references(doc, moves=moves)
    previews.panels(doc)
    for group in grid:
        group["panels"] = [moves.get(n, n) for n in group["panels"]]
        for c in group.get("plate", []):
            if c.get("panel") in moves:
                c["panel"] = moves[c["panel"]]


def moves_by_id(base, doc):
    old = {f["plot_id"]: f["name"] for f in base["figures"]}
    moves = {
        old[f["plot_id"]]: f["name"]
        for f in doc["figures"]
        if f["plot_id"] in old and old[f["plot_id"]] != f["name"]
    }
    return moves


def renames(base, doc):
    """Recognise a pure rename in either direction, including a history rollback."""
    moves = moves_by_id(base, doc)
    if not moves or len(base["figures"]) != len(doc["figures"]):
        return {}
    renamed = deepcopy(base)
    try:
        rename(renamed, [], moves)
    except ValueError:
        return {}
    return moves if renamed == doc else {}


def context(ctx, moves):
    for key in ("panel_notes", "panel_pins", "panel_feedback"):
        ctx[key] = {moves.get(k, k): v for k, v in ctx.get(key, {}).items()}
    if not ctx.get("selected_proposal"):
        ctx["selected_panel"] = moves.get(ctx["selected_panel"], ctx["selected_panel"])


def stage_prints(study, state, base, doc, files, renderer):
    """Prepare copies outside the write lease, including slug changes of untouched panels."""
    old = {f["plot_id"]: f for f in base["figures"]}
    records = state.get("meeting_png", {})
    jobs = []
    for fig in doc["figures"]:
        prev = old.get(fig["plot_id"])
        dest = previews.png_path(study, doc, fig)
        source = previews.png_path(study, base, prev) if prev else None
        pdf = files.get(previews.pdf_path(study, doc, fig))
        if pdf is None:
            if not prev or source == dest:
                continue
            pdf = previews.link_bytes(
                previews.pdf_path(study, base, prev), state["renders"][fig["name"]]
            )
            if pdf is None:
                raise project.Conflict("Sync the missing panel PDF before changing its filename.")
        if source and source.exists() and (record := records.get(source.name)):
            if record["pdf_sha256"] == previews.sha(pdf):
                raw = source.read_bytes()
                if previews.sha(raw) == record["sha256"]:
                    files[dest] = raw
                    continue
        jobs.append((dest, pdf, fig))

    if jobs:
        # These are inexpensive PDF conversions. Reuse the warm worker under its lease.
        with publication.worker(renderer) as worker:
            for dest, pdf, fig in jobs:
                files[dest] = previews.print_png(worker, pdf, fig)


def publish_prints(study, state, doc, files):
    """Verify ownership before overwriting anything. Missing PNGs are allowed."""
    records = state.setdefault("meeting_png", {})
    for fig in doc["figures"]:
        path = previews.png_path(study, doc, fig)
        if path in files:
            previews.print_digest(path, records)
            records[path.name] = dict(
                sha256=previews.sha(files[path]),
                pdf_sha256=state["renders"][fig["name"]]["pdf_sha256"],
            )


def reuse(study, base, previous, fig, state, worker, dest):
    """Check all three accepted artifacts before resealing the changed panel name."""
    receipt = state["renders"][previous["name"]]
    previews.check_receipt(previous, receipt)
    cached = previews.cached(study, worker, base, previous, receipt)
    raw = previews.link_bytes(previews.svg_path(study, base, previous), receipt)
    if raw is None:
        vector = previews.read_vector(
            study, previews.vector_path(study, receipt), receipt, persist=False, legacy=True
        )
        raw = vector.rpartition(previews.SEAL_PREFIX)[0] if vector else None
    if not cached or not raw:
        raise project.Conflict("Missing verified panel artwork. Sync the panel before renaming.")
    pdf, png, _ = cached
    if previews.sha(raw) != receipt.get("svg_sha256"):
        raise project.Conflict("SVG changed since review.")
    if not previews.current(raw):
        # A renamed v4 panel receives a new review. Refresh its legacy vector there.
        return previews.render(study, base, fig, worker, vector=dest.with_suffix(".svg"))
    dest.with_suffix(".svg").write_bytes(raw)
    binding = project.digest([project.digest(fig), receipt["ir_hash"], receipt["pdf_sha256"]])
    return pdf, png, dict(receipt, binding=binding)
