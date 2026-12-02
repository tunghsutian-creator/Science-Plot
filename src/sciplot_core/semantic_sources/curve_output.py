"""Write aligned paired-curve tables for processed semantic outputs."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
import pandas as pd


from sciplot_core.semantic_sources.models import (
    CurveSeriesPayload,
)


def curve_table_frame(
    series_list: Sequence[CurveSeriesPayload], *,
    points_for: Callable[[CurveSeriesPayload], Sequence[tuple[float | None, float | None]]] = lambda series: series.points,
) -> pd.DataFrame:
    curves = [points_for(series) for series in series_list]
    max_points = max(map(len, curves))
    rows: list[list[object]] = [[], [], []]
    for series in series_list:
        rows[0].extend([series.x_label, series.y_label])
        rows[1].extend([series.x_unit, series.y_unit])
        rows[2].extend([series.sample, series.sample])
    for point_index in range(max_points):
        row: list[object] = []
        for points in curves:
            if point_index < len(points):
                x_value, y_value = points[point_index]
                row.extend([x_value, y_value])
            else:
                row.extend(["", ""])
        rows.append(row)
    return pd.DataFrame(rows)


def _write_curve_table(
    series_list: Sequence[CurveSeriesPayload], output_path: Path, *,
    points_for: Callable[[CurveSeriesPayload], Sequence[tuple[float | None, float | None]]] = lambda series: series.points,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    curve_table_frame(series_list, points_for=points_for).to_csv(output_path, header=False, index=False)
