"""Transparent tables and human-readable methods for a TTS analysis suite."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    columns = list(dict.fromkeys(key for row in rows for key in row))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def write_plot_tables(spec: dict, destination: Path) -> None:
    for figure in spec["figures"]:
        rows = []
        for panel in figure["panels"]:
            for index, curve in enumerate(panel["series"]):
                rows.extend({
                    "panel": panel["id"], "curve": index,
                    "series": curve.get("label", ""),
                    "point_index": i, "x": x, "y": y,
                    "x_axis": panel["x_label"], "y_axis": panel["y_label"],
                    **({"y_error": curve["error_values"][i]} if curve.get("error_values") else {}),
                } for i, (x, y) in enumerate(zip(curve["x"], curve["y"], strict=True)))
        write_csv(destination / f'{figure["id"]}.csv', rows)


def write_methods(destination: Path, analysis: dict) -> None:
    text = """Example caption omitted."""
    destination.write_text(text + "\nAnalysis method contract:\n" + json.dumps(analysis.get("method", {}), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    caption = """Example caption omitted."""
    destination.with_name("Figure_captions_and_interpretation.txt").write_text(caption, encoding="utf-8")
