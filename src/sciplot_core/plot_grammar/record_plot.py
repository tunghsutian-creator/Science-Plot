"""Replay validation of the physical scales and measured edges before any layout."""

from collections import defaultdict
from graphlib import TopologicalSorter, CycleError
from math import isfinite
from decimal import Decimal

from .continuous import extent, increasing, numeric


def _order(edges):
    sorter = TopologicalSorter()
    for a, b in edges:
        sorter.add(b, a)
    try:
        return list(sorter.static_order())
    except CycleError as exc:
        raise ValueError(f"Flows require a DAG, found cycle {exc.args[1]}.") from exc


def _flow(info, raw):
    weights = raw["y"]
    if not all(numeric(v) and v > 0 for v in weights):
        raise ValueError("Supply finite, strictly positive flow values.")
    edges = list(zip(raw["x"], raw["target"], strict=True))
    order = _order(edges)
    incoming = defaultdict(list)
    outgoing = defaultdict(list)
    for i, (start, end) in enumerate(edges):
        incoming[end].append(i)
        outgoing[start].append(i)
    rank = {}
    if "stage_from" in raw:
        stages = {}
        step_edges = list(zip(raw["stage_from"], raw["stage_to"], strict=True))
        for nodes, steps in zip(edges, step_edges, strict=True):
            for node, stage in zip(nodes, steps, strict=True):
                if stages.setdefault(node, stage) != stage:
                    raise ValueError(f"Conflicting stage for node {node}.")
        levels = _order(step_edges)
        try:
            numbers = {s: float(s) for s in levels}
        except ValueError:
            numbers = {}
        if numbers and all(map(isfinite, numbers.values())):
            levels.sort(key=numbers.get)
            if any(numbers[a] >= numbers[b] for a, b in step_edges):
                raise ValueError("Flow stages must move forward.")
        rank = {node: levels.index(stage) for node, stage in stages.items()}
    else:
        for node in order:
            rank[node] = max((rank[edges[i][0]] + 1 for i in incoming[node]), default=0)
    if not 2 <= len(set(rank.values())) <= 5:
        raise ValueError("Use 2 to 5 topological stages.")
    # Sum the recorded decimal magnitudes to keep both inclusive tolerance boundaries exact.
    amounts = [Decimal(str(w)) for w in weights]
    volume = {}
    for node in order:
        a, b = (
            sum((amounts[i] for i in ports[node]), Decimal(0)) for ports in (incoming, outgoing)
        )
        volume[node] = float(max(a, b))
        if not isfinite(volume[node]):
            raise ValueError(f"Non-finite aggregate at node {node}.")
        diff = a - b
        if (
            a
            and b
            and not info["allow_unbalanced_nodes"]
            and abs(diff) > max(Decimal("1e-6"), Decimal("1e-4") * a)
        ):
            raise ValueError(
                f"Unbalanced flow at {node}: in − out = {diff:.12g} (in {a:.12g}, out {b:.12g})."
            )
    return rank, volume, edges


def _parallel(info, raw):
    samples = raw["x"]
    if len(set(samples)) != len(samples):
        raise ValueError("Use a distinct sample ID on each row.")
    if set(info["highlight_samples"]) - set(samples):
        raise ValueError("Unknown highlight_samples in this table.")
    axes = info["axes"]
    if not 4 <= len(axes) <= 12 or len({a["column"] for a in axes}) != len(axes):
        raise ValueError("Use 4 to 12 distinct columns.")
    domains = []
    for axis in axes:
        scale = axis["scale"]
        if scale not in ("linear", "log") or axis["direction"] not in ("ascending", "descending"):
            raise ValueError("Choose linear/log and ascending/descending for each axis.")
        values = raw[axis["column"]]
        if not all(numeric(v) for v in values):
            raise ValueError("Use finite physical measurements.")
        lo, hi = min(values), max(values)
        limits = axis["limits"]
        if scale == "log" and lo <= 0:
            raise ValueError(f"Log axis {axis['name']} needs positive measurements.")
        a, b = extent(lo, hi, scale) if limits == "auto" else increasing(limits, "limits")
        if not (isfinite(a) and isfinite(b) and a <= lo <= hi <= b and a < b) or (
            scale == "log" and a <= 0
        ):
            raise ValueError(f"Invalid limits for {axis['name']}. Cover all measurements.")
        domains.append([a, b])
    return domains


def records(info, cols):
    raw = {k: c["values"] for k, c in cols.items()}
    required = {"x", "y"}
    text = {"x"}
    if info["kind"] == "alluvial_flow":
        text.add("target")
        if "group" in raw:
            text.add("group")
        if raw.keys() & {"stage_from", "stage_to"}:
            text.update(["stage_from", "stage_to"])
    else:
        required.update(a["column"] for a in info["axes"])
    if (
        not (required | text) <= raw.keys()
        or not text <= info["dictionaries"].keys()
        or not raw["y"]
    ):
        raise ValueError("Incomplete record columns or labels.")
    for key, labels in info["dictionaries"].items():
        if key in text and any(not name.strip() for name in labels):
            raise ValueError("Blank record identity.")
        if key not in raw or any(type(v) is not int or not 0 <= v < len(labels) for v in raw[key]):
            raise ValueError("Invalid categorical record code.")
        raw[key] = [labels[i] for i in raw[key]]
    if info["kind"] == "alluvial_flow":
        return raw, _flow(info, raw)
    if "color_column" in info and cols.get("color") != cols[info["color_column"]]:
        raise ValueError("The color key no longer matches its measured quantity.")
    if any(cols[a["column"]]["unit"] != a["unit"] for a in info["axes"]):
        raise ValueError("Independent axis units differ from the bound table.")
    return raw, _parallel(info, raw)


def validate(view, datasets):
    if (
        len(view["layers"]) != 1
        or any(a["visible"] for a in view["axes"])
        or view.keys() & {"coordinate", "axis_break", "zoom_of"}
    ):
        raise ValueError("A record plot needs one independent table without Cartesian axes.")
    layer = view["layers"][0]
    cols = datasets[layer["dataset_id"]]["columns"]
    if layer["mappings"] != {k: k for k in cols if k in ("x", "y", "color")} or [
        m["type"] for m in layer["marks"]
    ] != ["point"]:
        raise ValueError("Record mapping differs from the prepared table.")
    return records(view["record_plot"], cols)
