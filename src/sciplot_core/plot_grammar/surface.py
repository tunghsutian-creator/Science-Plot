"""Display topology shared by the XYZ mesh, its isolines and measured point guides."""

from math import ceil, floor, log10
from .continuous import increasing, numeric
from .scalar_grids import grid_values


def levels(options, values):
    if type(options["enabled"]) is not bool:
        raise ValueError("Use a boolean floor_contour.enabled.")
    if not options["enabled"]:
        if "levels" in options:
            raise ValueError("Enable floor_contour to declare levels.")
        return []
    lo, hi = min(values), max(values)
    if lo == hi:
        raise ValueError("Floor isolines need a varying response.")
    if "levels" in options:
        chosen = increasing(options["levels"], "contour levels", count=0)
        if not lo < chosen[0] or not chosen[-1] < hi:
            raise ValueError("Place contour levels strictly inside the measured Z range.")
        return chosen
    # Search only multiples of a readable decimal step. Contours are guides,
    # never observations or new cells in the native grid.
    magnitude = floor(log10((hi - lo) / 8))
    for factor in (1, 2, 2.5, 5, 10, 1.25, 1.5, 1.75, 3, 3.5, 4, 4.5, 6, 7, 8, 9):
        step = factor * 10**magnitude
        start, stop = floor(lo / step) + 1, ceil(hi / step)
        candidates = [float(f"{k * step:.14g}") for k in range(start, stop)]
        chosen = sorted({v for v in candidates if lo < v < hi})
        if 6 <= len(chosen) <= 8:
            return chosen
    return [lo + (hi - lo) * k / 8 for k in range(1, 8)]


def field(coord, datasets):
    key = coord["surface_binding"]
    if key not in datasets:
        raise ValueError("Missing surface grid binding.")
    cols = datasets[key]["columns"]
    x, y, z = (cols[k]["values"] for k in "xyz")
    if not all(numeric(v) for channel in (x, y, z) for v in channel):
        raise ValueError("Use finite XYZ at every node of the rectangular grid.")
    axes = grid_values(cols)
    width = coord["mesh_width_pt"]
    if not numeric(width) or width < 0:
        raise ValueError("Use a nonnegative mesh_width_pt.")
    if coord["drop_lines"] == "surface":
        for name, data in datasets.items():
            if name == key:
                continue
            for d in "xy":
                values = data["columns"][d]["values"]
                bounds = axes[d + "_values"]
                if not all(numeric(v) and bounds[0] <= v <= bounds[-1] for v in values):
                    raise ValueError("Surface drops require samples within the bound grid.")
    return axes, levels(coord["floor_contour"], z)


def triangles(xs, ys, heights):
    """Same alternating measured diagonals as Veusz Mesh. No artificial centre nodes."""
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            a, b, c, d = (
                (xs[u], ys[v], heights[v][u])
                for u, v in ((i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1))
            )
            if (i + j) % 2:
                yield a, b, d
                yield a, d, c
            else:
                yield a, b, c
                yield b, d, c
