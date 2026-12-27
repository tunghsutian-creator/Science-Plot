"""Check the complete matrix before applying any triangular display mask."""

from .continuous import numeric


def cells(info, columns):
    variables = info["variables"]
    n = len(variables)
    if n < 2 or len(set(variables)) != n or not all(v.strip() for v in variables):
        raise ValueError("Use at least two distinct matrix variables.")
    if not {"x", "y", "color"} <= columns.keys() or any(
        len(c["values"]) != n * n for c in columns.values()
    ):
        raise ValueError("Supply exactly one matrix value per row and column pair.")
    slots = {}
    for index, (x, y) in enumerate(
        zip(columns["x"]["values"], columns["y"]["values"], strict=True)
    ):
        if any(not numeric(v) or v != int(v) or not 1 <= v <= n for v in (x, y)):
            raise ValueError("Invalid matrix coordinate.")
        pair = (int(y) - 1, int(x) - 1)
        if pair in slots:
            raise ValueError("Duplicate matrix cell.")
        slots[pair] = index
    if "cell_size" in columns and any(
        not numeric(v) or v < 0 for v in columns["cell_size"]["values"]
    ):
        raise ValueError("The matrix size channel requires nonnegative values.")
    if (
        ("cell_text" in columns) != ("cell_text" in info)
        or "cell_text" in columns
        and any(
            type(v) is not int or not 0 <= v < len(info["cell_text"])
            for v in columns["cell_text"]["values"]
        )
    ):
        raise ValueError("Invalid matrix text mapping.")
    return slots


def validate(view, datasets, scales=None):
    if len(view["layers"]) != 1 or "continuous" not in view or view.get("aspect") != "equal":
        raise ValueError("A matrix requires one square continuous view.")
    layer = view["layers"][0]
    if layer["mappings"] != {"x": "x", "y": "y", "color": "color"} or [
        m["type"] for m in layer["marks"]
    ] != ["point"]:
        raise ValueError("Unexpected matrix mapping.")
    if scales is not None:
        n = len(view["matrix_plot"]["variables"])
        for dim, direction in (("x", "ascending"), ("y", "descending")):
            scale = scales[layer[dim + "_scale"]]
            if (
                scale["direction"] != direction
                or scale["domain"] != [0.5, n + 0.5]
                or scale["transform"] != "linear"
            ):
                raise ValueError("Use the complete matrix in its declared variable order.")
    return cells(view["matrix_plot"], datasets[layer["dataset_id"]]["columns"])
