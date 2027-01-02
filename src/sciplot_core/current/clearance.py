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


def free_frame(spec, shared):
    """Leave shared, aligned and explicitly framed plots at their requested margins."""
    view = spec["views"][0]
    return (
        not shared
        and len(spec["views"]) == 1
        and "outer_margins_mm" not in spec["layout"]
        and not spec["composition"].get("resolve")
        and not view.get("align")
    )


def ink_deficits(spec, labels, retry):
    from sciplot_core.plot_layout.decorations import axis_ink_deficits

    bottom = (
        spec["layout"]["height_mm"]
        if free_frame(spec, False) and standard_frame(spec, spec["views"][0])
        else None
    )
    return axis_ink_deficits(spec["views"], labels, retry=retry, bottom=bottom)


def check_ticks(spec, qa):
    """Veusz may drop a tick when the axis title is clamped to the page."""
    view = spec["views"][0]
    if qa["hard"] or len(spec["views"]) != 1 or not standard_frame(spec, view):
        return qa
    labels = qa["measurement"]["labels"]
    missing = []
    for axis in view["axes"]:
        if axis.get("ticks_mode") != "fixed" and "resolved_margins_mm" not in spec["layout"]:
            continue
        if not (axis["visible"] and axis.get("tick_labels_visible", True) and axis["ticks"]):
            continue
        expected = len(axis["ticks"])
        painted = sum(label["id"] == axis["id"] for label in labels)
        painted -= bool(axis["label_visible"] and axis["label"])
        if painted >= expected:
            continue
        dim = "y" if axis["side"] == "left" else "x"
        msg = f"{axis['id']} printed {max(0, painted)} of {expected} tick labels. Allow more space for the axis."
        issue = dict(
            code="tick_labels_omitted",
            view_id=view["id"],
            semantic_id=axis["id"],
            role="tick_label",
            axis=dim,
            actual=max(0, painted),
            expected=expected,
            message=msg,
        )
        for gap in ink_deficits(spec, labels, True):
            if gap["semantic_id"] == axis["id"]:
                issue.update(deficit_mm=gap["deficit_mm"], retry_mm=gap["retry_mm"])
        missing.append(issue)
    return dict(qa, status="failed", hard=missing) if missing else qa


def describe(spec, failures, *, shared=False):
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
                elif (
                    field not in {"box", "box_mm"}
                    and not {"box", "box_mm"} & place.keys()
                    and (field != "anchor" or place.get("anchor") == "auto")
                ):
                    auto.append(field)
        elif view and standard_frame(spec, view):
            (auto if free_frame(spec, shared) else fixed).append("plot_mm")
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
            hint = "Fixed frame. Review the alignment or available margins before remeasuring."
        elif "plot_mm" in auto and issue.get("role") in {"axis_label", "tick_label"}:
            hint = "Review the frame or axis spacing. No size change applied."
        elif view and "placement" in view:
            hint = "Review placement.margins_mm and the inset box, or allow automatic placement."
        issue.update(fixed_fields=fixed, auto_fields=auto)
        issue.setdefault("suggestion", f"{target}. {hint}")
        issue.setdefault("message", issue["suggestion"])


def advance(fig, ir, failures, *, shared=False):
    spec = fig["spec"]
    panels = {p["view_id"]: p for p in ir["layout"]["panels"]}
    independent = free_frame(spec, shared)
    flexible = independent and standard_frame(spec, spec["views"][0])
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
        movable = not {"margins_mm", "box", "box_mm"} & place.keys() if place else independent
        if (
            code in {"left_axis_ink", "bottom_axis_ink", "tick_labels_omitted"}
            and "deficit_mm" in failure
        ):
            if movable:
                current = margins.setdefault(key, [0.0] * 4)
                side = 3 if failure.get("axis") == "x" else 0
                current[side] = max(
                    current[side], failure["deficit_mm"] + failure.get("retry_mm", 0) + 0.45
                )
            continue
        if bounds and (
            role in ("axis_label", "tick_label", "colorbar", "facet_strip")
            or code in ("axis_label_clipping", "tick_label_clipping", "frame_overflow")
        ):
            if not movable or (flexible and role not in {"axis_label", "tick_label"}):
                continue
            allowed = failure.get("allowed_bounds_mm", panel["cell_mm"])
            measured = _overflow(bounds, allowed)
            current = margins.setdefault(key, [0.0] * 4)
            for i, delta in enumerate(measured):
                if delta > 0 and (not flexible or i in (0, 3)):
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
        old = _overflow(p["cell_mm"], [x, y, w, h])
        if flexible:
            from sciplot_core.rendering_contract import contract_value

            # Total increase across all trials is at most half the nominal gutter.
            for i, side in ((0, "left"), (3, "bottom")):
                nominal = contract_value(f"frame.{side}_mm", spec["rendering_contract"])
                extra[i] = min(extra[i], max(0, 1.5 * nominal - old[i]))
            if max(extra) < 1e-6:
                return False
        if min(w - extra[0] - extra[2], h - extra[1] - extra[3]) < 4:
            return False
        resolved[key] = [round(max(0.0, a) + b, 6) for a, b in zip(old, extra, strict=True)]
    for view in spec["views"]:
        if view["id"] in padding:
            rule = view["placement"]
            rule["resolved_padding_mm"] = round(inset_padding(rule) + padding[view["id"]], 6)
    if not resolved and not deficits and not wrapped and not padding:
        return False
    if flexible and (resolved or "resolved_margins_mm" in spec["layout"]) and (deficits or wrapped):
        return False
    if resolved:
        spec["layout"].setdefault("resolved_margins_mm", {}).update(resolved)
    for s in spec["scales"]:
        for (sid, end), bound in deficits.items():
            if s["id"] == sid:
                s["domain_rule"].setdefault("auto_headroom", {})[end] = bound
    if flexible and resolved:
        # Recompile the unchanged scales and ticks, without fitting new domains.
        declaration.refresh(fig)
    else:
        figure.fit(fig)
    return True


def targets(spec, measurement, *, retry=False):
    from sciplot_core.plot_layout.physical import crowded_keys
    from sciplot_core.rendering_contract.registry import unified

    if not unified(spec.get("rendering_contract")):
        return []
    return [
        *ink_deficits(spec, measurement.get("labels", []), retry),
        *crowded_keys(spec, measurement.get("legend_clearance", {}), retry=retry),
    ]


def refine(fig, worker, measurement):
    """Improve a private candidate without adding a measurement pass to unaffected plots."""
    if needs := targets(fig["spec"], measurement):
        return repair(fig, worker, figure.compile_plot(fig), needs, refine=True)


def repair(
    fig,
    worker,
    ir,
    failures,
    *,
    include_soft=False,
    refine=False,
    calls=None,
    limit=3,
    shared=False,
    history=None,
):
    """Commit only a fully remeasured candidate. Failed attempts never change the drawing."""
    trial = deepcopy(fig)
    fallback = None
    from .measurement import measure

    spec = fig["spec"]
    margin = (
        free_frame(spec, shared)
        and standard_frame(spec, spec["views"][0])
        and any(i.get("role") in {"axis_label", "tick_label"} for i in failures)
    )

    def record(issues):
        if history is not None and margin:
            describe(trial["spec"], issues)
            worst = max(issues, key=lambda i: i.get("deficit_mm", 0), default={"deficit_mm": 0})
            x, y, _, h = ir["layout"]["panels"][0]["plot_mm"]
            row = dict(left_mm=x, bottom_mm=round(spec["layout"]["height_mm"] - y - h, 6))
            for key in ("code", "semantic_id", "deficit_mm", "actual", "expected"):
                if key in worst:
                    row[key] = worst[key]
            history.append(row)

    record(failures)
    for n in range(1, limit + 1):
        try:
            if not advance(trial, ir, failures, shared=shared):
                break
            ir = figure.compile_plot(trial)
        except (ValueError, OverflowError):
            break
        try:
            qa = measure(worker, ir, calls, "repair", trial["spec"])
        except (ValueError, OSError):
            break
        failures = qa["hard"]
        if qa["status"] == "passed" and not failures and qa["dpi"] == 720:
            result = dict(qa["measurement"], ir_hash=ir["ir_hash"], dpi=qa["dpi"])
            if include_soft:
                result["soft"] = qa.get("soft", [])
            failures = targets(trial["spec"], qa["measurement"], retry=True)
            record(failures)
            if not failures:
                declaration.refresh(trial)
                fig.update(trial)
                return result, n, ir
            if not refine and not margin:
                # Keep a successful hard repair if an optional refinement cannot fit.
                fallback = deepcopy(trial), result, n, ir
                refine = True
        else:
            record(failures)
    if fallback:
        trial, result, n, ir = fallback
        declaration.refresh(trial)
        fig.update(trial)
        return result, n, ir
    return None
