"""Reflow existing physical tracks without reinterpreting measurements or panel order."""

from math import fsum
from sciplot_core.current import figure, panel, project
from sciplot_core.rendering_contract import journals
from . import composer, previews


def conflict(names):
    exc = ValueError("locked_retarget_conflict: " + ", ".join(sorted(names)))
    exc.reason_code = "locked_retarget_conflict"
    raise exc


def reflow(grid, doc, selected, locked, old_name, target):
    old = journals.profile(old_name)
    before = composer.positions(grid)
    sizes = composer.sizes(doc)
    new = journals.profile(target)["retarget"]
    for group in grid:
        cells = group.get("plate", [])
        placed = {c["panel"] for c in cells if c["kind"] == "panel"}
        if not placed.intersection(selected):
            continue
        columns = group["tracks"]["columns_mm"]
        if columns in (old["tracks_mm"], old["retarget"]["tracks_mm"]) and len(columns) == len(
            new["tracks_mm"]
        ):
            preferred = new["tracks_mm"]
        else:
            preferred = [journals.column_width(old_name, target, w) for w in columns]
        if placed & locked:
            blocked = {
                c["panel"]
                for c in cells
                if c.get("panel") in locked
                and (
                    fsum(preferred[c["col"] : composer.bounds(c)[1]]) != sizes[c["panel"]][0]
                    or fsum(preferred[: c["col"]]) != fsum(columns[: c["col"]])
                )
            }
            if blocked:
                conflict(blocked)
        # Each placed panel constrains a difference between two column boundaries.
        # Stretch unconstrained tracks proportionally inside each connected interval.
        edges = {}
        for cell in cells:
            if cell["kind"] != "panel":
                continue
            a, b = cell["col"], composer.bounds(cell)[1]
            width = sizes[cell["panel"]][0]
            edges.setdefault(a, []).append((b, width))
            edges.setdefault(b, []).append((a, -width))
        knots = {0: 0.0}
        for i in range(len(columns) + 1):
            if i not in knots and (i in edges or i == len(columns)):
                left = max(j for j in knots if j < i)
                knots[i] = knots[left] + fsum(preferred[left:i])
            if i not in knots:
                continue
            pending = [i]
            while pending:
                a = pending.pop()
                for b, delta in edges.get(a, []):
                    x = knots[a] + delta
                    if b not in knots:
                        knots[b] = x
                        pending.append(b)
                    elif abs(knots[b] - x) > 1e-8:
                        if placed & locked:
                            conflict(placed & locked)
                        raise ValueError(
                            f"{group['id']}: conflicting column spans. Recompose this plate."
                        )
        tracks = []
        ordered = sorted(knots)
        for a, b in zip(ordered, ordered[1:], strict=False):
            factor = (knots[b] - knots[a]) / fsum(preferred[a:b])
            tracks.extend(round(v * factor, 10) for v in preferred[a:b])
        composer.compose(
            grid, group["id"], cells, doc, tracks=dict(group["tracks"], columns_mm=tracks)
        )
    after = composer.positions(grid)
    if moved := {name for name in locked if before[name] != after[name]}:
        conflict(moved)


def prepare(doc, grid, state, body):
    target = body.get("target_journal")
    journals.profile(target)
    panels = previews.panels(doc)
    locked = set(state["locked_panels"])
    names = body.get("panels")
    if names is not None:
        if (
            not isinstance(names, list)
            or not names
            or any(not isinstance(n, str) or n not in panels for n in names)
            or len(set(names)) != len(names)
        ):
            raise ValueError("Select distinct existing panels for retarget.")
        if set(names) & locked:
            conflict(set(names) & locked)
    selected = set(names if names is not None else panels) - locked
    if not selected:
        raise ValueError("No unlocked panel selected.")
    paper = doc.setdefault("paper", dict(samples={}, units={}))
    old = paper.get("journal", "house")
    for name, f in panels.items():
        if name not in selected:
            continue
        spec = f["spec"]
        source = spec.get("journal", "house")
        layout = spec["layout"]
        width = journals.column_width(source, target, layout["width_mm"])
        journals.retarget(spec, target)
        panel.set_size(f, dict(width_mm=width, height_mm=layout["height_mm"]))
        figure.fit(f)
        f["revision"] += 1
    if selected == panels.keys() - locked:
        paper.update(journal=target, column_profile=target)
    reflow(grid, doc, selected, locked, old, target)
    return selected


def proof(before, after, body):
    def hashes(doc):
        return {f["name"]: project.digest(f["datasets"]) for f in doc["figures"]}

    original, final = hashes(before), hashes(after)
    if final != original:
        raise ValueError("A journal change cannot modify a frozen dataset.")
    return dict(
        target_journal=body["target_journal"],
        verified_panels=len(final),
        datasets_sha256=project.digest(original),
        unexpected_drift=[],
    )
