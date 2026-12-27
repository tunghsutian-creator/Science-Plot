"""Group original rows into oriented free paths, with stable source ordering."""

from itertools import pairwise
from math import dist, fsum
from .isolines import side


def groups(data):
    rings = {}
    n = len(data["x"])
    if data.keys() & {"cycle_id", "branch_id"}:
        # A return to a previous branch starts a fresh run. Never bridge rows
        # across a cycle boundary or sort a reversing path by abscissa.
        from itertools import groupby

        ids = [data[k] for k in ("cycle_id", "branch_id") if k in data]
        for index, (_, run) in enumerate(groupby(range(n), lambda i: tuple(col[i] for col in ids))):
            rows = list(run)
            if len(rows) < 2 or any(data[k][j] is None for k in "xy" for j in rows):
                raise ValueError("Each trajectory branch needs at least two complete rows.")
            yield index, {0: rows}
        return
    for i, (g, r) in enumerate(
        zip(data.get("group_id", [0] * n), data.get("ring_id", [0] * n), strict=True)
    ):
        if g is None or r is None:
            raise ValueError("Missing group or ring identity.")
        rings.setdefault(g, {}).setdefault(r, []).append(i)
    for g, children in rings.items():
        for indices in children.values():
            if "order" in data:
                order = data["order"]
                keys = {order[i] for i in indices}
                if None in keys or len(keys) != len(indices):
                    raise ValueError("Unique order keys required per ring.")
                indices.sort(key=order.__getitem__)
        yield g, children


def intersects(a, b, c, d):
    return (
        all(
            max(a[i], b[i]) >= min(c[i], d[i]) and max(c[i], d[i]) >= min(a[i], b[i])
            for i in (0, 1)
        )
        and side(a, b, c) * side(a, b, d) <= 0
        and side(c, d, a) * side(c, d, b) <= 0
    )


def area(ring):
    return fsum(side(ring[0], a, b) for a, b in pairwise(ring)) if ring else 0


def validate(rings):
    """First ring is the exterior. Islands have their own group. No touching holes."""
    from .mark_geometry import _in_polygon

    rings.sort(key=lambda ring: -abs(area(ring)))
    edges = []
    for j, ring in enumerate(rings):
        if (
            len(set(ring)) != len(ring)
            or len(ring) < 3
            or not fsum(side(ring[0], a, b) for a, b in pairwise(ring))
        ):
            raise ValueError("A polygon needs distinct vertices and nonzero area.")
        if j and (
            not _in_polygon(ring[0], rings[0])
            or any(_in_polygon(ring[0], hole) or _in_polygon(hole[0], ring) for hole in rings[1:j])
        ):
            raise ValueError("A hole must lie inside its exterior without nested holes.")
        for i, (a, b) in enumerate(pairwise((*ring, ring[0]))):
            edges.append((min(a[0], b[0]), max(a[0], b[0]), j, i, a, b))
    active = []
    for x, right, j, i, a, b in sorted(edges):
        active = [e for e in active if e[0] >= x]
        for _, k, t, c, d in active:
            if k == j and abs(i - t) in (1, len(rings[j]) - 1):
                u, v, w = (a, b, d) if b == c else (c, d, b)
                if not side(u, v, w) and sum((u[q] - v[q]) * (w[q] - v[q]) for q in (0, 1)) > 0:
                    raise ValueError("Overlapping adjacent edges.")
            elif intersects(a, b, c, d):
                raise ValueError("Polygon edges cross or touch.")
        active.append((right, j, i, a, b))


def paths(data, polygon):
    for g, group in groups(data):
        rings = []
        for rows in group.values():
            ring = tuple((data["x"][i], data["y"][i]) for i in rows)
            if polygon:
                if any(None in p for p in ring):
                    raise ValueError("Missing polygon vertex.")
                if ring[0] == ring[-1]:
                    ring = ring[:-1]
            rings.append(ring)
        if polygon:
            validate(rings)
        yield g, rings


def odd_even(rings):
    """Retrace every bridge in reverse. Never stroke a bridge."""
    outer, *holes = rings
    if not holes:
        return outer
    return (*outer, outer[0], *(p for hole in holes for p in (*hole, hole[0], outer[0])))


def arrows(a, b, mark, scales, size):
    from .mark_geometry import fraction

    def mm(p):
        return tuple(fraction(v, s) * w for v, s, w in zip(p, scales, size, strict=True))

    def inverse(v, s, w):
        t = v / w
        if s["direction"] == "descending":
            t = 1 - t
        lo, hi = s["domain"]
        return lo * (hi / lo) ** t if s["transform"] == "log" else lo + t * (hi - lo)

    arrow = mark.get("arrow", "none")
    if arrow == "none" or mark.get("paired") and a == b:
        return
    length, width = mark.get("head_length_mm", 1.8), mark.get("head_width_mm", 1.2)
    n = dist(mm(a), mm(b))
    if n <= length * (2 if arrow == "both" else 1):
        raise ValueError("Arrow heads do not fit the physical segment.")
    for end, tip, tail in (("start", a, b), ("end", b, a)):
        if arrow in (end, "both"):
            x, y = mm(tip)
            u, v = mm(tail)
            dx, dy = (u - x) / n, (v - y) / n
            wings = []
            for d in (-width / 2, width / 2):
                coords = x + length * dx - d * dy, y + length * dy + d * dx
                wings.append(
                    tuple(inverse(z, s, w) for z, s, w in zip(coords, scales, size, strict=True))
                )
            yield (tip, *wings)


def part_keys(data, mark):
    """Group and ring codes in native part order. The project holds the codebooks."""
    kind = mark["type"]
    if kind == "segment":
        count = {"none": 1, "start": 2, "end": 2, "both": 3}[mark.get("arrow", "none")]
        for group_id in data["group_id"]:
            yield from [(group_id, None)] * count
        return
    rings = list(groups(data))
    if kind == "polygon":
        for g, _ in rings:
            yield (g, None)
        if "ring_id" in data and mark["style"]["border_width_pt"]:
            for g, parts in rings:

                def magnitude(indices):
                    return abs(area([(data["x"][i], data["y"][i]) for i in indices]))

                for key, _ in sorted(parts.items(), key=lambda item: -magnitude(item[1])):
                    yield g, key
    elif kind == "line":
        from .mark_geometry import _runs

        for g, parts in rings:
            for ring, rows in parts.items():
                for run in _runs((data["x"][i], data["y"][i]) for i in rows):
                    if len(run) > 1:
                        yield g, ring if "ring_id" in data else None


def color_parts(ir, *, check=False):
    """Seal only display paths. A trajectory samples each interval at its midpoint."""
    from .continuous import color
    from .mark_geometry import data_coordinates

    for view in ir["views"]:
        if "continuous" not in view or view.get("coordinate", {}).get("kind") == "cartesian_3d":
            continue
        scale = view["continuous"]
        for layer in view["layers"]:
            if "color_value" not in layer and not layer["mappings"].keys() & {"color", "parameter"}:
                continue
            for mark in layer["marks"]:
                if mark["type"] != "line":
                    continue
                data = data_coordinates(ir["datasets"], layer)
                parts = []
                for _, group in groups(data):
                    for rows in group.values():
                        path = [[data["x"][i], data["y"][i]] for i in rows]
                        if len(path) < 2 or any(None in p for p in path):
                            raise ValueError(
                                "Each colored line requires two or more complete points."
                            )
                        if "color" in data:
                            for i, (a, b) in enumerate(pairwise(path)):
                                v, w = (data["color"][rows[j]] for j in (i, i + 1))
                                parts.append(dict(points=[a, b], color=color(scale, v / 2 + w / 2)))
                        else:
                            value = (
                                layer["color_value"]
                                if "color_value" in layer
                                else data["parameter"][rows[0]]
                            )
                            parts.append(dict(points=path, color=color(scale, value)))
                if check:
                    if mark.get("parts") != parts:
                        raise ValueError(
                            "Colored path differs from the measured parameter sequence."
                        )
                else:
                    mark["parts"] = parts
