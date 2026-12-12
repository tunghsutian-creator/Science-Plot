"""Figure titles for registered curves, separate from measured column identities."""
from __future__ import annotations

from typing import TYPE_CHECKING

from sciplot_core.policy.axis_defaults import RHEOLOGY_METRIC_AXIS_LABELS

if TYPE_CHECKING:
    from sciplot_core.materials_rules.models import AxisSpec


DMA_TEMPERATURE_TITLE = "E′ (MPa)"
RHEOLOGY_SYMBOLS = {
    "storage_modulus": "G′", "loss_modulus": "G″", "loss_factor": "tan δ",
    "complex_modulus": "|G*|", "complex_viscosity": "|η*|",
}


def native_curve_title(rule_id: str, metric: str | None) -> str | None:
    """Shorten only the primary quantity. Explicit edits take precedence."""
    if rule_id in {"dma_frequency_sweep", "dma_temperature_sweep"} and metric in (None, "storage_modulus"):
        return DMA_TEMPERATURE_TITLE if rule_id == "dma_temperature_sweep" else "E′ (Pa)"
    if rule_id == "saxs_profile" and metric in (None, "intensity"):
        return "Intensity (a.u.)"
    if rule_id == "rheology_time_sweep" and metric in (None, "complex_modulus"):
        return RHEOLOGY_METRIC_AXIS_LABELS["complex_modulus"]
    return None


def plain_axis_title(rule_id: str, role: str, axis: AxisSpec, unit: str) -> str:
    """Managed text is literal. Use the plotted unit, including converted DMA data."""
    if role == "y":
        if rule_id in {"dma_frequency_sweep", "dma_temperature_sweep"}:
            return f"E′ ({unit})"
        if rule_id == "rheology_stress_relaxation":
            return "σ/σ₀"
        if rule_id.startswith("rheology_"):
            symbol = RHEOLOGY_SYMBOLS.get(axis.canonical_label.casefold().replace(" ", "_"))
            if symbol:
                return f"{symbol} ({unit})"
        if rule_id == "saxs_profile":
            return "Intensity (a.u.)"
    return axis.display_label.replace("$^{-1}$", "⁻¹")
