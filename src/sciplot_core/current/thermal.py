"""Report measured scan windows and direction evidence. Never modify source arrays."""

from itertools import pairwise
from statistics import median
from sciplot_core.rendering_contract.quantities import exo_direction

DSC = {"dsc_curve", "dsc_offset_curve"}
THERMAL = DSC | {"tga_curve", "dtg_curve"}
MISSING = dict(
    code="dsc_exotherm_unspecified",
    message="Check the instrument convention. Declare Exo down or Exo up on the heat flow axis or in an annotation.",
)


def direction(options):
    if "exotherm" in options and "endotherm" in options:
        raise ValueError("Specify only one of exotherm or endotherm.")
    if "endotherm" in options:
        return "down" if options["endotherm"] == "up" else "up"
    return options.get("exotherm") or exo_direction(options.get("y_label", ""))


def set_exotherm(req, name, coords, columns):
    if "exotherm" in req and (name not in DSC or req["exotherm"] not in ("up", "down")):
        raise ValueError("DSC exotherm must be up or down.")
    if name not in DSC:
        return
    value = direction(req)
    if "endotherm" in req or exo_direction(coords["y"]["label"]):
        return
    observed = {exo_direction(c["y"]["label"]) for c in columns}
    if not value and len(observed) == 1 and "y_label" not in req:
        value = observed.pop()
    if value:
        coords["y"]["label"] += "   Exo " + value


def warnings(fig):
    for view in fig["spec"]["views"]:
        if view.get("rule_id") not in DSC:
            continue
        labels = [a["label"] for a in view["axes"] if a["visible"] and a["label_visible"]]
        labels.extend(d.get("text", "") for d in view.get("decorations", []))
        if any(exo_direction(text) or "Endo " in text for text in labels):
            continue
        headers = {
            exo_direction(fig["datasets"][layer["dataset_id"]]["columns"]["y"]["label"])
            for layer in view["layers"]
            if layer.get("visible", True)
            and layer["role"] == "measurement"
            and "y" in fig["datasets"][layer["dataset_id"]]["columns"]
        }
        if len(headers) != 1 or None in headers:
            yield dict(MISSING, view_id=view["id"])


def scan_window(xs, ys, rows):
    """Compare contiguous ramps by span. Two substantial ramps need stage selection."""
    if len(xs) < 3:
        return None
    jumps = [abs(b - a) for a, b in pairwise(xs) if a != b]
    if not jumps:
        return None
    # Repeated temperatures or near-stationary steps can be edge holds.
    epsilon = median(jumps) * 0.05
    runs = []
    previous = start = 0
    for i, (a, b) in enumerate(pairwise(xs)):
        sign = 0 if abs(b - a) <= epsilon else (1 if b > a else -1)
        if sign != previous:
            if previous:
                runs.append((abs(xs[i] - xs[start]), start, i))
            start = i
            previous = sign
    if previous:
        runs.append((abs(xs[-1] - xs[start]), start, len(xs) - 1))
    if not runs:
        return None
    runs.sort(reverse=True)
    span, lo, hi = runs[0]
    if hi - lo < 2 or len(runs) > 1 and runs[1][0] >= span * 0.25:
        return dict(
            multiple_segments=True, message="Check scan stages separately before choosing limits.x."
        )
    hint = dict(
        direction="heating" if xs[hi] > xs[lo] else "cooling",
        scan_range=sorted((xs[lo], xs[hi])),
        start_rows=lo,
        end_rows=len(xs) - hi - 1,
        first_row=rows[lo],
        last_row=rows[hi],
    )
    # A broad visual suggestion, not a transition or a baseline correction.
    residual = [
        abs(ys[i] - ys[lo] - (ys[hi] - ys[lo]) * (xs[i] - xs[lo]) / (xs[hi] - xs[lo]))
        for i in range(lo, hi + 1)
    ]
    peak = max(residual[1:-1])
    if peak > max(1e-12, (max(ys[lo : hi + 1]) - min(ys[lo : hi + 1])) * 0.05):
        active = [lo + i for i, v in enumerate(residual) if 0 < i < hi - lo and v >= 0.2 * peak]
        hint["active_range"] = sorted((xs[active[0] - 1], xs[active[-1] + 1]))
    return hint


def inspect(result, request, table, groups, x, y):
    from .tables import number
    from .contracts import quantity

    name = result.get("rule_id", "ordinary_xy")
    cols = result["columns"]

    def measured(key):
        return quantity(name, cols[key]["title"], cols[key]["canonical_unit"])

    heat = name in DSC or measured(y) in {"heat_flow", "offset_heat_flow"}
    if (
        not heat
        and name not in THERMAL
        and measured(y) not in {"mass", "derivative_mass", "mass_loss_rate"}
    ):
        return
    if heat:
        declared = direction(request) or exo_direction(table.headers[y])
        if declared:
            result["exotherm"] = declared
        else:
            result.setdefault("advice", []).append(MISSING.copy())
    if result.get("axes", {}).get("x", {}).get("quantity", measured(x)) != "temperature":
        return
    hints = {}
    for sample, rows in groups.items():
        try:
            xs, ys = ([number(table.rows[i][j], i, j) for i in rows] for j in (x, y))
        except ValueError:
            continue
        if hint := scan_window(xs, ys, rows):
            hints[sample] = hint
    if not hints:
        return
    result["domain_window_hint"] = hints[None] if None in hints else {"groups": hints}
    if any(
        h.get("start_rows") or h.get("end_rows") or h.get("multiple_segments")
        for h in hints.values()
    ):
        result.setdefault("advice", []).append(
            dict(
                code="thermal_scan_window",
                message="Review holds and reversals. Select the ramp externally or focus limits.x on the active range. Keep raw rows and order.",
            )
        )
