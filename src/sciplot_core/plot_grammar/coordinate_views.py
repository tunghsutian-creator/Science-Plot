"""Local projections retain raw channels beside independently verifiable display columns."""

from math import pi, cos, sin, tau, radians
from itertools import pairwise
from .coordinates import triangular, direction


def radar_radii(axes, values, *, unit=None, allow_missing=True):
    """Project each physical scale independently, retaining empty spoke slots."""
    from sciplot_core.rendering_contract.quantities import canonical_unit

    for axis, v in zip(axes, values, strict=True):
        lo, hi = axis["scale_min"], axis["scale_max"]
        if unit is not None and canonical_unit(axis["unit"]) != unit:
            raise ValueError(f"{axis['name']}: radar unit differs from the value column.")
        if hi <= lo or not (
            v is None and allow_missing or type(v) in (int, float) and lo <= v <= hi
        ):
            raise ValueError(f"{axis['name']}: missing or out of range {v}, expected [{lo}, {hi}].")
        if axis["direction"] == "lower_is_better":
            lo, hi = hi, lo
        yield None if v is None else (v - lo) / (hi - lo)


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
    from sciplot_core.rendering_contract.quantities import header

    axes = coordinate["axes"]
    if any(v not in range(1, len(axes) + 1) for v in x) or any(a >= b for a, b in pairwise(x)):
        raise ValueError("Bind increasing integer radar spokes from 1..N. Gaps are allowed.")
    if connected and (len(x) != len(axes) or None in y):
        raise ValueError("Only complete radar series can be connected.")
    selected = [axes[int(v) - 1] for v in x]
    column = cols["y"]
    unit = column["unit"] or ("" if header(column["label"])[1] else None)
    pts = []
    for spoke, r in zip(x, radar_radii(selected, y, unit=unit), strict=True):
        theta = radians(coordinate.get("origin_deg", 90)) + tau * (spoke - 1) / len(axes)
        pts.append((None, None) if r is None else (r * cos(theta), r * sin(theta)))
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
