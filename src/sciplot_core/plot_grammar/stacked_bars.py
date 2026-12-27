"""Validate prepared components and project them onto cumulative drawing coordinates."""

from decimal import Decimal
from math import isfinite


def expand_columns(req):
    """Desugar a wide table before both review and binding. Never rewrite a source."""
    if "stack_bars" not in req or not isinstance(req.get("y"), list):
        return req
    if "series" in req or "table" in req or "views" in req or len(req["y"]) < 2:
        raise ValueError("Use y=[...] on a wide source or provide explicit stack series.")
    result = dict(req)
    items = [dict(y=key) for key in result.pop("y")]
    for name in ("low", "high"):
        if name in result:
            items[-1][name] = result.pop(name)
    return dict(result, series=items)


def options(raw, rule):
    if not isinstance(raw, dict) or raw.keys() - {
        "enabled",
        "ribbons",
        "composition_100",
        "segment_labels",
    }:
        raise ValueError("Use enabled, ribbons, composition_100 and segment_labels in stack_bars.")
    result = dict(enabled=True, ribbons=False, composition_100=False, segment_labels="none")
    result.update(raw)
    if any(type(result[k]) is not bool for k in ("enabled", "ribbons", "composition_100")):
        raise ValueError("Stack switches must be boolean.")
    if result["segment_labels"] not in ("none", "auto"):
        raise ValueError("Use auto or none for segment_labels.")
    if not result["enabled"]:
        if result["ribbons"] or result["composition_100"] or result["segment_labels"] == "auto":
            raise ValueError("Enable stack_bars before setting stack options.")
        return None
    if rule["x"] != "category" or rule.get("marks") not in ("bar", "box"):
        raise ValueError("stack_bars requires categorical bars.")
    return result


def components(view, datasets):
    """Read raw categories in declared order, including named single-record layers."""
    groups = {}
    units = set()
    labels = view["axes"][int(view.get("orientation") == "horizontal_bars")]["tick_labels"]
    for layer in view["layers"]:
        if layer["role"] == "guide":
            continue
        if not layer.get("visible", True) or layer["marks"][0]["type"] != "bar":
            raise ValueError("All stack components must be visible bars.")
        name = layer["stack_component"]
        slots = groups.setdefault(name, {})
        cols = datasets[layer["dataset_id"]]["columns"]
        units.add(cols["y"]["unit"])
        for row, x in enumerate(cols["x"]["values"]):
            if x in slots:
                raise ValueError("Use one observation per component and category.")
            slots[x] = (layer, cols, row)
    if len(units) != 1 or len(groups) < 2:
        raise ValueError("Declare at least two stack components of the same unit.")
    if any(set(slots) != set(range(1, len(labels) + 1)) for slots in groups.values()):
        raise ValueError("Stack components require the same ordered categories.")
    unit = units.pop()
    if view["stack_bars"]["composition_100"] and unit != "%":
        raise ValueError("composition_100 requires the % unit. Calculate percentages externally.")
    return labels, groups, unit


def project(view, datasets, *, fitting):
    """Bind the segment edges to each bar. Even the painter keeps raw Y columns."""
    labels, groups, unit = components(view, datasets)
    by_mark = {}
    for x, category in enumerate(labels, 1):
        total = Decimal(0)
        top = None
        for part, (name, slots) in enumerate(groups.items()):
            layer, cols, row = slots[x]
            mark = layer["marks"][0]
            value = cols["y"]["values"][row]
            if value is None or not isfinite(value) or value < 0:
                raise ValueError(
                    f"Stack component {name} at {category} must be finite and nonnegative. Use grouped bars for negative values."
                )
            base = total
            total += Decimal(str(value))
            if not isfinite(float(total)):
                raise ValueError("Stack height must be finite.")
            text = str(value).removesuffix(".0") + ("%" if unit == "%" else "")
            segment = dict(x=x, base=float(base), tip=float(total), inner=False, text=text)
            if value:
                if top is not None:
                    top["inner"] = True
                top = segment
            by_mark.setdefault(mark["id"], []).append(segment)
            if "y_low" in cols:
                lo, hi = (cols[k]["values"][row] for k in ("y_low", "y_high"))
                if part != len(groups) - 1 or not lo <= float(total) <= hi:
                    raise ValueError(
                        "Bind external absolute low/high enclosing the stack total only on the final component."
                    )
        if view["stack_bars"]["composition_100"] and not Decimal("99.85") <= total <= Decimal(
            "100.15"
        ):
            raise ValueError(
                f"composition_100: {category} sums to {total}%. Supply 99.85–100.15% externally. No normalization is applied."
            )
    for layer in view["layers"]:
        if layer["role"] == "guide":
            continue
        mark = layer["marks"][0]
        segments = by_mark[mark["id"]]
        if not fitting and mark.get("stack_rows") != segments:
            raise ValueError("Stack geometry differs from prepared values.")
        mark["stack_rows"] = segments


def segment_at(mark, x):
    rows = mark.get("stack_rows")
    if not rows:
        return None
    segment = rows[0 if len(rows) == 1 else int(x) - 1]
    if segment["x"] != x:
        raise ValueError("Unmatched category in stack.")
    return segment
