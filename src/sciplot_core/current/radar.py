"""Physical values stay in the source record. Project only observed vertices."""

from dataclasses import replace
from math import cos, sin, tau

from sciplot_core.rendering_contract.quantities import canonical_unit, header
from .tables import number


def validate_axes(coord, *, max_axes=32):
    from sciplot_core.plot_document.validation import validate_wire
    from sciplot_core.plot_grammar.schema import radar_schema
    from .contracts import compatible_unit

    validate_wire(coord, radar_schema(max_axes), code="radar_axes")
    if len({s["name"] for s in coord["axes"]}) != len(coord["axes"]):
        raise ValueError("Use distinct radar axis names.")
    for axis in coord["axes"]:
        if not compatible_unit(axis["name"], canonical_unit(axis["unit"])):
            raise ValueError(f"{axis['name']}: incompatible radar unit {axis['unit']!r}.")


def project(axes, values, role, policy=None):
    from sciplot_core.plot_grammar.coordinate_views import radar_radii

    policy = policy or {}
    radii = radar_radii(axes, values, allow_missing=policy.get("allow_missing", True))
    vertices, spokes = [], []
    for i, (axis, r) in enumerate(zip(axes, radii, strict=True)):
        outer = axis["scale_max" if axis["direction"] == "higher_is_better" else "scale_min"]
        spokes.append(dict(name=axis["name"], unit=axis["unit"], outer=outer))
        if r is not None:
            vertices.append([-r * sin(tau * i / len(axes)), r * cos(tau * i / len(axes))])
    if not vertices:
        raise ValueError("Each radar series needs at least one measured axis.")
    if len(vertices) != len(axes) and policy.get("connect", False):
        raise ValueError(f"Missing axes cannot form a closed {role} polygon.")
    return vertices, spokes


def select_radar(table, sid, link, rows):
    if len(rows) != 1:
        raise ValueError(f"{sid}: expected one radar record.")
    n = rows[0]
    values, indices = [], []
    for a in link["axes"]:
        cols = [i for i, h in enumerate(table.headers) if header(h)[0] == a["name"]]
        if len(cols) != 1 or canonical_unit(header(table.headers[cols[0]])[1]) != canonical_unit(
            a["unit"]
        ):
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
    return dict(source=replace(table, rows=raw, selection=trace), x=0, y=1, unit_row=None)


def check(fig, src, layer, style, write):
    link = src["link"]
    if src is fig["sources"][0] and not write:
        validate_axes(dict(kind="radar", axes=link["axes"]), max_axes=8)
    vertices, spokes = project(link["axes"], src["radar_values"], link["role"], link.get("radar"))
    cols = fig["datasets"][src["dataset_id"]]["columns"]
    if (
        link["axes"] != fig["sources"][0]["link"]["axes"]
        or link["role"] != style.get("role", "sample")
        or link.get("radar") != style.get("radar")
        or vertices != [list(p) for p in zip(cols["x"]["values"], cols["y"]["values"], strict=True)]
    ):
        raise ValueError("Radar vertices must exactly match the physical source.")
    close = len(vertices) == len(spokes) and link.get("radar", {}).get(
        "connect", link["role"] == "sample"
    )
    if write:
        layer.update(spokes=spokes, closed=close)
    if layer.get("spokes") != spokes or layer["closed"] != close:
        raise ValueError("Inconsistent radar axis or polygon.")


def extent(axes, panel_size, contract):
    """Budget the vertical label stack, units and outer tick before the grid."""
    from .panel import canvas_dimensions
    from sciplot_core.rendering_contract import contract_value

    width, height = canvas_dimensions(panel_size, contract)
    frame = contract_value("layout.frame", contract)
    wide = width >= 2 * contract_value("canvas.width_mm", contract)
    cx, cy, radius = frame["radar_mm" if wide else "radar_single_mm"]
    half = 25 if wide else 17
    if min(cx, width - cx, cy, height - cy) < half:
        raise ValueError(
            f"Insufficient panel.size for the radar labels and frame. "
            f"Need at least {cx + half:g} × {cy + half:g} mm, got {width:g} × {height:g} mm."
        )
    return half / radius
