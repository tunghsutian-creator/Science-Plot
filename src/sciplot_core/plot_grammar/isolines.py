"""Piecewise-linear contours. Trace common edges once, preserve holes and missing cells."""

from collections import defaultdict
from itertools import pairwise
from math import atan2, isfinite

from sciplot_core.policy.visual_identity import VIRIDIS
from sciplot_core.rendering_contract.quantities import canonical_unit, header, unit_suffix
from .domain_values import linear_ticks


def side(a, b, point):
    return (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])


def validate_mesh(faces):
    """A separating edge permits shared boundaries but rules out overlapping interior."""
    active = []
    for face in sorted(faces, key=lambda tri: min(p[0] for p in tri)):
        left = min(p[0] for p in face)
        active = [(x, other) for x, other in active if x > left]
        for _, other in active:
            if not any(
                all(side(a, b, p) <= 1e-14 for p in test)
                for tri, test in ((face, other), (other, face))
                for a, b in pairwise((*tri, tri[0]))
            ):
                raise ValueError("Overlapping mesh faces.")
        active.append((max(p[0] for p in face), face))
        yield face


def mesh(points, triangles):
    if len({p[:2] for p in points}) != len(points):
        raise ValueError("Field coordinates must be unique.")
    if triangles is not None:
        seen = set()
        faces = []
        for face in triangles:
            if (
                len(set(face)) != 3
                or len(face) != 3
                or any(type(i) is not int or i < 0 or i >= len(points) for i in face)
                or tuple(sorted(face)) in seen
            ):
                raise ValueError("Use distinct triangles of three zero-based point indices.")
            seen.add(tuple(sorted(face)))
            p, q, r = (points[i] for i in face)
            cross = side(p, q, r)
            if abs(cross) < 1e-14:
                raise ValueError("Degenerate triangular cell.")
            faces.append((p, q, r) if cross > 0 else (p, r, q))
        yield from validate_mesh(faces)
        return
    grid = {p[:2]: p for p in points}
    xs, ys = (sorted({p[k] for p in points}) for k in (0, 1))
    for x, u in pairwise(xs):
        for y, v in pairwise(ys):
            keys = [(x, y), (u, y), (u, v), (x, v)]
            if not all(key in grid for key in keys):
                continue
            corners = [grid[key] for key in keys]
            center = tuple(sum(col) / 4 for col in zip(*corners, strict=True))
            for a, b in pairwise(corners + [corners[0]]):
                yield a, b, center


def crossing(p, q, z):
    lo, hi = sorted((p, q), key=lambda p: p[2])
    if z == hi[2]:
        return hi[:2]
    t = (z - lo[2]) / (hi[2] - lo[2])
    return tuple(lo[k] + t * (hi[k] - lo[k]) for k in (0, 1))


def boundaries(faces, level):
    edges = {}
    lines = {}
    for face in faces:
        corners = []
        cut = []
        for a, b in pairwise((*face, face[0])):
            if a[2] >= level:
                corners.append(a[:2])
            if (a[2] >= level) != (b[2] >= level):
                pt = crossing(a, b, level)
                corners.append(pt)
                cut.append(pt)
        if len(set(corners)) < 3:
            continue
        if cut and cut[0] != cut[1]:
            lines[tuple(sorted(cut))] = None
        for a, b in pairwise(corners + [corners[0]]):
            if a == b:
                continue
            if (b, a) in edges:
                del edges[b, a]
            elif (a, b) in edges:
                raise ValueError("Overlapping mesh faces.")
            else:
                edges[a, b] = None
    return edges, lines


def trace(edges, closed):
    adjacency = defaultdict(dict)
    for a, b in edges:
        adjacency[a][b] = None
        if not closed:
            adjacency[b][a] = None
    starts = sorted(adjacency, key=lambda p: len(adjacency[p]))
    for first in starts:
        while adjacency[first]:
            chain = [first]
            while adjacency[chain[-1]]:
                prev = chain[-1]
                # Mesh centres carry the cell mean. At an exact saddle keep
                # the high side on the left and split touching components.
                choices = adjacency[prev]
                if len(choices) > 1 and len(chain) > 1:
                    origin = chain[-2]

                    def turn(point, origin=origin, prev=prev):
                        dx, dy = prev[0] - origin[0], prev[1] - origin[1]
                        return atan2(
                            side(origin, prev, point),
                            dx * (point[0] - prev[0]) + dy * (point[1] - prev[1]),
                        )

                    curr = max(choices, key=turn)
                else:
                    curr = next(iter(choices))
                del adjacency[prev][curr]
                if not closed:
                    del adjacency[curr][prev]
                chain.append(curr)
                if curr == first:
                    break
            if closed and chain[-1] != first:
                raise ValueError("Non-manifold contour boundary.")
            yield chain


def islands(rings):
    from .vertices import area, odd_even
    from .mark_geometry import _in_polygon

    shells = []
    holes = []
    for chain in rings:
        ring = tuple(chain[:-1])
        signed = area(ring)
        if signed > 0:
            shells.append((signed, [ring]))
        elif signed < 0:
            holes.append(ring)
        else:
            raise ValueError("Degenerate contour ring.")
    for hole in holes:
        candidates = [s for s in shells if _in_polygon(hole[0], s[1][0])]
        if not candidates:
            raise ValueError("Orphan contour hole.")
        min(candidates, key=lambda s: s[0])[1].append(hole)
    for _, group in shells:
        yield odd_even(group)


def _sample_color(stops, fraction):
    index = (len(stops) - 1) * fraction
    if len(stops) == 256:
        # Preserve the published, quantized Viridis bands on existing v4 panels.
        return stops[round(index)]
    low = min(int(index), len(stops) - 2)
    t = index - low
    a, b = stops[low : low + 2]
    channels = [
        round((1 - t) * int(a[i : i + 2], 16) + t * int(b[i : i + 2], 16)) for i in (1, 3, 5)
    ]
    return "#" + "".join(f"{v:02X}" for v in channels)


def field(cols, options):
    points = list(zip(*(cols[k]["values"] for k in "xyz"), strict=True))
    faces = list(mesh(points, options.get("triangles")))
    values = cols["z"]["values"]
    lo, hi = min(values), max(values)
    if not faces or lo == hi:
        raise ValueError("Contours require a varying scalar and at least one complete cell.")
    if "color_range" in options:
        bounds = options["color_range"]
        if not (
            isinstance(bounds, list)
            and len(bounds) == 2
            and all(type(x) in (int, float) and isfinite(x) for x in bounds)
            and bounds[0] <= lo < hi <= bounds[1]
        ):
            raise ValueError("color_range must enclose all scalar observations.")
        lo, hi = bounds
    levels = options.get("levels")
    if levels is None:
        levels = [t for t in linear_ticks([lo, hi]) if lo < t < hi]
    limits = [lo, *levels, hi]
    if not all(isfinite(a) and a < b for a, b in pairwise(limits)):
        raise ValueError("Contour levels must increase strictly inside the color range.")
    palette = options.get("field_palette")
    stops = VIRIDIS
    if palette:
        from sciplot_core.foundation.json_hashing import canonical_json_sha256

        stops = palette["colors"]
        if canonical_json_sha256(stops) != palette["sha256"]:
            raise ValueError("Contour palette binding mismatch.")
    colors = [_sample_color(stops, ((a + b) * 0.5 - lo) / (hi - lo)) for a, b in pairwise(limits)]
    fills, lines = [], []
    for z, color in zip(limits[:-1], colors, strict=True):
        edges, segments = boundaries(faces, z)
        fills.extend((ring, color) for ring in islands(trace(edges, True)))
        lines.extend(trace(segments, False))
    z = cols["z"]
    title = options.get("z_label", z["label"])
    unit = z.get("unit", "")
    given = header(title)[1]
    if given is not None and canonical_unit(given) != unit:
        raise ValueError("Colorbar unit must match the bound scalar column.")
    if given is None:
        title += unit_suffix(unit)
    return fills, lines, dict(limits=limits, colors=colors, title=title)


def contour_parts(ir, *, check=False):
    """Only data vertices enter the IR. Check each sealed part against the source mesh."""
    for view in ir["views"]:
        options = view.get("contour")
        key = None
        for layer in view["layers"]:
            parts = {}
            if options and options["binding_id"] == layer["binding_id"]:
                source = ir["datasets"][layer["dataset_id"]]["columns"]
                cols = {k: source[layer["mappings"][k]] for k in "xy"}
                fills, lines, key = field(dict(cols, z=source["z"]), options)
                key.update(view_id=view["id"])
                parts["line"] = [dict(points=list(map(list, line))) for line in lines]
                parts["polygon"] = [
                    dict(points=list(map(list, ring)), color=color)
                    for ring, color in reversed(fills)
                ]
            for mark in layer["marks"]:
                if (
                    "continuous" in view
                    and mark["type"] == "line"
                    and (
                        layer["mappings"].keys() & {"parameter", "color"} or "color_value" in layer
                    )
                ):
                    continue  # verified against the original sequence by vertices.color_parts
                expected = parts.get(mark["type"])
                if check and mark.get("parts") != expected:
                    raise ValueError("Contour projection differs from its source mesh.")
                if not check and expected is not None:
                    mark["parts"] = expected
        if options and key is None:
            raise ValueError("Contour binding must belong to this view.")
        if check and view.get("color_key") != key:
            raise ValueError("Color key differs from its scalar field.")
        if not check and key:
            view["color_key"] = key
