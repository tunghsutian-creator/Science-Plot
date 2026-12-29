"""Native Veusz surface with measured nodes instead of extrapolated pixel edges."""

from bisect import bisect_right
from itertools import pairwise
import json

import numpy as np
from veusz import setting
from veusz.widgets.surface3d import Surface3D

from sciplot_core.plot_grammar.continuous import color
from sciplot_core.plot_grammar.isolines import boundaries, crossing
from sciplot_core.plot_grammar.surface import triangles
from .spatial import Primitives


def logical(axes, grid):
    return tuple(
        axis.dataToLogicalCoords(data)
        for axis, data in zip(axes, (grid.xcent, grid.ycent, grid.data), strict=True)
    )


def floor(axis):
    return 0 if axis.settings.min < axis.settings.max else 1


def drops(pens, points, values, axes, grid, mode):
    end = points.copy()
    if mode == "floor":
        end[:, 2] = floor(axes[2])
    else:
        # Intersect the vertical guide with the displayed triangle only.
        # No predicted response is generated, saved, or exported.
        xs, ys, zs = logical(axes, grid)
        for k, (p, x, y) in enumerate(zip(points, values["x"], values["y"], strict=True)):
            i = min(bisect_right(grid.xcent, x) - 1, len(xs) - 2)
            j = min(bisect_right(grid.ycent, y) - 1, len(ys) - 2)
            u = (p[0] - xs[i]) / (xs[i + 1] - xs[i])
            v = (p[1] - ys[j]) / (ys[j + 1] - ys[j])
            a, b = zs[j, i : i + 2]
            c, d = zs[j + 1, i : i + 2]
            if (i + j) % 2:
                h = a + (b - a) * u + (d - b) * v if u >= v else a + (d - c) * u + (c - a) * v
            else:
                h = (
                    a + (b - a) * u + (c - a) * v
                    if u + v <= 1
                    else d + (c - d) * (1 - u) + (b - d) * (1 - v)
                )
            end[k, 2] = h
    pens.lines(points, end, "#485363", pens.spec.get("guide_width_pt", 0.42), "drop-" + mode, True)


def split_polygon(face, plane):
    lower, upper = [], []
    a = face[-1]
    for b in face:
        if (a[2] < plane) != (b[2] < plane):
            point = (*crossing(a, b, plane), plane)
            lower.append(point)
            upper.append(point)
        (lower if b[2] < plane else upper).append(b)
        a = b
    return tuple(dict.fromkeys(lower)), tuple(dict.fromkeys(upper))


def paint_faces(pens, faces, axis, grid):
    # Subdivide only the paint on each planar triangle, analogous to a vector
    # ramp. All fragments stay exactly coplanar with the measured vertices.
    field = pens.spec["field"]
    lo, hi = grid.data.min(), grid.data.max()
    spacing = np.geomspace if field.get("color_scale") == "log" else np.linspace
    steps = spacing(lo, hi, 65) if hi != lo else np.array([lo])
    stops = sorted(zip(axis.dataToLogicalCoords(steps), steps, strict=True))
    planes = [(a[0] + b[0]) / 2 for a, b in pairwise(stops)]
    inks = [color(field, v) for _, v in stops]

    def fill(polygon, index):
        for b, c in pairwise(polygon[1:]):
            pens.triangle(polygon[0], b, c, inks[index], "surface")

    for triangle in faces:
        face = triangle
        heights = [p[2] for p in face]
        start = bisect_right(planes, min(heights))
        stop = bisect_right(planes, max(heights))
        for i in range(start, stop):
            lower, face = split_polygon(face, planes[i])
            fill(lower, i)
        fill(face, stop)


class MeasuredSurface(Surface3D):
    """Use Surface3D's native dataset, axes, clipping and scene registration."""

    @classmethod
    def addSettings(cls, s):
        super().addSettings(s)
        s.add(setting.Str("geometry", ""))

    def drawSurface(self, painter, container, axes, dataset):
        if not self.settings.geometry:
            return super().drawSurface(painter, container, axes, dataset)
        spec = json.loads(self.settings.geometry)
        pens = Primitives(container, spec, getattr(self.document, "_sciplot_svg_inks", None))
        xs, ys, zs = logical(axes, dataset)
        faces = list(triangles(xs, ys, zs))
        paint_faces(pens, faces, axes[2], dataset)
        style = self.settings.Line
        if not style.hide:
            x, y = np.meshgrid(xs, ys)
            points = np.stack((x, y, zs), axis=2)
            for data in (points, points.transpose(1, 0, 2)):
                pens.lines(
                    data[:-1],
                    data[1:],
                    style.color,
                    style.width / spec["factor"],
                    "mesh",
                    opacity=1 - style.transparency / 100,
                )
        low = floor(axes[2])
        for value in spec["levels"]:
            level = axes[2].dataToLogicalCoords(np.array([value]))[0]
            _, segments = boundaries(faces, level)
            if segments:
                start, end = zip(*segments, strict=True)
                pens.lines(
                    [(*a, low) for a in start],
                    [(*b, low) for b in end],
                    color(spec["field"], value),
                    spec.get("guide_width_pt", 0.57),
                    "floor-contour:" + str(value),
                )
