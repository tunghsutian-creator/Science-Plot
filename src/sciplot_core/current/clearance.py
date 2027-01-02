"""Bounded corrections from native text witnesses, exclusively on private candidates."""

from copy import deepcopy
from sciplot_core.plot_layout.physical import next_bound, standard_frame
from sciplot_core.plot_layout.placements import inset_padding
from . import declaration, figure


def resolution(spec, ir=None, legends=None):
    receipt = {}
    if heads := {
        s["id"]: s["domain_rule"]["auto_headroom"]
        for s in spec["scales"]
        if "auto_headroom" in s["domain_rule"]
    }:
        receipt["auto_headroom"] = heads
    if margins := spec["layout"].get("resolved_margins_mm"):
        receipt["resolved_margins_mm"] = margins
    if ir:
        panels = {p["view_id"]: p for p in ir["layout"]["panels"]}
        for v in spec["views"]:
            if rule := v.get("placement"):
                p = panels[v["id"]]
                cell, plot = p["cell_mm"], p["plot_mm"]
                item = dict(
                    cell_mm=cell,
                    plot_mm=plot,
                    margins_mm=[round(x, 6) for x in _overflow(cell, plot)],
                )
                if not ("box" in rule or "box_mm" in rule):
                    item.update(
                        anchor=rule.get("resolved_anchor", rule.get("anchor", "bottom-right")),
                        padding_mm=inset_padding(rule),
                    )
                receipt.setdefault("insets", {})[v["id"]] = item
        for guide in ir["guides"]:
            if guide["visible"] and "columns" in guide:
                measured = (legends or {}).get(guide.get("view_id"), {})
                if guide.get("native_layout") == "auto" or "insets" in receipt:
                    receipt.setdefault("legend_columns", {})[guide["id"]] = measured.get(
                        "columns", guide["columns"]
                    )
    return receipt


def _overflow(b, a):
    return [a[0] - b[0], a[1] - b[1], b[0] + b[2] - a[0] - a[2], b[1] + b[3] - a[1] - a[3]]


def describe(spec, failures):
    """Retain the native witnesses and identify the controls that actually apply."""
    layout = spec["layout"]
    canvas = [0, 0, layout["width_mm"], layout["height_mm"]]
    for issue in failures:
        target = issue.get("semantic_id") or issue.get("view_id") or "panel"
        owner = issue.get("view_id", target)
        view = next((v for v in spec["views"] if v["id"] == owner), None)
        fixed, auto = [], []
        if view and (place := view.get("placement")):
            for field in ("box", "box_mm", "anchor", "size_mm", "padding_mm", "margins_mm"):
                if field in place and place[field] != "auto":
                    fixed.append(field)
                elif field == "margins_mm" or (
                    field not in {"box", "box_mm"}
                    and not {"box", "box_mm"} & place.keys()
                    and (field != "anchor" or place.get("anchor") == "auto")
                ):
                    auto.append(field)
        elif view and standard_frame(spec, view):
            fixed.append("plot_mm")
        if "outer_margins_mm" in layout:
            fixed.append("outer_margins_mm")
        if view:
            for axis in view["axes"]:
                if axis.get("ticks_mode") == "fixed":
                    fixed.append(axis["id"] + ".ticks")
            for scale in spec["scales"]:
                if any(a["scale_id"] == scale["id"] for a in view["axes"]):
                    for end in ("minimum", "maximum"):
                        mode = scale.get("domain_rule", {}).get(end, {}).get("mode")
                        if mode in {"fixed", "auto"}:
                            (fixed if mode == "fixed" else auto).append(scale["id"] + "." + end)
        if issue.get("kind") == "legend" or "legend" in issue["code"]:
            for g in spec["guides"]:
                if g["visible"]:
                    (auto if g.get("native_layout") == "auto" else fixed).append(
                        g["id"] + ".columns"
                    )
        if "axis_deficit_mm" in issue or "data_deficit_mm" in issue:
            issue.setdefault(
                "deficit_mm", max(issue.get("data_deficit_mm", 0), issue.get("axis_deficit_mm", 0))
            )
        if bounds := issue.get("bounds_mm"):
            overflow = max(_overflow(bounds, issue.get("allowed_bounds_mm", canvas)))
            if overflow > 0:
                issue.setdefault("deficit_mm", round(overflow, 6))
        if other := issue.get("other_id"):
            target += " / " + other
        if "deficit_mm" in issue:
            target += f" needs {issue['deficit_mm']:.4g} mm more clearance"
        hint = "Review the indicated positions or change the available space and measure again."
        if "plot_mm" in fixed and issue.get("role") in {"axis_label", "tick_label"}:
            hint = "Fixed frame. Review axis text, units or tick notation before remeasuring."
        elif view and "placement" in view:
            hint = "Review placement.margins_mm and the inset box, or allow automatic placement."
        issue.update(fixed_fields=fixed, auto_fields=auto)
        issue.setdefault("suggestion", f"{target}. {hint}")
        issue.setdefault("message", issue["suggestion"])


def advance(fig, ir, failures):
    spec = fig["spec"]
    panels = {p["view_id"]: p for p in ir["layout"]["panels"]}
    margins = {}
    deficits = {}
    wrapped = False
    padding = {}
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
            if guide.get("native_layout") == "auto" and guide["columns"] == 1:
                guide["columns"] = 2
                wrapped = True
            continue
        place = view.get("placement", {})
        if code == "view_clearance" and place and failure.get("kind") in {"axis", "boundary"}:
            if not {"box", "box_mm", "padding_mm"} & place.keys():
                # Only increase clearance from the anchor's own edges.
                anchor = place.get("resolved_anchor", place.get("anchor", "bottom-right"))
                if failure.get("edge") in anchor.split("-"):
                    padding[key] = max(padding.get(key, 0), failure["deficit_mm"] + 0.15)
            continue
        movable = (
            "margins_mm" not in place
            if place
            else ("outer_margins_mm" not in spec["layout"] and not standard_frame(spec, view))
        )
        if code == "left_axis_ink":
            if movable:
                current = margins.setdefault(key, [0.0] * 4)
                current[0] = max(current[0], failure["deficit_mm"] + 0.45)
            continue
        if bounds and (
            role in ("axis_label", "tick_label", "colorbar", "facet_strip")
            or code in ("axis_label_clipping", "tick_label_clipping", "frame_overflow")
        ):
            if not movable:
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
    for view in spec["views"]:
        if view["id"] in padding:
            rule = view["placement"]
            rule["resolved_padding_mm"] = round(inset_padding(rule) + padding[view["id"]], 6)
    if not resolved and not deficits and not wrapped and not padding:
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


def refine(fig, worker, measurement, *, include_soft=False, calls=None, ir=None):
    """Improve a private candidate without adding a measurement pass to unaffected plots."""
    if needs := targets(fig["spec"], measurement):
        return repair(
            fig,
            worker,
            ir if ir is not None else figure.compile_plot(fig),
            needs,
            include_soft=include_soft,
            refine=True,
            calls=calls,
        )


def repair(fig, worker, ir, failures, *, include_soft=False, refine=False, calls=None, limit=3):
    """Commit only a fully remeasured candidate. Failed attempts never change the drawing."""
    trial = deepcopy(fig)
    fallback = None
    from .measurement import measure

    for n in range(1, limit + 1):
        try:
            if not advance(trial, ir, failures):
                break
            ir = figure.compile_plot(trial)
        except (ValueError, OverflowError):
            break
        try:
            qa = measure(worker, ir, calls, "repair")
        except (ValueError, OSError):
            break
        failures = qa["hard"]
        if qa["status"] == "passed" and not failures and qa["dpi"] == 720:
            result = dict(qa["measurement"], ir_hash=ir["ir_hash"], dpi=qa["dpi"])
            if include_soft:
                result["soft"] = qa.get("soft", [])
            failures = targets(trial["spec"], qa["measurement"], retry=True)
            if not failures:
                declaration.refresh(trial)
                fig.update(trial)
                return result, n, ir
            if not refine:
                # Keep a successful hard repair if an optional refinement cannot fit.
                fallback = deepcopy(trial), result, n, ir
                refine = True
    if fallback:
        trial, result, n, ir = fallback
        declaration.refresh(trial)
        fig.update(trial)
        return result, n, ir
    return None
