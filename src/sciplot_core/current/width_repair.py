"""One same-height width correction, exclusively for new private drawings."""

from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from sciplot_core.plot_backends.managed import (
    NativeCategoryOmission,
    NativeLayoutConflict,
    RenderError,
)
from .panel import candidate_widths
from . import publication
from .figure import token


def _next_width(spec, axis_id):
    if not any(
        axis["id"] == axis_id and axis["side"] in ("bottom", "top") and axis.get("tick_labels")
        for view in spec["views"]
        for axis in view["axes"]
    ):
        return None
    contract = spec["rendering_contract"]
    layout = spec["layout"]
    return next(
        (
            w
            for w in candidate_widths(contract, layout["width_mm"], journal=spec.get("journal"))
            if w > layout["width_mm"]
        ),
        None,
    )


def render(fig, workspace, renderer, watch=None):
    """Adopt only a verified PDF and, on repair, its exact width for future edits."""
    spec = fig["spec"]
    scientific_hash = token(fig)["scientific_hash"]

    def attempt(width, *, refine=False):
        nonlocal spec
        candidate = deepcopy(fig)
        candidate["spec"]["layout"]["width_mm"] = width
        with TemporaryDirectory(dir=workspace) as tmp:
            evidence = publication.render(candidate, Path(tmp), False, renderer, watch=watch or {})
            # Width is the only permitted specification change, including
            # every label, category, tick, legend and series style.
            expected = {**spec, "layout": {**spec["layout"], "width_mm": width}}
            if (
                candidate["spec"] != expected
                or evidence.get("scientific_hash") != scientific_hash
                or evidence.get("scientific_audit") != "passed"
                or evidence.get("publication_qa") != "passed"
            ):
                raise RenderError("The drawing did not preserve the audited figure.")
            if refine:
                from . import clearance

                if clearance.refine(fig, renderer, evidence.get("measurement", {})):
                    spec = fig["spec"]
                    return {**attempt(width), "repair": clearance.resolution(spec)}
            os.link(Path(tmp) / "figure.pdf", workspace / "figure.pdf")
        return evidence

    before = spec["layout"]["width_mm"]
    try:
        return attempt(before, refine=True)
    except NativeLayoutConflict as exc:
        from .clearance import repair as heal, resolution
        from .figure import compile_plot

        if not heal(fig, renderer, compile_plot(fig), exc.issues):
            raise
        spec = fig["spec"]
        return {**attempt(before), "repair": resolution(spec)}
    except NativeCategoryOmission as exc:
        width = None if "fixed_width_mm" in fig else _next_width(spec, exc.axis)
        if width is None:
            raise
        repair = dict(reason=exc.reason_code, from_mm=before, to_mm=width)

    evidence = attempt(width)
    spec["layout"]["width_mm"] = fig["min_width"] = width
    from .declaration import refresh

    refresh(fig)
    return {**evidence, "repair": repair}
