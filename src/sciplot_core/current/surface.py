"""Bind measured rectangular fields without reconstructing or filling grid nodes."""

from sciplot_core.rendering_contract.registry import ink
from sciplot_core.rendering_contract.quantities import canonical_unit, header, unit_suffix
from .prepare import only_keys
from .tables import number


def normalize_surface(view, bindings, contract=None):
    from .spatial import SOLID_OPTIONS

    coord = view["coordinate"]
    if (
        "surface_binding" not in coord
        or SOLID_OPTIONS & coord.keys()
        or coord.get("wall_projections")
    ):
        raise ValueError("Use one surface_3d and optional measured point overlays.")
    for layer in view["layers"]:
        raw = bindings[layer["binding_id"]]
        if [m["type"] for m in layer["marks"]] != ["point"] or set(
            layer.get("mappings", raw.get("columns"))
        ) - set("xyz"):
            raise ValueError(
                "Bind XYZ to a surface or its measured points. Z defines the color scale."
            )
    coord.setdefault("mesh_width_pt", ink(contract, "surface.mesh_width_pt", 0.35))
    floor = coord.setdefault("floor_contour", dict(enabled=False))
    if isinstance(floor, bool):
        floor = coord["floor_contour"] = dict(enabled=floor)
    only_keys(floor, {"enabled", "levels"})
    floor.setdefault("enabled", True)
    drop = coord.get("drop_lines", "none")
    if isinstance(drop, bool):
        drop = "floor" if drop else "none"
    if drop not in ("none", "floor", "surface") or (drop != "none" and len(view["layers"]) < 2):
        raise ValueError("Use floor or surface drop_lines for measured point layers.")
    coord["drop_lines"] = drop


def matrix_labels(raw, coord, mapping):
    if mapping or "unit_row" in raw or "sample_row" in raw:
        raise ValueError(
            "A matrix uses its header as X and first column as Y. Bind long tables separately."
        )
    labels = {} if raw["matrix"] is True else raw["matrix"]
    only_keys(labels, {d + "_label" for d in "xyz"})
    for d in "xyz":
        axis = coord.get("axes", {}).get(d, coord.get(d, {}))
        unit = canonical_unit(axis.get("unit", raw.get(d + "_unit", "")))
        name = axis.get("quantity", d.upper())
        labels.setdefault(d + "_label", axis.get("label", name + unit_suffix(unit)))
    raw["matrix"] = labels


def bind_matrix(table, key, raw):
    from .statistical_binding import source

    # Rows retain their worksheet numbers. Within each row Z is read in
    # original column order. No transposition or sorting of public observations.
    rows = list(range(1, len(table.rows)))
    positions = list(range(1, len(table.headers)))
    if min(len(rows), len(positions)) < 2:
        raise ValueError("A rectangular response matrix needs at least 2 by 2 values.")
    labels = raw["matrix"]
    cols = {}
    for d in "xyz":
        label = labels[d + "_label"]
        declared = canonical_unit(raw.get(d + "_unit", ""))
        unit = canonical_unit(header(label)[1] or declared)
        if declared and unit != declared:
            raise ValueError("Matrix labels and declared units must agree.")
        cols[d] = dict(label=label, unit=unit, values=[])
    xs = [number(table.rows[0][j], 0, j) for j in positions]
    for i in rows:
        y = number(table.rows[i][0], i, 0)
        cols["x"]["values"].extend(xs)
        cols["y"]["values"].extend([y] * len(xs))
        cols["z"]["values"].extend(number(table.rows[i][j], i, j) for j in positions)
    ids = dict(y=0, **{f"z{j}": j for j in positions})
    sample = raw.get("sample_id", raw.get("label", key))
    ds, src = source(
        table,
        ids,
        rows,
        key,
        cols,
        dict(sample_id=sample),
        header(cols["y"]["label"])[0],
        raw,
        None,
        None,
    )
    for prop in ("statistic_id", "statistic_role", "sample_id"):
        del src[prop]
    for prop in ("sample_id", "specimen_id"):
        if prop in raw:
            src[prop] = raw[prop]
    src.update(matrix_columns=positions, dictionaries={}, space="data")
    return ds, src
