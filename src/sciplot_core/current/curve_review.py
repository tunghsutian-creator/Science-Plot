"""Read-only display advice in acquisition order, shared by table and figure review."""

from itertools import pairwise


def kind(rule, x, y, *, waterfall=False):
    if rule == "rheology_stress_relaxation":
        if y not in {"norm", "normalized_modulus"}:
            return "relaxation"
    elif x == "strain" and y in {"tensile", "flexural", "compressive"}:
        return "load"
    elif rule in {"ftir_spectrum", "raman_spectrum", "uvvis_spectrum"} or (
        (waterfall or not rule or rule == "ordinary_xy")
        and x
        in {
            "wavenumber",
            "raman_shift",
            "wavelength",
            "photon_energy",
            "binding_energy",
            "chemical_shift",
        }
    ):
        return "spectrum"


def relaxation():
    return dict(
        code="relaxation_review",
        message="Keep the raw curve. Ask whether to normalize stress or modulus, smooth or select points, or stop at the first valid ≤0 reading. Confirm the same sample and channel, reference value and rule, loading end and time origin before deriving a separate table.",
    )


def _point(xs, ys, rows, i):
    # Zero-based series index and one-based row of the prepared table (including headers).
    return dict(index=i, row=rows[i] + 1, x=xs[i], y=ys[i])


def _tail(xs, ys, rows):
    peak = max(map(abs, ys))
    if not peak:
        return
    start = len(ys)
    while start and abs(ys[start - 1]) < 0.02 * peak:
        start -= 1
    if len(ys) - start < 2 or abs(xs[-1] - xs[start]) <= 0.2 * abs(xs[-1] - xs[0]):
        return
    # Keep the drop and up to two in-band samples (including a possible undershoot).
    end = min(start + 1, len(xs) - 2)
    if xs[end] == xs[0]:
        return
    yield dict(
        code="post_failure_zero_tail",
        peak_abs=peak,
        turn_index=start - 1,
        turn=_point(xs, ys, rows, start - 1),
        band_entry=_point(xs, ys, rows, start),
        span_fraction=abs((xs[-1] - xs[start]) / (xs[-1] - xs[0])),
        tail_range=[xs[end + 1], xs[-1]],
        tail_count=len(xs) - end - 1,
        tail_rows=[rows[end + 1] + 1, rows[-1] + 1],
        series_x_limits=sorted((xs[0], xs[end])),
        message="Check the near-zero tail after the load drop. Keep the full trace. For a focused view, register a separate window table for this series and disclose the range.",
    )


def _edges(xs, ys, rows):
    if ys[0] and ys[-1]:
        return
    values = [v for v in ys if v]
    if not values or (span := max(values) - min(values)) <= 0:
        return
    last = len(xs) - 1
    edges = [
        (i, j)
        for i, j in ((0, 1), (last, last - 1))
        if ys[i] == 0 and abs(ys[j]) > 0.4 * span and xs[i] != xs[j]
    ]
    lo = 1 if (0, 1) in edges else 0
    hi = last - 1 if (last, last - 1) in edges else last
    if xs[lo] == xs[hi]:
        return
    for i, j in edges:
        yield dict(
            code="boundary_zero_jump",
            endpoint=_point(xs, ys, rows, i),
            neighbor=_point(xs, ys, rows, j),
            nonzero_span=span,
            series_x_limits=sorted((xs[lo], xs[hi])),
            message="Check the exact zero at the spectral boundary before excluding it from display. Keep the full trace and register a separate, disclosed window table.",
        )


def windows(mode, traces):
    """Pool the recommended extents only across observations sharing the same axis."""
    findings = []
    limits = []
    for xs, ys, rows, identity in traces:
        present = [v for v in xs if v is not None]
        if not present:
            continue
        bounds = [min(present), max(present)]
        if len(xs) == len(present) and None not in ys and xs[0] != xs[-1]:
            direction = 1 if xs[-1] > xs[0] else -1
            if all((b - a) * direction >= 0 for a, b in pairwise(xs)):
                check = _tail if mode == "load" else _edges
                for w in check(xs, ys, rows):
                    bounds = w["series_x_limits"]
                    findings.append(dict(w, **identity))
        limits.extend(bounds)
    if findings:
        shared = [min(limits), max(limits)]
        for finding in findings:
            yield dict(finding, suggested_x_limits=shared)
