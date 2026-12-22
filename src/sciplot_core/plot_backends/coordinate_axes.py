"""Guides below data in the same locked physical frame as the native marks."""

from math import cos, sin, tau
from sciplot_core.plot_grammar.coordinates import direction
from sciplot_core.plot_grammar.domain_values import linear_ticks
from .figure_marks import graph_path, number_unit, scale_name


def grid(ir, view, frame, graphs, label):
    x, y, w, h = frame
    plan = ir["composite"]
    style = view["axes"][0]["style"]

    def draw(points, *, outline=False):
        pts = list(points)
        if plan["coordinate"] == "polar":
            pts = [(2 * a - 1, 2 * b - 1) for a, b in pts]
        graphs.append(
            dict(
                type="line",
                path=graph_path(view["id"]) + f"/grid{len(graphs)}",
                role="axis_grid",
                settings={
                    "positioning": "axes",
                    "xAxis": scale_name(view["axes"][0]["scale_id"]),
                    "yAxis": scale_name(view["axes"][1]["scale_id"]),
                    "mode": "point-to-point",
                    "xPos": [a for a, _ in pts[:-1]],
                    "yPos": [b for _, b in pts[:-1]],
                    "xPos2": [a for a, _ in pts[1:]],
                    "yPos2": [b for _, b in pts[1:]],
                    "Line/width": number_unit(style["line_width_pt"] if outline else 0.32, "pt"),
                    "Line/color": style["color"] if outline else "#C9CBD0",
                },
            )
        )

    def pos(a, b, dx=0, dy=0):
        return [x + a * w + dx, y + (1 - b) * h + dy]

    if plan["coordinate"] == "ternary":
        vertices = [(0, 0), (1, 0), (0.5, 1)]
        draw(vertices + vertices[:1], outline=True)
        for i in range(3):
            a, b = vertices[i - 1], vertices[i]
            c = vertices[i - 2]
            dx, dy = [(-0.866, -0.5), (0, 1), (0.866, -0.5)][i]

            def at(p, q, t):
                return (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]))

            for n in range(1, 10):
                draw([at(a, b, n / 10), at(c, b, n / 10)])
            for n in range(0, 101, 20):
                pt = at(a, b, n / 100)
                label(f"tri-{i}-{n}", str(n), pos(*pt, dx * 3, dy * 3))
            label(
                f"title-{i}",
                plan["labels"][i],
                pos(*at(a, b, 0.5), dx * 7, dy * 7),
                angle=0 if plan.get("label_orientation") == "horizontal" else [-60, 0, 60][i],
                size=7,
            )
    else:
        radius = plan["radius"]
        if "radial_title" in plan:
            label("radius-title", plan["radial_title"], pos(0.5, 0, dy=6.5), size=7)
        for degree in range(0, 360, 45):
            t = direction(degree, plan["polar"])
            cs, sn = cos(t), sin(t)
            draw([(0.5, 0.5), (0.5 + 0.5 * cs, 0.5 + 0.5 * sn)])
            label(
                f"angle-{degree}",
                f"{degree}°",
                pos(0.5 + 0.5 * cs, 0.5 + 0.5 * sn, cs * 4.3, -sn * 3.1),
            )
        ticks = [v for v in linear_ticks([0, radius]) if 0 < v < radius] + [radius]
        points = [
            (a, b)
            for d in ir["datasets"].values()
            for a, b in zip(*(d["columns"][k]["values"] for k in "xy"), strict=True)
        ]

        # Choose a gap between spokes that clears the data trace at the tick positions.
        def positions(t):
            return [
                (
                    cos(t) * r * w / (2 * radius),
                    sin(t) * r * h / (2 * radius) + (1.7 if sin(t) > 0 else -1.7),
                )
                for r in ticks
            ]

        def clearance(pt):
            u, v = pt
            return min(
                ((a * w / 2 - u) / 2.1) ** 2 + ((b * h / 2 - v) / 1.4) ** 2 for a, b in points
            )

        options = (positions(direction(d + 22.5, plan["polar"])) for d in range(0, 360, 45))
        labels = max(options, key=lambda pts: sum(min(clearance(pt), 1) for pt in pts))
        for i, v in enumerate(ticks):
            r = v / radius / 2
            draw(
                ((0.5 + r * cos(tau * j / 120), 0.5 + r * sin(tau * j / 120)) for j in range(121)),
                outline=v == radius,
            )
            if clearance(labels[i]) >= 1 or v == radius:
                u, vv = labels[i]
                label(f"radial-{i}", f"{v:.3g}", pos(0.5, 0.5, u, -vv))
