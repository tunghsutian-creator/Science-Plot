"""Select observed point markers in one actual physical occurrence, not in the data."""
from bisect import bisect_left
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from math import floor, hypot, isfinite
from typing import Any

from sciplot_core.policy.frame_export import (
    BETWEEN_SERIES_SEPARATION_DIAMETERS, MARKER_SEPARATION_DIAMETERS,
)
from .mark_geometry import data_coordinates, fraction, measured_pair_runs, visible_mark


@dataclass(frozen=True, slots=True)
class PairedMarkerCenter:
    index: int
    run_index: int
    x_mm: float
    y_mm: float


def paired_marker_centers(data: dict[str, list[Any]], x_scale: dict[str, Any], y_scale: dict[str, Any],
                          plot_mm: Sequence[float], *, stride: int = 1) -> Iterator[PairedMarkerCenter]:
    """Apply manual finite-run stride before graph clipping, as native points do."""
    left, top, width, height = plot_mm
    for run, offset, index, x, y in measured_pair_runs(data):
        if offset % stride or not (isfinite(x) and isfinite(y)):
            continue
        if (x_scale["transform"] == "log" and x <= 0) or (y_scale["transform"] == "log" and y <= 0):
            continue
        fx, fy = fraction(x,x_scale), fraction(y,y_scale)
        if 0 <= fx <= 1 and 0 <= fy <= 1:
            yield PairedMarkerCenter(index,run,left+fx*width,top+(1-fy)*height)


@dataclass(frozen=True)
class MeasuredMarker:
    view_id: str
    layer_id: str
    mark_id: str
    index: int

    def reference(self) -> dict[str, Any]:
        return {"family":"curve","view_id":self.view_id,"layer_id":self.layer_id,
                "mark_id":self.mark_id,"index":self.index}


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
        return tuple(sorted(g.representative.index for g in self.glyphs if g.representative.mark_id == mark_id))

    def public(self) -> dict[str, Any]:
        return {"visible": dict(self.counts),
                "glyphs": [{"reference":g.representative.reference(),"observations":[r.reference() for r in g.observations],
                            "x_mm":g.x_mm,"y_mm":g.y_mm,"radius_mm":g.radius_mm,"landmark":g.landmark} for g in self.glyphs],
                "unavoidable_collisions": list(self.collisions)}


@dataclass(frozen=True)
class _Candidate:
    reference: MeasuredMarker
    xy: tuple[float, float]
    radius: float
    landmark: bool
    manual: bool
    selected: bool


def _candidates(ir: dict[str, Any], view: dict[str, Any], plot_mm: Sequence[float],
                footprint: Callable[[dict[str, Any]], float]) -> Iterator[_Candidate]:
    scales = {scale["id"]: scale for scale in ir["scales"]}
    dense = [m for s in view["layers"] if s.get("visible", True) and s["role"] == "measurement"
             for m in s["marks"] if m["type"] == "point" and m["style"].get("marker_density") == "physical"
             and len(ir["datasets"][s["dataset_id"]]["columns"][s["mappings"]["x"]]["values"]) > 25]
    phases = {m["id"]: i / len(dense) for i, m in enumerate(dense)}
    diameter = 2 * max(map(footprint, dense), default=0.)
    pitch = diameter * max(1.4 * MARKER_SEPARATION_DIAMETERS, min(4.5, len(dense)*BETWEEN_SERIES_SEPARATION_DIAMETERS))
    prior = []
    for layer in view["layers"]:
        if not layer.get("visible", True) or layer["role"] != "measurement":
            continue
        for mark in layer["marks"]:
            if mark["type"] != "point" or not visible_mark("point", {"marker_opacity": 1, **mark["style"]}):
                continue
            style = mark["style"]
            manual = style.get("marker_density") != "physical"
            radius = footprint(mark)
            if not isfinite(radius) or radius <= 0:
                raise ValueError("The native marker needs an exact positive physical footprint.")
            data = data_coordinates(ir["datasets"],layer)
            centers = tuple(paired_marker_centers(data,scales[layer["x_scale"]],scales[layer["y_scale"]],
                                                  plot_mm,stride=style.get("marker_thin_factor",1) if manual else 1))
            required = {i for i, c in enumerate(centers)
                        if i == 0 or i+1 == len(centers) or centers[i-1].run_index != c.run_index
                        or centers[i+1].run_index != c.run_index}
            selected = set(required)
            if mark["id"] in phases:
                # Fit each symbol to an observed vertex close to its arc-length target.
                # Use the nearest free neighbour when earlier curves occupy that vertex.
                start = 0
                while start < len(centers):
                    end, arc = start, [0.]
                    while end+1 < len(centers) and centers[end+1].run_index == centers[start].run_index:
                        c, d = centers[end], centers[end+1]
                        arc.append(arc[-1] + hypot(c.x_mm-d.x_mm, c.y_mm-d.y_mm))
                        end += 1
                    target = pitch * (0.45 + phases[mark["id"]])
                    while target < arc[-1]:
                        lo, hi = (bisect_left(arc, target + sign * pitch * 0.4) for sign in (-1,1))
                        for j in sorted(range(lo, hi), key=lambda t: abs(arc[t]-target)):
                            c = centers[start+j]
                            if min(arc[j], arc[-1]-arc[j]) < 2*radius*MARKER_SEPARATION_DIAMETERS:
                                continue
                            if all(hypot(c.x_mm-x, c.y_mm-y) >= BETWEEN_SERIES_SEPARATION_DIAMETERS*(radius+r)
                                   for x,y,r in prior):
                                selected.add(start+j)
                                break
                        target += pitch
                    start = end+1
                prior.extend((centers[i].x_mm, centers[i].y_mm, radius) for i in selected)
            else:
                selected = required = set(range(len(centers)))
            for i, center in enumerate(centers):
                yield _Candidate(MeasuredMarker(view["id"],layer["id"],mark["id"],center.index),
                                 (center.x_mm,center.y_mm),radius,i in required and not manual,manual,i in selected)


def marker_occurrence(ir: dict[str, Any], view: dict[str, Any], *,
                      footprint: Callable[[dict[str, Any]], float],
                      plot_mm: Sequence[float] | None = None) -> MarkerSelection:
    """Greedy stable selection inside one native plot rectangle.

    Exact co-locations share a glyph; distinct mandatory endpoints remain
    painted even if they collide, and their exception carries both original
    indices. Authored manual marks are never suppressed and are obstacles for
    adaptive fill. Uniquely selected marks stay at their saved measured point.
    """
    if plot_mm is None:
        plot_mm = next(panel["plot_mm"] for panel in ir["layout"]["panels"] if panel["view_id"] == view["id"])
    candidates = tuple(_candidates(ir,view,plot_mm,footprint))
    if not candidates:
        return MarkerSelection((),(),{"eligible":0,"painted":0,"represented":0})
    groups: dict[tuple[float,float], list[_Candidate]] = {}
    for item in candidates:
        if item.selected:
            groups.setdefault(item.xy,[]).append(item)

    fixed_seeds: list[tuple[MarkerGlyph,bool,bool]] = []
    seeds: list[tuple[MarkerGlyph,bool,bool]] = []
    fills: list[tuple[MarkerGlyph,bool,bool]] = []
    for (x,y), members in groups.items():
        fixed = [m for m in members if m.manual]
        adaptive = [m for m in members if not m.manual]
        priority = next((m for m in adaptive if m.landmark), adaptive[0] if adaptive else None)
        # The first manual center is the representative of any adaptive
        # alternatives; don't erase other physically painted manual marks.
        if fixed:
            all_references = tuple(m.reference for m in members) if adaptive else (fixed[0].reference,)
            fixed_seeds.append((MarkerGlyph(fixed[0].reference,all_references,x,y,fixed[0].radius,
                                     bool(priority and priority.landmark)),True,bool(adaptive)))
            fixed_seeds.extend((MarkerGlyph(m.reference,(m.reference,),x,y,m.radius,False),True,False) for m in fixed[1:])
        else:
            assert priority is not None
            row = (MarkerGlyph(priority.reference,tuple(m.reference for m in members),x,y,
                               priority.radius,priority.landmark),False,True)
            (seeds if priority.landmark else fills).append(row)

    # A spatial bin has the maximum possible pair clearance as its side;
    # only its immediate neighbors can block it. A finite-run endpoint isn't
    # sacrificed for a greedy optional marker placed earlier in the series.
    side = 2*max(MARKER_SEPARATION_DIAMETERS,BETWEEN_SERIES_SEPARATION_DIAMETERS)*max(m.radius for m in candidates)
    cells: dict[tuple[int,int],list[tuple[MarkerGlyph,bool]]] = {}
    glyphs: list[MarkerGlyph] = []
    collisions: list[dict[str, Any]] = []
    for glyph, manual, has_adaptive in (*fixed_seeds,*seeds,*fills):
        gx,gy = floor(glyph.x_mm/side),floor(glyph.y_mm/side)
        if has_adaptive or glyph.landmark:
            obstructed = []
            for bx in range(gx-1,gx+2):
                for by in range(gy-1,gy+2):
                    for other, other_manual in cells.get((bx,by)) or ():
                        distance = hypot(glyph.x_mm-other.x_mm,glyph.y_mm-other.y_mm)
                        if distance == 0 and manual and other_manual:
                            continue
                        # Crossings should not deprive a second trace of its markers.
                        same = glyph.representative.layer_id == other.representative.layer_id
                        pitch = MARKER_SEPARATION_DIAMETERS if same else BETWEEN_SERIES_SEPARATION_DIAMETERS
                        required = pitch*(glyph.radius_mm+other.radius_mm)
                        if distance < required:
                            obstructed.append((other,distance,required))
            if obstructed and not (glyph.landmark or manual):
                continue
            collisions.extend({"left":other.representative.reference(),"right":glyph.representative.reference(),
                               "distance_mm":distance,"required_mm":required}
                              for other,distance,required in obstructed)
        cells.setdefault((gx,gy),[]).append((glyph,manual))
        glyphs.append(glyph)
    # No physical-mode sorting changes native plot/legend order or original
    # point order; only the glyph set varies by occurrence.
    order = {item.reference:i for i,item in enumerate(candidates)}
    glyphs.sort(key=lambda g: order[g.representative])
    return MarkerSelection(tuple(glyphs),tuple(collisions),{"eligible":len(candidates),"painted":len(glyphs),
                          "represented":len({r for glyph in glyphs for r in glyph.observations})})
