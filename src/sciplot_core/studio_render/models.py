"""Layout data for stacked spectra."""

from __future__ import annotations

from dataclasses import dataclass


class StudioPreparationBlocked(ValueError):
    state = "needs_rule_repair"

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(message)


@dataclass(frozen=True)
class StudioSeries:
    label: str
    x_values: tuple[float, ...]
    y_values: tuple[float, ...]
    color: str
    line_width: float
    line_style: str
