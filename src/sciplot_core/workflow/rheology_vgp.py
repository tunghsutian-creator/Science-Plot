"""Explicit van Gurp–Palmen display for prepared paired rheology data."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

from sciplot_core.policy import RHEOLOGY_METRIC_AXIS_LABELS
from sciplot_core.render import render_to_dir


def _modulus_extent(source: Path) -> tuple[float, float]:
    """Admit only explicitly identified modulus (Pa) and phase-angle (degree) pairs."""
    if source.suffix.casefold() != ".csv":
        raise ValueError("vGP needs a prepared paired CSV, not an instrument export.")
    with source.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.reader(handle)
        headers, units, samples = (next(rows, []) for _ in range(3))
        width = len(headers)
        if not width or width % 2 or len(units) != width or len(samples) != width:
            raise ValueError("vGP CSV needs complete paired header, unit and sample rows.")
        samples = [label.strip() for label in samples]
        for i in range(0, width, 2):
            if (
                [cell.strip().casefold() for cell in headers[i:i + 2]]
                != ["complex modulus", "phase angle"]
                or units[i].strip() != "Pa"
                or units[i + 1].strip().casefold() not in {"°", "deg", "degree", "degrees"}
            ):
                raise ValueError("Use 'Complex modulus' (Pa) and 'Phase angle' (°); tan δ is not an angle.")
            if not samples[i] or samples[i] != samples[i + 1]:
                raise ValueError("Repeat the same nonempty sample label in both columns of each vGP pair.")
        if len({label.casefold() for label in samples[::2]}) != width // 2:
            raise ValueError("Prepared vGP curves need distinct sample labels.")
        low, high = math.inf, 0.0
        closed = [False] * (width // 2)
        counts = [0] * (width // 2)
        for line, row in enumerate(rows, 4):
            if len(row) != width:
                raise ValueError(f"vGP CSV row {line} does not match the paired header width.")
            for pair in range(width // 2):
                x_cell, y_cell = (cell.strip() for cell in row[pair * 2:pair * 2 + 2])
                if not x_cell and not y_cell:
                    closed[pair] = True
                    continue
                if closed[pair] or not x_cell or not y_cell:
                    raise ValueError(f"Incomplete or interrupted vGP pair at row {line}, pair {pair + 1}.")
                try:
                    x, y = float(x_cell), float(y_cell)
                except ValueError as exc:
                    raise ValueError(f"Nonnumeric vGP coordinate at row {line}, pair {pair + 1}.") from exc
                if not math.isfinite(x) or x <= 0 or not 0 <= y <= 90:
                    raise ValueError(f"vGP row {line}, pair {pair + 1} needs |G*| > 0 Pa and 0 ≤ δ ≤ 90°.")
                low, high = min(low, x), max(high, x)
                counts[pair] += 1
        if not all(counts):
            raise ValueError("Every prepared vGP pair must contain observations.")
    return low, high


def render_vgp(source: Path, *, output_dir: Path, phase_min: int = 0) -> dict[str, Any]:
    """Render observations in source order; this route never converts or filters data."""
    low, high = _modulus_extent(source)
    # The same multiplicative gutters as the reference frequency-sweep plots.
    return render_to_dir(
        source,
        template="point_line",
        output_dir=output_dir,
        export_formats=("pdf",),
        options={
            "size": "60x55",
            "xscale": "log",
            "yscale": "linear",
            "x_min": low / 2,
            "x_max": high * 2,
            "y_min": phase_min,
            # Unlabeled headroom keeps the 90° tick and nearby 2 pt markers clear.
            "y_max": 102,
            "y_ticks": list(range(phase_min, 91, 15)),
            "y_minor_ticks": [tick for tick in range(phase_min + 5, 90, 5) if tick % 15],
            "x_label_override": RHEOLOGY_METRIC_AXIS_LABELS["complex_modulus"],
            "y_label_override": "Phase angle \\delta (°)",
            "legend_position": "auto",
        },
    )
