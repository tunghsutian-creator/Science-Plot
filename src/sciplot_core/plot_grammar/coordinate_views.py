"""Local projections retain raw channels beside independently verifiable display columns."""

from math import pi, cos, sin, tau, radians
from itertools import pairwise
from .coordinates import triangular, direction


def positions(cols, coordinate, connected):
    kind = coordinate["kind"]
    x, y = (cols[d]["values"] for d in "xy")
    if kind == "ternary":
        if "c" not in cols or len({cols[k]["unit"] for k in ("x", "y", "c")}) != 1:
            raise ValueError("Ternary components must have identical units.")
        return [
            triangular(*p) if None not in p else (None, None)
            for p in zip(x, y, cols["c"]["values"], strict=True)
        ]
    if kind == "polar":
        rad = coordinate["unit"] == "rad"
        if cols["x"]["unit"] not in ("", "rad" if rad else "°"):
            raise ValueError("Declared angular units differ from the original measurements.")
        angles = [(v * 180 / pi if rad else v) if v is not None else None for v in x]
        limit = coordinate["radius"]
        if limit <= 0:
            raise ValueError("The polar radius must be positive.")
        if any(r is not None and not 0 <= r <= limit for r in y):
            raise ValueError("Radii must lie in the declared radial domain.")
        for i, (a, b) in enumerate(pairwise(angles)):
            if connected and None not in (a, b, y[i], y[i + 1]) and abs(b - a) > 180:
                if coordinate.get("wrap") != ("positive" if b < a else "negative"):
                    raise ValueError(
                        "Declare the polar wrap direction or break the path at the seam."
                    )
        return [
            (None, None)
            if a is None or r is None
            else (
                r * cos(direction(a, coordinate)) / limit,
                r * sin(direction(a, coordinate)) / limit,
            )
            for a, r in zip(angles, y, strict=True)
        ]
    axes = coordinate["axes"]
    if x != list(range(1, len(axes) + 1)) or len({s["name"] for s in axes}) != len(axes):
        raise ValueError("Bind the ordered radar spokes as 1..N with unique names.")
    pts = []
    for i, (axis, v) in enumerate(zip(axes, y, strict=True)):
        lo, hi = axis["scale_min"], axis["scale_max"]
        if (
            hi <= lo
            or v is not None
            and not lo <= v <= hi
            or cols["y"]["unit"]
            and axis["unit"] != cols["y"]["unit"]
        ):
            raise ValueError("Radar measurement outside its declared range or unit.")
        if v is None:
            pts.append((None, None))
            continue
        r = (v - lo) / (hi - lo)
        if axis["direction"] == "lower_is_better":
            r = 1 - r
        theta = radians(coordinate.get("origin_deg", 90)) + tau * i / len(axes)
        pts.append((r * cos(theta), r * sin(theta)))
    return pts


def project_views(spec, data, *, check=False):
    shared = {}
    for view in spec["views"]:
        if not (coord := view.get("coordinate")):
            continue
        if coord["kind"] == "cartesian_3d":
            from .spatial import projection

            for layer, vertices in projection(view, data):
                cols = data[layer["dataset_id"]]["columns"]
                for i, d in enumerate("xy"):
                    name = f"{view['id']}:{d}"
                    col = dict(
                        unit=cols[d]["unit"],
                        label="Projected " + d,
                        values=[p[i] if not i else -p[i] for p in vertices],
                    )
                    if check:
                        if layer["mappings"][d] != name or cols.get(name) != col:
                            raise ValueError("3D projection differs from the frozen XYZ data.")
                    else:
                        layer["mappings"][d] = name
                        cols[name] = col
            continue
        sectors = None
        if "radial_scaling" in coord:
            from .sectors import partition, positions as tips

            sectors = partition(view, data)
        for layer in view["layers"]:
            cols = data[layer["dataset_id"]]["columns"]
            if scale_id := coord.get("scale_id"):
                # Share the scientific scale, never normalised display coordinates.
                signature = {
                    k: v
                    for k, v in coord.items()
                    if k not in ("scale_id", "wrap", "label_orientation")
                }
                signature.setdefault("origin_deg", 90 if coord["kind"] == "radar" else 0)
                signature.setdefault("clockwise", False)
                signature["channels"] = [
                    (layer["mapping_semantics"][d], cols[d]["unit"]) for d in "xy"
                ]
                if shared.setdefault(scale_id, signature) != signature:
                    raise ValueError(
                        "Shared coordinate scales require identical components, units, orientation and bounds."
                    )
            vertices = (
                list(tips(sectors[layer["dataset_id"]], coord))
                if sectors
                else positions(
                    cols, coord, any(m["type"] in ("line", "polygon") for m in layer["marks"])
                )
            )
            for i, d in enumerate("xy"):
                name = f"{view['id']}:{d}"
                col = dict(
                    unit=cols[d]["unit"], label="Projected " + d, values=[pt[i] for pt in vertices]
                )
                if check:
                    if layer["mappings"][d] != name or cols.get(name) != col:
                        raise ValueError("Coordinate projection differs from the bound source.")
                else:
                    layer["mappings"][d] = name
                    cols[name] = col
