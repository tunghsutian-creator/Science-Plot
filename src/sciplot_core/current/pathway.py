"""Freeze ordered category rows, including the original positions in long tables."""

from sciplot_core.rendering_contract.registry import ink
from sciplot_core.rendering_contract.quantities import canonical_unit, header
from .tables import index_for, number, snapshot
from .prepare import only_keys
from .statistical_binding import source


def _text(value):
    if value is None or not str(value).strip():
        raise ValueError("Supply each reaction step, pathway and state kind.")
    return str(value).strip()


def normalize(req, cache, contract=None):
    if "views" not in req:
        panel = {"name", "panel_size", "min_width_mm", "script", "bindings", "samples"}
        req["views"] = [dict(id="main", **{k: req.pop(k) for k in list(req) if k not in panel})]
    if "min_width_mm" not in req:
        req.setdefault("panel_size", "120x55")
    bindings = req.setdefault("bindings", {})
    for view in req["views"]:
        if view.get("rule_id") != "energy_pathway":
            continue
        view["rule_id"] = "geometry"
        raw = {
            k: view.pop(k) for k in ("source", "sheet", "sha256", "derived", "y_unit") if k in view
        }
        rec = view.pop("records", False)
        if isinstance(rec, dict):
            only_keys(
                rec,
                {
                    "source",
                    "sheet",
                    "pathway",
                    "sample",
                    "step",
                    "energy",
                    "kind",
                    "kind_column",
                    "x",
                    "y",
                },
            )
            for name, val in rec.items():
                target = {
                    "step": "x",
                    "energy": "y",
                    "kind": "kind_column",
                    "sample": "pathway",
                }.get(name, name)
                dest = raw if target in ("source", "sheet") else view
                if target in dest:
                    raise ValueError(f"Declare {target} only once.")
                dest[target] = val
            rec = True
        if not isinstance(rec, bool) or view.keys() & {
            "x_scale",
            "y_scale",
            "x_direction",
            "y_direction",
            "axis_break",
            "coordinate",
        }:
            raise ValueError("Use records or wide columns and ordinary linear energy axes.")
        if "source" not in raw:
            raise ValueError("Bind a prepared pathway source.")
        table = snapshot(raw["source"], raw.get("sheet"), cache)
        headers = table.headers
        x = view.pop("x", "Step")
        kind = view.pop("kind_column", "StateKind" if "StateKind" in headers else None)
        mapping = dict(x=x)
        if kind is not None:
            mapping["state_kind"] = kind
        if rec or "pathway" in view:
            mapping["path"] = view.pop("pathway", "Pathway" if "Pathway" in headers else "Sample")
            j = index_for(headers, mapping["path"])
            names = list(dict.fromkeys(_text(r[j]) for r in table.rows[1:]))
            y = view.pop("y", "Energy")
            selectors = [(name, y) for name in names]
        else:
            ys = view.pop("y", None)
            selectors = [(None, y) for y in (ys if isinstance(ys, list) else [ys])]
        labels = []
        layers = view["layers"] = []
        style = view.pop("style", {})
        for i, (group, y) in enumerate(selectors, 1):
            key = f"{view['id']}{i}"
            label = group or headers[index_for(headers, y)]
            if label in labels or key in bindings:
                raise ValueError("Use unique energy series and binding IDs.")
            labels.append(label)
            spec = {"series": label}
            if group:
                spec.update(group=group, groups=names)
            bindings[key] = dict(
                raw,
                columns=dict(mapping, y=y),
                pathway=spec,
                y_quantity="Free energy",
                x_quantity="Reaction coordinate",
                label=group or header(label)[0],
            )
            layers.append(
                dict(
                    binding_id=key,
                    marks=[
                        dict(
                            type="line",
                            style={"line_width_pt": ink(contract, "line.width_pt", 1.6), **style},
                        )
                    ],
                )
            )
        view.setdefault("legend", len(labels) > 1)
        view["pathway"] = dict(
            series=labels,
            energy_labels=view.pop("energy_labels", "auto"),
            barriers=view.pop("barriers", []),
        )


def bind(table, key, raw, mapping):
    only_keys(mapping, {"x", "y", "path", "state_kind"})
    indices = {k: index_for(table.headers, v) for k, v in mapping.items()}
    if len(set(indices.values())) != len(indices):
        raise ValueError("Use distinct pathway columns.")
    params = raw["pathway"]
    rows = list(range(1, len(table.rows)))
    if "path" in indices:
        groups = [_text(r[indices["path"]]) for r in table.rows[1:]]
        if set(groups) != set(params["groups"]):
            raise ValueError("Changing pathway groups requires a new declaration.")
        rows = [i for i in rows if groups[i - 1] == params["group"]]

    def get(i, k):
        return _text(table.rows[i][indices[k]])

    steps = [get(i, "x") for i in rows]
    if len(steps) < 2 or len(set(steps)) != len(steps):
        raise ValueError("Use at least two distinct ordered reaction steps per series.")
    kinds = [get(i, "state_kind").lower() if "state_kind" in indices else "state" for i in rows]
    if set(kinds) - {"ts", "state"}:
        raise ValueError("StateKind must be state or ts.")
    j = indices["y"]
    yname = table.headers[j]
    if "path" not in indices and yname != params["series"]:
        raise ValueError("Preserve the bound energy series.")
    unit = canonical_unit(header(yname)[1] or raw.get("y_unit", ""))
    if "y_unit" in raw and canonical_unit(raw["y_unit"]) != unit:
        raise ValueError("Energy unit differs from its header.")
    cols = dict(
        x=dict(label=table.headers[indices["x"]], unit="", values=list(range(1, len(rows) + 1))),
        y=dict(label=yname, unit=unit, values=[number(table.rows[i][j], i, j) for i in rows]),
    )
    if "state_kind" in indices:
        cols["state_kind"] = dict(
            label=table.headers[indices["state_kind"]],
            unit="",
            values=[int(k == "ts") for k in kinds],
        )
    ds, src = source(
        table,
        indices,
        rows,
        key,
        cols,
        {"sample_id": raw["label"]},
        raw["y_quantity"],
        raw,
        None,
        None,
    )
    for field in ("statistic_id", "statistic_role", "sample_id"):
        del src[field]
    src.update(categories=steps, space="data", dictionaries={}, pathway=params["series"])
    return ds, src
