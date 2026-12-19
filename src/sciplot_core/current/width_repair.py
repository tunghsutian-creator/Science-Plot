"""One same-height width correction, exclusively for new private drawings."""

from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from sciplot_core.plot_backends.managed import NativeCategoryOmission, RenderError
from sciplot_core.rendering_contract import contract_value
from . import publication
from .figure import token


def _next_width(spec, axis_id):
    if not any(
        axis["id"] == axis_id
        and axis["side"] in ("bottom", "top")
        and axis.get("tick_labels")
        for view in spec["views"]
        for axis in view["axes"]
    ):
        return None
    contract = spec["rendering_contract"]
    layout = spec["layout"]
    height = layout.get("height_mm", contract_value("canvas.height_mm", contract))
    presets = contract_value("canvas.size_presets", contract)
    return min(
        (
            p["width_mm"]
            for p in presets.values()
            if p["height_mm"] == height and p["width_mm"] > layout["width_mm"]
        ),
        default=None,
    )


def render(fig, workspace, renderer, watch=None):
    """Adopt only a verified PDF and, on repair, its exact width for future edits."""
    spec = fig["spec"]
    scientific_hash = token(fig)["scientific_hash"]

    def attempt(width):
        candidate = deepcopy(fig)
        candidate["spec"]["layout"]["width_mm"] = width
        with TemporaryDirectory(dir=workspace) as tmp:
            evidence = publication.render(
                candidate, Path(tmp), False, renderer, watch=watch or {}
            )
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
            os.link(Path(tmp) / "figure.pdf", workspace / "figure.pdf")
        return evidence

    before = spec["layout"]["width_mm"]
    try:
        return attempt(before)
    except NativeCategoryOmission as exc:
        width = None if "fixed_width_mm" in fig else _next_width(spec, exc.axis)
        if width is None:
            raise
        repair = dict(reason=exc.reason_code, from_mm=before, to_mm=width)

    evidence = attempt(width)
    spec["layout"]["width_mm"] = fig["min_width"] = width
    return {**evidence, "repair": repair}
