"""Bounded corrections from native text witnesses, exclusively on private candidates."""

from copy import deepcopy
from sciplot_core.plot_layout.physical import next_bound
from . import declaration, figure


def resolution(spec):
    receipt = {}
    if heads := {
        s["id"]: s["domain_rule"]["auto_headroom"]
        for s in spec["scales"]
        if "auto_headroom" in s["domain_rule"]
    }:
        receipt["auto_headroom"] = heads
    if margins := spec["layout"].get("resolved_margins_mm"):
        receipt["resolved_margins_mm"] = margins
    return receipt


def _overflow(b, a):
    return [a[0] - b[0], a[1] - b[1], b[0] + b[2] - a[0] - a[2], b[1] + b[3] - a[1] - a[3]]


def advance(fig, ir, failures):
    spec = fig["spec"]
    panels = {p["view_id"]: p for p in ir["layout"]["panels"]}
    margins = {}
    deficits = {}
    wrapped = False
    for failure in failures:
        owner = failure.get("view_id")
        ident = failure.get("semantic_id", "")
        view = next(
            (
                v
                for v in spec["views"]
                if v["id"] == owner
                or (
                    not owner
                    and (
                        ident == v["id"]
                        or ident.startswith(v["id"] + ":")
                        or any(a["id"] == ident for a in v["axes"])
                    )
                )
            ),
            None,
        )
        if not view or view["id"] not in panels:
            continue
        key = view["id"]
        panel = panels[key]
        frame = panel["plot_mm"]
        bounds = failure.get("bounds_mm")
        role = failure.get("role")
        code = failure["code"]
        if (width := failure.get("wrap_width_mm")) and width <= 0.62 * frame[2]:
            guide = next(g for g in spec["guides"] if g["id"] == failure["guide_id"])
            guide["columns"] = 2
            wrapped = True
            continue
        if code == "left_axis_ink":
            if (
                "margins_mm" not in view.get("placement", {})
                and "outer_margins_mm" not in spec["layout"]
            ):
                current = margins.setdefault(key, [0.0] * 4)
                current[0] = max(current[0], failure["deficit_mm"] + 0.45)
            continue
        if bounds and (
            role in ("axis_label", "tick_label", "colorbar", "facet_strip")
            or code in ("axis_label_clipping", "tick_label_clipping", "frame_overflow")
        ):
            if "margins_mm" in view.get("placement", {}) or "outer_margins_mm" in spec["layout"]:
                continue
            allowed = failure.get("allowed_bounds_mm", panel["cell_mm"])
            measured = _overflow(bounds, allowed)
            current = margins.setdefault(key, [0.0] * 4)
            for i, delta in enumerate(measured):
                if delta > 0:
                    current[i] = max(current[i], delta + 0.45)
            continue
        if code not in {
            "crowded_curve_key",
            "response_clearance",
            "spectral_clearance",
            "annotation_outside_view",
            "text_outside_canvas",
            "caption_clearance",
        }:
            continue
        if bounds and role != "annotation":
            continue
        if bounds and not any(
            d["type"] in {"bracket", "peak_callout"} and d["id"] in ident
            for d in view.get("decorations", [])
        ):
            continue
        if "coordinate" in view or not view["layers"]:
            continue
        horizontal = view.get("orientation") == "horizontal_bars"
        dim = "x" if horizontal else "y"
        if view.get("stack_bars", {}).get("composition_100"):
            continue
        sid = failure.get("scale_id", view["layers"][0][dim + "_scale"])
        scale = next(s for s in spec["scales"] if s["id"] == sid)
        lower = failure.get("edge") in ("bottom", "left")
        deficit = failure.get("deficit_mm", 0)
        if bounds:
            sides = _overflow(bounds, frame)
            lower = sides[3] > sides[1]
            deficit = max(sides[1], sides[3])
        end = "minimum" if lower != (scale["direction"] == "descending") else "maximum"
        if deficit <= 0 or scale["domain_rule"][end]["mode"] != "auto":
            continue
        length = frame[2 if horizontal else 3]
        bound = next_bound(scale, length, deficit + 0.15, end, fine=code == "crowded_curve_key")
        merge = max if end == "maximum" else min
        deficits[sid, end] = merge(deficits.get((sid, end), bound), bound)
    resolved = {}
    for key, extra in margins.items():
        if not any(extra):
            continue
        p = panels[key]
        x, y, w, h = p["plot_mm"]
        if min(w - extra[0] - extra[2], h - extra[1] - extra[3]) < 4:
            return False
        old = _overflow(p["cell_mm"], [x, y, w, h])
        resolved[key] = [round(max(0.0, a) + b, 6) for a, b in zip(old, extra, strict=True)]
    if not resolved and not deficits and not wrapped:
        return False
    if resolved:
        spec["layout"].setdefault("resolved_margins_mm", {}).update(resolved)
    for s in spec["scales"]:
        for (sid, end), bound in deficits.items():
            if s["id"] == sid:
                s["domain_rule"].setdefault("auto_headroom", {})[end] = bound
    figure.fit(fig)
    return True


def targets(spec, measurement, *, retry=False):
    from sciplot_core.plot_layout.decorations import left_ink_deficits
    from sciplot_core.plot_layout.physical import crowded_keys
    from sciplot_core.rendering_contract.registry import unified

    if not unified(spec.get("rendering_contract")):
        return []
    return [
        *left_ink_deficits(spec["views"], measurement.get("labels", []), retry=retry),
        *crowded_keys(spec, measurement.get("legend_clearance", {}), retry=retry),
    ]


def refine(fig, worker, measurement, *, include_soft=False):
    """Improve a private candidate without adding a measurement pass to unaffected plots."""
    if needs := targets(fig["spec"], measurement):
        return repair(
            fig, worker, figure.compile_plot(fig), needs, include_soft=include_soft, refine=True
        )


def repair(fig, worker, ir, failures, *, include_soft=False, refine=False):
    """Commit only a fully remeasured candidate. Failed attempts never change the drawing."""
    trial = deepcopy(fig)
    fallback = None
    for n in range(1, 4):
        try:
            if not advance(trial, ir, failures):
                break
            ir = figure.compile_plot(trial)
        except (ValueError, OverflowError):
            break
        qa = worker.measure(ir)
        failures = qa["hard"]
        if qa["status"] == "passed" and not failures and qa["dpi"] == 720:
            result = dict(qa["measurement"], ir_hash=ir["ir_hash"], dpi=qa["dpi"])
            if include_soft:
                result["soft"] = qa.get("soft", [])
            failures = targets(trial["spec"], qa["measurement"], retry=True)
            if not failures:
                declaration.refresh(trial)
                fig.update(trial)
                return result, n
            if not refine:
                # Keep a successful hard repair if an optional refinement cannot fit.
                fallback = deepcopy(trial), result, n
                refine = True
    if fallback:
        trial, result, n = fallback
        declaration.refresh(trial)
        fig.update(trial)
        return result, n
    return None
