"""Common linear scale for node volumes and both ends of each cubic ribbon."""

from collections import defaultdict
from itertools import pairwise
from math import fsum

from sciplot_core.plot_layout.decorations import text_width_mm


def _arrange(rank, volume, edges, weights):
    levels = [[] for _ in set(rank.values())]
    for name, stage in rank.items():
        levels[stage].append(name)
    links = []
    before = defaultdict(list)
    after = defaultdict(list)
    for i, (start, end) in enumerate(edges):
        link = [start]
        # Reserve a through port at skipped stages, so the ribbon never cuts through a node.
        for stage in range(rank[start] + 1, rank[end]):
            transit = (i, stage)
            volume[transit] = weights[i]
            levels[stage].append(transit)
            link.append(transit)
        link.append(end)
        links.append(link)
        for a, b in pairwise(link):
            before[b].append((a, i))
            after[a].append((b, i))

    # Stable weighted barycentric sweeps reduce crossings without changing table order.
    positions = {n: i for level in levels for i, n in enumerate(level)}
    for neighbors, stages in [(before, levels), (after, levels[::-1])] * 2:

        def center(n, neighbors=neighbors):
            incident = neighbors[n]
            if not incident:
                return positions[n]
            total = fsum(weights[i] for _, i in incident)
            return fsum(positions[other] * (weights[i] / total) for other, i in incident)

        for level in stages:
            level.sort(key=center)
            positions.update({n: i for i, n in enumerate(level)})
    return levels, links, positions, before, after


def _cubic(points, x, y):
    previous_x, previous_y = points[-1]
    offset = 0.58 * (x - previous_x)
    points.extend([(previous_x + offset, previous_y), (x - offset, y), (x, y)])


def draw_flow(canvas, raw, geometry, unit):
    rank, volume, edges = geometry
    weights = raw["y"]
    levels, links, positions, before, after = _arrange(rank, volume, edges, weights)
    left, top, width, height = canvas.frame
    info = canvas.info
    groups = raw.get("group", raw["x"])
    keys = {g: canvas.swatch(i) for i, g in enumerate(dict.fromkeys(groups))}
    colors = [keys[g] for g in groups]
    if "group" in raw:
        height = canvas.legend("group", keys)
    totals = [fsum(volume[n] for n in level) for level in levels]
    labels = {}
    for node, stage in rank.items():
        amount = volume[node]
        value = f"{amount:.5g}" + (f" {unit}" if unit else "")
        if info["node_labels"] == "percent":
            value = f"{amount / totals[stage]:.1%}"
        labels[node] = f"{node}  {value}"
    pad = max(text_width_mm(labels[n], 7) for n in (*levels[0], *levels[-1])) / 2 + 1
    spacing = (width - 2 * pad) / (len(levels) - 1)
    gap = 6
    scale = min(
        (height - gap * len(level)) / total for level, total in zip(levels, totals, strict=True)
    )
    if spacing <= 8 or scale <= 0:
        raise ValueError("Increase panel size for these flow stages and node labels.")
    half = 1.2
    ports = [{}, {}]
    rectangles = []
    for j, level in enumerate(levels):
        x = left + pad + j * spacing
        cursor = top + (height - totals[j] * scale - gap * len(level)) / 2
        for n in level:
            y = cursor + gap
            depth = volume[n] * scale
            for side, neighbors in enumerate([before, after]):
                running = y
                for _, i in sorted(neighbors[n], key=lambda p: (positions[p[0]], p[1])):
                    xpos = x + (half if side else -half) if n in rank else x
                    ports[side][i, n] = (xpos, running)
                    running += weights[i] * scale
            if n in rank:
                canvas.caption("flow-label", len(rectangles), labels[n], x, y - gap / 2, bold=True)
                related = {colors[i] for _, i in after[n] or before[n]}
                ink = next(iter(related)) if len(related) == 1 else "#485563"
                rectangles.append(
                    (
                        ink,
                        [
                            (x - half, y),
                            (x + half, y),
                            (x + half, y + depth),
                            (x - half, y + depth),
                        ],
                    )
                )
            cursor = y + depth
    for i, link in enumerate(links):
        depth = scale * weights[i]
        points = [ports[1][i, link[0]]]
        for n in link[1:]:
            _cubic(points, *ports[0][i, n])
        x, y = points[-1]
        _cubic(points, x, y + depth)
        for n in reversed(link[:-1]):
            x, y = ports[1][i, n]
            _cubic(points, x, y + depth)
        canvas.trace(
            "ribbon",
            i,
            points,
            ink=colors[i],
            fill=colors[i],
            opacity=info["fill_opacity"],
            cubic=True,
        )
    for i, (ink, box) in enumerate(rectangles):
        canvas.trace("node", i, box, ink=ink, fill=ink)
