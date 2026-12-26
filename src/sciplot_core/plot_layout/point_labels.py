"""Deterministic caption slots and stroke clearance in physical page millimetres."""

from math import hypot

from sciplot_core.foundation.rectangle_geometry import segment_box_distance
from .decorations import PT_MM
from .publication import _rectangle_gap

DIRECTIONS = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))
PEN = 0.5
RADIUS = PEN * PT_MM / 2
TEXT_GAP = 0.45
INK_GAP = 0.3


def box(rect):
    x, y, w, h = rect
    return [x, y, x + w, y + h]


def segment_gap(a, b, c, d):
    """Exact segment distance including crossings and zero-length obstacles."""

    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0.0
    return min(
        segment_box_distance(p, q, [*t, *t])
        for p, q, t in ((a, b, c), (a, b, d), (c, d, a), (c, d, b))
    )


def stroke_gap(leader, ink, lines):
    a, b = leader
    gaps = [segment_box_distance(a, b, [u, v, s, t]) - r for u, v, s, t, r in ink.obstacles.T]
    gaps.extend(segment_gap(a, b, (u, v), (s, t)) - r for u, v, s, t, r in ink.segments.T)
    gaps.extend(segment_gap(a, b, c, d) - r for c, d, r in lines)
    return min(gaps, default=1e6) - RADIUS


def clearance(rect, ink, boxes, lines, leader=None):
    """Ignore polygon interiors, never the boundary of a filled region."""
    edge, data = ink.gaps(rect)
    gap = min(edge, data)
    bbox = box(rect)
    for a, b, r in lines:
        gap = min(gap, segment_box_distance(a, b, bbox) - r)
    text = min((_rectangle_gap(rect, other) for other in boxes), default=1e6)
    if leader:
        gap = min(gap, stroke_gap(leader, ink, lines))
        for other in boxes:
            gap = min(gap, segment_box_distance(*leader, box(other)) - RADIUS)
    return gap, text


def slots(point):
    x, y = point["at"]
    w, h = point["size"]
    r = point["radius"]
    if offset := point.get("offset"):
        yield x + offset[0], y - offset[1], True
        return
    for distance in (0.8, 2.4, 3.2, 4.0, 4.8):
        if point["mode"] == "leader" and distance < 2:
            continue
        for dx, dy in DIRECTIONS:
            shift = (r + distance) / hypot(dx, dy)
            yield x + dx * (shift + w / 2), y + dy * (shift + h / 2), distance > 2


def candidates(point, ink, boxes, lines):
    x, y = point["at"]
    w, h = point["size"]
    for u, v, connect in slots(point):
        rect = [u - w / 2, v - h / 2, w, h]
        leader = None
        if connect:
            ex, ey = min(
                ((u + dx * w / 2, v + dy * h / 2) for dx, dy in DIRECTIONS[::2]),
                key=lambda p: hypot(p[0] - x, p[1] - y),
            )
            dist = hypot(ex - x, ey - y)
            if dist <= point["radius"] + 0.9:
                if point["mode"] == "leader":
                    continue
            else:
                dx, dy = (ex - x) / dist, (ey - y) / dist
                start = point["radius"] + 0.45
                leader = ((x + dx * start, y + dy * start), (ex - 0.45 * dx, ey - 0.45 * dy))
        gap, text = clearance(rect, ink, boxes, lines, leader)
        if gap >= INK_GAP and text >= TEXT_GAP:
            yield rect, leader


def solve(points, ink, boxes, lines):
    """Priority first, then stable source order. Backtrack only on exhausted slots."""
    ordered = sorted(points, key=lambda p: (not p["priority"], p["offset"] is None))
    chosen = []
    search = []
    attempts = 0
    while len(chosen) < len(ordered):
        p = ordered[len(chosen)]
        if len(search) == len(chosen):
            search.append(candidates(p, ink, boxes, lines))
        choice = next(search[-1], None)
        if choice:
            rect, leader = choice
            boxes.append(rect)
            if leader:
                lines.append((*leader, RADIUS))
            chosen.append((p, rect, leader))
        elif not chosen or attempts >= max(80, len(ordered) * 6):
            raise ValueError(
                f"No clear slot for {p['target']} row {p['row']} ({p['text']}). Move label_offsets or enlarge the frame."
            )
        else:
            search.pop()
            boxes.pop()
            if chosen.pop()[2]:
                lines.pop()
            attempts += 1
    return chosen


def rotated_gap(rotated, a, b, radius=0):
    """Express page segments in the measured label's own orthogonal frame."""
    from math import cos, sin
    from sciplot_core.foundation.rectangle_geometry import segment_box_distance

    x, y, w, h, angle = rotated
    c, s = cos(angle), sin(angle)

    def local(point):
        u, v = point[0] - x, point[1] - y
        return (u * c + v * s, v * c - u * s)

    return segment_box_distance(local(a), local(b), [-w / 2, -h / 2, w / 2, h / 2]) - radius


def rotated_box_gap(rotated, rect):
    from itertools import pairwise
    from sciplot_core.foundation.rectangle_geometry import point_box_distance

    left, top, right, bottom = box(rect)
    corners = ((left, top), (right, top), (right, bottom), (left, bottom), (left, top))
    return min(
        point_box_distance(rotated[:2], box(rect)),
        *(rotated_gap(rotated, p, q) for p, q in pairwise(corners)),
    )


def rotated_hit(rotated, part):
    """Test every stroke of an annotation obstacle in the label's local frame."""
    from itertools import pairwise

    paths = part.rings or (part.points,)
    for path in paths:
        points = path
        if part.kind == "polygon" or part.rings:
            points = (*points, points[0])
        if len(points) == 1:
            points = points * 2
        if any(rotated_gap(rotated, a, b, part.stroke_radius) <= 0 for a, b in pairwise(points)):
            return True
    return False
