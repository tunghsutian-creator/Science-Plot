"""Physical values stay in the source record. Project only observed vertices."""

from dataclasses import replace
from math import cos, sin, tau, isfinite

from sciplot_core.rendering_contract.quantities import canonical_unit, header
from .tables import number


def project(axes, values, role, policy=None):
    policy = policy or {}
    if not isinstance(axes, list) or not 3 <= len(axes) <= 8:
        raise ValueError("Declare 3–8 ordered performance axes.")
    seen, vertices, spokes = set(), [], []
    for i, (a, v) in enumerate(zip(axes, values, strict=True)):
        if set(a) != {"name", "unit", "scale_min", "scale_max", "direction"}:
            raise ValueError(
                "Each radar axis requires name, unit, scale_min, scale_max and direction."
            )
        name, unit, direction = a["name"], a["unit"], a["direction"]
        lo, hi = a["scale_min"], a["scale_max"]
        if (
            not all(isinstance(s, str) and s.strip() == s and s for s in (name, unit))
            or name in seen
        ):
            raise ValueError("Use distinct named performance axes with explicit units.")
        if (
            not all(type(x) in (int, float) and isfinite(x) for x in (lo, hi))
            or hi <= lo
            or direction not in ("higher_is_better", "lower_is_better")
        ):
            raise ValueError(f"{name}: invalid scale or direction.")
        seen.add(name)
        if direction == "lower_is_better":
            lo, hi = hi, lo
        spokes.append(dict(name=name, unit=unit, outer=hi))
        if v is None and policy.get("allow_missing", role == "reference"):
            continue
        if type(v) not in (int, float) or not min(lo, hi) <= v <= max(lo, hi):
            raise ValueError(
                f"{name}: missing or out of range {v}, expected [{min(lo, hi)}, {max(lo, hi)}]."
            )
        r = (v - lo) / (hi - lo)
        vertices.append([-r * sin(tau * i / len(axes)), r * cos(tau * i / len(axes))])
    if not vertices:
        raise ValueError("Each radar series needs at least one measured axis.")
    if len(vertices) != len(axes) and policy.get("connect",False):
        raise ValueError("Missing axes cannot form a closed polygon.")
    return vertices, spokes


def select_radar(table, sid, link, rows):
    if len(rows) != 1:
        raise ValueError(f"{sid}: expected one radar record.")
    n = rows[0]
    values, indices = [], []
    for a in link["axes"]:
        cols = [i for i, h in enumerate(table.headers) if header(h)[0] == a["name"]]
        if len(cols) != 1 or canonical_unit(
            header(table.headers[cols[0]])[1]
        ) != canonical_unit(a["unit"]):
            raise ValueError(f"Missing or inconsistent radar column/unit: {a['name']}.")
        col = cols[0]
        v = table.rows[n][col]
        indices.append(col)
        values.append(None if v in ("", None) else number(v, n, col))
    vertices, _ = project(link["axes"], values, link["role"], link.get("radar"))
    raw = [["radial_x (1)", "radial_y (1)"], *vertices]
    trace = dict(
        rows=[n],
        columns=dict(x=indices[0], y=indices[1]),
        start=n,
        end=n + 1,
        details=dict(radar_values=values, axis_columns=indices),
    )
    return dict(
        source=replace(table, rows=raw, selection=trace), x=0, y=1, unit_row=None
    )


def check(fig, src, layer, style, write):
    link = src["link"]
    vertices, spokes = project(link["axes"], src["radar_values"], link["role"], link.get("radar"))
    cols = fig["datasets"][src["dataset_id"]]["columns"]
    if (
        link["axes"] != fig["sources"][0]["link"]["axes"]
        or link["role"] != style.get("role", "sample")
        or link.get("radar") != style.get("radar")
        or vertices
        != [list(p) for p in zip(cols["x"]["values"], cols["y"]["values"], strict=True)]
    ):
        raise ValueError("Radar vertices must exactly match the physical source.")
    close = len(vertices) == len(spokes) and link.get("radar",{}).get("connect",link["role"] == "sample")
    if write:
        layer.update(spokes=spokes, closed=close)
    if layer.get("spokes") != spokes or layer["closed"] != close:
        raise ValueError("Inconsistent radar axis or polygon.")


def extent(axes, panel_size, contract):
    """Budget the vertical label stack, units and outer tick before the grid."""
    from textwrap import wrap
    from math import ceil
    from sciplot_core.rendering_contract import contract_value
    from sciplot_core.plot_layout.decorations import PT_MM

    em = contract_value("legend.font_size_pt", contract) * PT_MM
    half = 25 if panel_size == "120x55" else 17
    from sciplot_core.plot_layout.physical import template
    frame = template(contract)
    if frame and "radar_single_mm" in frame and panel_size == "60x55":
        return half / frame["radar_single_mm"][2]
    if frame and panel_size == "120x55":
        return half / frame["radar_mm"][2]

    def reserve(i):
        return (len(wrap(axes[i]["name"], 18)) + 2) * 1.2 * em + 1.1

    bottom = ceil(len(axes) / 2)
    radius = min(
        half - 1,
        27.5 - reserve(0),
        (27.5 - reserve(bottom)) / abs(cos(tau * bottom / len(axes))),
    )
    if radius <= 0:
        raise ValueError("Shorten the radar axis labels.")
    return half / radius
