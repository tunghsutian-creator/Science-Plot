"""One explicit strain-controlled measurement protocol; no invented onset."""

from __future__ import annotations

from decimal import Decimal
import math
from sys import float_info
from typing import Any

from sciplot_core.plot_document.schema import closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.semantic_sources.models import _StressRelaxationHoldError


STRAIN_UNITS = frozenset({"%", "fraction"})


def normalization_protocol_schema() -> dict[str, Any]:
    return closed({
        "mode": {"const": "first_reaches_strain"},
        "target": {"type": "number", "minimum": -float_info.max, "maximum": float_info.max,
                   "not": {"const": 0}},
        "unit": {"enum": sorted(STRAIN_UNITS)},
        "interval": {"type": "integer", "minimum": 1},
        "result": {"type": "integer", "minimum": 1},
    }, ["mode", "target", "unit", "interval"])


def normalization_protocol(value: Any) -> dict[str, Any]:
    validate_wire(value, normalization_protocol_schema(), code="stress_relaxation_normalization_invalid")
    if any(type(value[key]) is not int for key in ("interval", "result") if key in value):
        raise ValueError("Stress-relaxation result and interval must be 1-based original integers.")
    return dict(value)


def measured_onset(protocol: dict[str, Any], control_unit: str, control: list[tuple[float, float, int]]) -> tuple[int, float]:
    """Return the first usable measured threshold clock and comparison target."""

    target = float(protocol["target"])
    if control_unit != protocol["unit"]:
        target = float(Decimal(str(protocol["target"])).scaleb(2 if control_unit == "%" else -2))
    if target == 0 or not math.isfinite(target):
        raise _StressRelaxationHoldError("The target cannot be represented in this control column's declared unit.")
    if not control or any(right[0] <= left[0] for left, right in zip(control, control[1:], strict=False)):
        raise _StressRelaxationHoldError("The selected strain control needs strictly increasing measured source times.")
    direction = math.copysign(1.0, target)
    for i, (_time, value, row) in enumerate(control):
        if value * direction < target * direction:
            continue
        if i == 0 and value != target:
            raise _StressRelaxationHoldError("The selected interval starts beyond the strain target; a first attainment cannot be identified.")
        if i and row != control[i - 1][2] + 1:
            raise _StressRelaxationHoldError("Missing original control observations span the strain-target attainment.")
        return row, target
    raise _StressRelaxationHoldError("The declared strain target is not reached in the selected interval.")
