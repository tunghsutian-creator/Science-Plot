"""Select observed point markers in one actual physical occurrence, not in the data."""

from bisect import bisect_left
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations, groupby
from math import floor, hypot, isfinite
from typing import Any

from sciplot_core.policy.frame_export import (
    BETWEEN_SERIES_SEPARATION_DIAMETERS,
    MARKER_SEPARATION_DIAMETERS,
)
from .mark_geometry import coordinates, fraction, measured_pair_runs, visible_mark


@dataclass(frozen=True, slots=True)
class PairedMarkerCenter:
    index: int
    run_index: int
    x_mm: float
    y_mm: float


def paired_marker_centers(
    data: dict[str, list[Any]],
    x_scale: dict[str, Any],
    y_scale: dict[str, Any],
    plot_mm: Sequence[float],
    *,
    stride: int = 1,
) -> Iterator[PairedMarkerCenter]:
    """Apply manual finite-run stride before graph clipping, as native points do."""
    left, top, width, height = plot_mm
    for run, offset, index, x, y in measured_pair_runs(data):
        if offset % stride or not (isfinite(x) and isfinite(y)):
            continue
        if (x_scale["transform"] == "log" and x <= 0) or (y_scale["transform"] == "log" and y <= 0):
            continue
        fx, fy = fraction(x, x_scale), fraction(y, y_scale)
        if 0 <= fx <= 1 and 0 <= fy <= 1:
            yield PairedMarkerCenter(index, run, left + fx * width, top + (1 - fy) * height)


@dataclass(frozen=True)
class MeasuredMarker:
    view_id: str
    layer_id: str
    mark_id: str
    index: int

    def reference(self) -> dict[str, Any]:
        return {
            "family": "curve",
            "view_id": self.view_id,
            "layer_id": self.layer_id,
            "mark_id": self.mark_id,
            "index": self.index,
        }


@dataclass(frozen=True)
class MarkerGlyph:
    representative: MeasuredMarker
    observations: tuple[MeasuredMarker, ...]
    x_mm: float
    y_mm: float
    radius_mm: float
    landmark: bool


@dataclass(frozen=True)
class MarkerSelection:
    glyphs: tuple[MarkerGlyph, ...]
    collisions: tuple[dict[str, Any], ...]
    counts: dict[str, int]

    def indices(self, mark_id: str) -> tuple[int, ...]:
        return tuple(
            sorted(
                g.representative.index for g in self.glyphs if g.representative.mark_id == mark_id
            )
        )

    def public(self) -> dict[str, Any]:
        return {
            "visible": dict(self.counts),
            "glyphs": [
                {
                    "reference": g.representative.reference(),
                    "observations": [r.reference() for r in g.observations],
                    "x_mm": g.x_mm,
                    "y_mm": g.y_mm,
                    "radius_mm": g.radius_mm,
                    "landmark": g.landmark,
                }
                for g in self.glyphs
            ],
            "unavoidable_collisions": list(self.collisions),
        }


@dataclass(frozen=True)
class _Candidate:
    reference: MeasuredMarker
    xy: tuple[float, float]
    radius: float
    landmark: bool
    manual: bool
    selected: bool
    protected: bool = False


def nearby(traces, pitch=2.0):
    """Only compare centres in neighbouring cells of the final panel."""
    from sciplot_core.plot_layout.decorations import PT_MM

    cells = {}
    closest = pitch
    for trace in traces:
        # Compare to prior traces only. A dense trace is never compared to itself.
        points = {(x / PT_MM, y / PT_MM) for x, y in trace}
        for x, y in points:
            col, row = floor(x / pitch), floor(y / pitch)
            for a in range(col - 1, col + 2):
                for b in range(row - 1, row + 2):
                    for u, v in cells.get((a, b), ()):
                        closest = min(closest, hypot(x - u, y - v))
                        if closest == 0:
                            return 0.0
        for x, y in points:
            cells.setdefault((floor(x / pitch), floor(y / pitch)), []).append((x, y))
    return closest if closest < pitch else None


def marker_spacing(view, datasets, scales, frame, *, radar=False):
    """Measure cross-series gaps between visible status or radar markers in points."""
    from .mark_geometry import data_coordinates

    marks, traces = [], []
    for layer in view["layers"]:
        if not layer.get("visible", True):
            continue
        for mark in layer["marks"]:
            if radar:
                if mark["type"] != "point" or not mark.get("visible", True):
                    continue
            elif "min_separation_diameters" not in mark or mark.get("sparse"):
                continue
            marks.append(mark)
            centers = paired_marker_centers(
                data_coordinates(datasets, layer),
                scales[layer["x_scale"]],
                scales[layer["y_scale"]],
                frame,
            )
            traces.append([(p.x_mm, p.y_mm) for p in centers])
    return marks, nearby(traces, 2.0 if radar else 4.0) if len(marks) > 1 else None


def _archived_turns(centers, height):
    """Original v2 selector, required for frozen projects."""
    for i in range(1, len(centers) - 1):
        a, b, c = centers[i - 1 : i + 2]
        if a.run_index != c.run_index or (b.y_mm - a.y_mm) * (c.y_mm - b.y_mm) >= 0:
            continue
        t = (b.x_mm - a.x_mm) / (c.x_mm - a.x_mm) if a.x_mm != c.x_mm else 0.5
        baseline = a.y_mm + (c.y_mm - a.y_mm) * (t if 0 <= t <= 1 else 0.5)
        prominence = abs(b.y_mm - baseline)
        if prominence > 0.03 * height + 1e-12:
            yield prominence, i


def _basins(values):
    """Minimum reached before meeting a higher peak, in one linear pass."""
    stack = []
    for y in values:
        floor_y = y
        while stack and stack[-1][0] <= y:
            floor_y = min(floor_y, stack.pop()[1])
        stack.append((y, floor_y))
        yield floor_y


def _prominent_turns(centers, height):
    """Physical topographic prominence on each finite run, for both polarities."""
    for _, run in groupby(enumerate(centers), key=lambda pair: pair[1].run_index):
        # A plateau owns one measured centre. Never bridge a missing interval.
        turns = []
        for y, flat in groupby(run, key=lambda pair: pair[1].y_mm):
            indices = [i for i, _ in flat]
            turns.append((indices[len(indices) // 2], y))
        for sign in (1, -1):
            values = [sign * y for _, y in turns]
            left = list(_basins(values))
            right = list(_basins(reversed(values)))[::-1]
            top, bottom = max(values), min(values)
            for i in range(1, len(values) - 1):
                y = values[i]
                if not values[i - 1] < y > values[i + 1]:
                    continue
                # The surviving global extremum has no higher neighbour.
                # Its persistence spans the run, including a truncated shoulder.
                base = bottom if y == top > max(values[0], values[-1]) else max(left[i], right[i])
                if y - base >= 0.03 * height:
                    yield y - base, turns[i][0]


def _clear(c, radius, name, occupied):
    return all(
        hypot(c.x_mm - d.x_mm, c.y_mm - d.y_mm)
        >= (radius + r)
        * (MARKER_SEPARATION_DIAMETERS if name == other else BETWEEN_SERIES_SEPARATION_DIAMETERS)
        for d, r, other in occupied
    )


def _candidates(
    ir: dict[str, Any],
    view: dict[str, Any],
    plot_mm: Sequence[float],
    footprint: Callable[[dict[str, Any]], float],
) -> Iterator[_Candidate]:
    scales = {scale["id"]: scale for scale in ir["scales"]}
    series, occupied = [], []
    protected = set()
    current = "curve_policy" in view
    for layer in view["layers"]:
        if not layer.get("visible", True):
            continue
        for mark in layer["marks"]:
            if layer["role"] != "measurement" and "min_separation_diameters" not in mark:
                continue
            if mark["type"] != "point" or not visible_mark(
                "point", {"marker_opacity": 1, **mark["style"]}
            ):
                continue
            style = mark["style"]
            manual = style.get("marker_density") != "physical"
            radius = footprint(mark)
            if not isfinite(radius) or radius <= 0:
                raise ValueError("The native marker needs an exact positive physical footprint.")
            data = coordinates(ir, layer)
            centers = tuple(
                paired_marker_centers(
                    data,
                    scales[layer["x_scale"]],
                    scales[layer["y_scale"]],
                    plot_mm,
                    stride=style.get("marker_thin_factor", 1) if manual else 1,
                )
            )
            if "size" in data:
                from .continuous import diameter

                for c in centers:
                    r = diameter(view["bubble"], data["size"][c.index]) * 25.4 / 144
                    occupied.append((c, r, mark["id"]))
                    yield _Candidate(
                        MeasuredMarker(view["id"], layer["id"], mark["id"], c.index),
                        (c.x_mm, c.y_mm),
                        r,
                        False,
                        True,
                        True,
                    )
                continue
            # Short status runs stay protected even beside a dense run.
            required = set()
            limit = 5 if "min_separation_diameters" in mark else 1
            for _, run in groupby(enumerate(centers), key=lambda pair: pair[1].run_index):
                indices = [i for i, _ in run]
                if view.get("curve_policy") == "v3" and len(indices) <= limit:
                    required.update(indices)
                    protected.update((mark["id"], i) for i in indices)
                else:
                    required.update((indices[0], indices[-1]))
            # Stable scientific identity, independent of the order-derived layer IDs.
            adaptive = not manual and (mark.get("sparse") or len(centers) > 25)
            if (
                current
                and adaptive
                and "min_separation_diameters" not in mark
                and len(centers) <= 20
            ):
                # Check all pairs, including folds that approach an earlier observation.
                adaptive = any(
                    hypot(a.x_mm - b.x_mm, a.y_mm - b.y_mm)
                    < 2 * radius * MARKER_SEPARATION_DIAMETERS
                    for a, b in combinations(centers, 2)
                )
            if not adaptive:
                required = set(range(len(centers)))
            key = (
                layer.get("label", ""),
                tuple((c.x_mm, c.y_mm) for c in centers),
                style.get("marker", ""),
                style.get("marker_color", ""),
            )
            series.append((key, layer, mark, centers, required, set(required), radius, manual))
            occupied.extend((centers[i], radius, mark["id"]) for i in required)

    dense = sorted((s for s in series if len(s[4]) < len(s[3])), key=lambda s: s[0])
    if current:
        # Endpoints are already occupied. Reserve prominent observed turns before arc fill.
        extrema = _prominent_turns if view["curve_policy"] == "v3" else _archived_turns
        turns = sorted(
            (-height, rank, i)
            for rank, (_, _, mark, centers, _, _, _, _) in enumerate(dense)
            if "min_separation_diameters" not in mark
            for height, i in extrema(centers, plot_mm[3])
        )
        for _, rank, i in turns:
            _, _, mark, centers, required, chosen, radius, _ = dense[rank]
            if _clear(centers[i], radius, mark["id"], occupied):
                required.add(i)
                chosen.add(i)
                occupied.append((centers[i], radius, mark["id"]))
    queues = []
    for rank, (_, _, mark, centers, _, chosen, radius, _) in enumerate(dense):
        # Weight horizontal coverage and arc length together. Each finite run
        # owns its endpoints, and each interior interval can claim one sample.
        queue = []
        start = 0
        while start < len(centers):
            end, arc = start, [0.0]
            while end + 1 < len(centers) and centers[end + 1].run_index == centers[start].run_index:
                c, d = centers[end], centers[end + 1]
                dx = abs(c.x_mm - d.x_mm)
                length = hypot(dx, c.y_mm - d.y_mm)
                arc.append(
                    arc[-1] + length if mark.get("sparse") else arc[-1] + 0.55 * dx + 0.45 * length
                )
                end += 1
            spacing = 6.0 if mark.get("sparse") else max(3.55, plot_mm[2] / 21)
            intervals = max(1, round(arc[-1] / spacing))
            step = arc[-1] / intervals
            for j in range(1, intervals):
                target = (j + 0.7 * ((rank + 0.5) / len(dense) - 0.5)) * step
                left, right = (bisect_left(arc, target + sign * step * 0.6) for sign in (-1, 1))

                def score(i, centers=centers, start=start, arc=arc, target=target, step=step):
                    a, b, c = centers[start + i - 1 : start + i + 2]
                    extremum = (b.y_mm - a.y_mm) * (c.y_mm - b.y_mm) < 0
                    return abs(arc[i] - target) - 0.3 * step * extremum

                queue.append(
                    [
                        start + i
                        for i in sorted(range(max(1, left), min(right, end - start)), key=score)
                    ]
                )
            start = end + 1
        queues.append((mark["id"], centers, chosen, radius, queue))

    # Allocate in rounds, rotating tie breaks. Both sparse measurements and
    # dense endpoints are reserved before any curve receives an interior slot.
    for turn in range(max((len(q[-1]) for q in queues), default=0)):
        offset = turn % len(queues)
        for name, centers, chosen, radius, queue in sorted(
            queues[offset:] + queues[:offset], key=lambda q: len(q[2])
        ):
            if turn >= len(queue):
                continue
            for i in queue[turn]:
                c = centers[i]
                if _clear(c, radius, name, occupied):
                    chosen.add(i)
                    occupied.append((c, radius, name))
                    break
    for _, layer, mark, centers, required, selected, radius, manual in sorted(
        series, key=lambda s: s[0]
    ):
        for i, center in enumerate(centers):
            yield _Candidate(
                MeasuredMarker(view["id"], layer["id"], mark["id"], center.index),
                (center.x_mm, center.y_mm),
                radius,
                i in required and not manual,
                manual,
                i in selected,
                (mark["id"], i) in protected,
            )


def marker_occurrence(
    ir: dict[str, Any],
    view: dict[str, Any],
    *,
    footprint: Callable[[dict[str, Any]], float],
    plot_mm: Sequence[float] | None = None,
) -> MarkerSelection:
    """Round-robin selection inside one native plot rectangle.

    Exact co-locations on a layer share a glyph. Automatic symbols compete for
    space in the final frame, preserving short status runs and isolated readings.
    Manual marks remain obstacles. Selected marks stay on acquired coordinates.
    """
    if plot_mm is None:
        plot_mm = next(
            panel["plot_mm"] for panel in ir["layout"]["panels"] if panel["view_id"] == view["id"]
        )
    candidates = tuple(_candidates(ir, view, plot_mm, footprint))
    if not candidates:
        return MarkerSelection((), (), {"eligible": 0, "painted": 0, "represented": 0})
    groups: dict[tuple[float, float, str], list[_Candidate]] = {}
    for item in candidates:
        if item.selected:
            groups.setdefault((*item.xy, item.reference.layer_id), []).append(item)

    fixed_seeds: list[tuple[MarkerGlyph, bool, bool]] = []
    seeds: list[tuple[MarkerGlyph, bool, bool]] = []
    fills: list[tuple[MarkerGlyph, bool, bool]] = []
    for (x, y, _), members in groups.items():
        fixed = [m for m in members if m.manual]
        adaptive = [m for m in members if not m.manual]
        priority = next((m for m in adaptive if m.landmark), adaptive[0] if adaptive else None)
        # The first manual center is the representative of any adaptive
        # alternatives; don't erase other physically painted manual marks.
        if fixed:
            all_references = (
                tuple(m.reference for m in members) if adaptive else (fixed[0].reference,)
            )
            fixed_seeds.append(
                (
                    MarkerGlyph(
                        fixed[0].reference,
                        all_references,
                        x,
                        y,
                        fixed[0].radius,
                        bool(priority and priority.landmark),
                    ),
                    True,
                    bool(adaptive),
                )
            )
            fixed_seeds.extend(
                (MarkerGlyph(m.reference, (m.reference,), x, y, m.radius, False), True, False)
                for m in fixed[1:]
            )
        else:
            assert priority is not None
            row = (
                MarkerGlyph(
                    priority.reference,
                    tuple(m.reference for m in members),
                    x,
                    y,
                    priority.radius,
                    priority.landmark,
                ),
                False,
                True,
            )
            (seeds if priority.landmark else fills).append(row)

    # A spatial bin has the maximum possible pair clearance as its side;
    # only its immediate neighbors can block it. A finite-run endpoint isn't
    # sacrificed for a greedy optional marker placed earlier in the series.
    # High-density warning runs may turn back onto an earlier endpoint.
    # Retain the underlying line but suppress crowded glyphs at the actual print size.
    stagger = view.get("curve_policy") == "v3"
    # Keep every instrument status within a short run. Dense warning runs
    # alone need a separate within-run thinning distance.
    minimum = {
        m["id"]: 0 if stagger and not m.get("sparse") else m["min_separation_diameters"]
        for layer in view["layers"]
        for m in layer["marks"]
        if "min_separation_diameters" in m
    }
    side = (
        2
        * max(MARKER_SEPARATION_DIAMETERS, BETWEEN_SERIES_SEPARATION_DIAMETERS, *minimum.values())
        * max(m.radius for m in candidates)
    )
    protected = {c.reference for c in candidates if c.protected}
    if stagger:
        # Give status marks first choice, then rotate competing traces by
        # observed row so the first label cannot monopolize a convergence.
        def priority_row(row):
            ref = row[0].representative
            return (ref not in protected, ref.mark_id not in minimum), ref.index

        rotated = []
        for (_, i), run in groupby(sorted(seeds, key=priority_row), key=priority_row):
            peers = list(run)
            offset = i % len(peers)
            rotated.extend(peers[offset:] + peers[:offset])
        seeds = rotated
    cells: dict[tuple[int, int], list[tuple[MarkerGlyph, bool]]] = {}
    glyphs: list[MarkerGlyph] = []
    collisions: list[dict[str, Any]] = []
    for glyph, manual, has_adaptive in (*fixed_seeds, *seeds, *fills):
        gx, gy = floor(glyph.x_mm / side), floor(glyph.y_mm / side)
        limit = 0 if manual else minimum.get(glyph.representative.mark_id, 0)
        if has_adaptive or glyph.landmark:
            obstructed = []
            for bx in range(gx - 1, gx + 2):
                for by in range(gy - 1, gy + 2):
                    for other, other_manual in cells.get((bx, by)) or ():
                        distance = hypot(glyph.x_mm - other.x_mm, glyph.y_mm - other.y_mm)
                        if distance == 0 and manual and other_manual:
                            continue
                        same = glyph.representative.layer_id == other.representative.layer_id
                        pitch = (
                            MARKER_SEPARATION_DIAMETERS
                            if same
                            else 1.0
                            if stagger
                            else BETWEEN_SERIES_SEPARATION_DIAMETERS
                        )
                        required = (max(pitch, limit) if same else pitch) * (
                            glyph.radius_mm + other.radius_mm
                        )
                        if distance < required:
                            obstructed.append((other, distance, required))
            if (
                not manual
                and glyph.representative not in protected
                and any(
                    limit
                    if glyph.representative.layer_id == other.representative.layer_id
                    else stagger
                    for other, _, _ in obstructed
                )
            ):
                continue
            collisions.extend(
                {
                    "left": other.representative.reference(),
                    "right": glyph.representative.reference(),
                    "distance_mm": distance,
                    "required_mm": required,
                }
                for other, distance, required in obstructed
            )
        cells.setdefault((gx, gy), []).append((glyph, manual))
        glyphs.append(glyph)
    # No physical-mode sorting changes native plot/legend order or original
    # point order; only the glyph set varies by occurrence.
    order = {item.reference: i for i, item in enumerate(candidates)}
    glyphs.sort(key=lambda g: order[g.representative])
    return MarkerSelection(
        tuple(glyphs),
        tuple(collisions),
        {
            "eligible": len(candidates),
            "painted": len(glyphs),
            "represented": len({r for glyph in glyphs for r in glyph.observations}),
        },
    )
