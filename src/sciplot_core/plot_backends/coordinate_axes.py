"""Guides below data in the same locked physical frame as the native marks."""

from math import cos, sin, tau
from sciplot_core.plot_grammar.coordinates import direction
from sciplot_core.plot_grammar.domain_values import linear_ticks
from .figure_marks import graph_path, number_unit


def grid(ir, view, frame, graphs, label):
    x, y, w, h = frame
    plan = ir["composite"]
    style = view["axes"][0]["style"]

    def draw(points, *, outline=False):
        pts = list(points)
        graphs.append(
            dict(
                type="line",
                path=graph_path(view["id"]) + f"/grid{len(graphs)}",
                role="axis_grid",
                settings={
                    "positioning": "relative",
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
                angle=[-60, 0, 60][i],
                size=7,
            )
    else:
        radius = plan["radius"]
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
        for i, v in enumerate(ticks):
            r = v / radius / 2
            draw(
                ((0.5 + r * cos(tau * j / 120), 0.5 + r * sin(tau * j / 120)) for j in range(121)),
                outline=v == radius,
            )
            label(f"radial-{i}", f"{v:.3g}", pos(0.5 + r * cos(1.18), 0.5 + r * sin(1.18), 0, 1.25))
