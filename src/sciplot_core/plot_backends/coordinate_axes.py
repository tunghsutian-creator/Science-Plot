"""Guides below data in the same locked physical frame as the native marks."""

from functools import partial
from math import cos, sin, tau
from sciplot_core.plot_grammar.coordinates import direction
from sciplot_core.plot_grammar.domain_values import linear_ticks
from .figure_marks import graph_path, number_unit, scale_name


def grid(ir, view, frame, graphs, label):
    x, y, w, h = frame
    opt = view.get("coordinate")
    plan = dict(opt, coordinate=opt["kind"], polar=opt) if opt else ir["composite"]
    if opt and opt["kind"] == "polar":
        plan["radial_title"] = view["axes"][1]["label"]
    style = view["axes"][0]["style"]
    label = partial(label, size=style["font_size_pt"])

    def draw(points, *, outline=False):
        pts = list(points)
        if plan["coordinate"] in ("radar", "polar"):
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

    if plan["coordinate"] == "radar":
        from math import radians

        axes = plan["axes"]
        rays = [radians(plan.get("origin_deg", 90)) + tau * i / len(axes) for i in range(len(axes))]
        for j in range(1, 6):
            draw(
                [(0.5 + 0.1 * j * cos(t), 0.5 + 0.1 * j * sin(t)) for t in rays + rays[:1]],
                outline=j == 5,
            )
        for i, (axis, t) in enumerate(zip(axes, rays, strict=True)):
            a, b = 0.5 + 0.5 * cos(t), 0.5 + 0.5 * sin(t)
            draw([(0.5, 0.5), (a, b)])
            outer = axis["scale_max" if axis["direction"] == "higher_is_better" else "scale_min"]
            label(
                f"spoke{i}",
                f"{axis['name']} {outer:g} {axis['unit']}",
                pos(a, b, 2.5 * cos(t), -4 * sin(t)),
                align="left" if cos(t) > 0.2 else "right" if cos(t) < -0.2 else "center",
            )
    elif plan["coordinate"] == "ternary":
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
            )
    else:
        radius = plan["radius"]
        if "radial_title" in plan:
            label("radius-title", plan["radial_title"], pos(0.5, 0, dy=6.5))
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
            for layer in view["layers"]
            for a, b in zip(
                *(
                    ir["datasets"][layer["dataset_id"]]["columns"][layer["mappings"][k]]["values"]
                    for k in "xy"
                ),
                strict=True,
            )
            if a is not None and b is not None
        ]

        # Choose a gap between spokes that clears the data trace at the tick positions.
        def positions(t):
            return [
                (
                    cos(t) * (r * w / (2 * radius) + 1.7),
                    sin(t) * (r * h / (2 * radius) + 1.7),
                )
                for r in ticks
            ]

        def clearance(pt):
            u, v = pt
            return min(
                ((a * w / 2 - u) / 2.1) ** 2 + ((b * h / 2 - v) / 1.4) ** 2 for a, b in points
            )

        # Try the bisectors first, then nearby angles. Prefer a single
        # direction that clears every radial label at the physical font size.
        options = (
            positions(direction(d + angle, plan["polar"]))
            for angle in (22.5, 17.5, 27.5)
            for d in range(0, 360, 45)
        )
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
