"""Project the existing archive curve trace to publication evidence rows."""

from collections.abc import Iterator
import json
from typing import Any


def _curve_rows(trace: dict[str, Any], stack: dict[str, Any] | None, interpolated: bool) -> Iterator[dict[str, Any]]:
    tts = trace.get("prepared_tts")
    if tts:
        yield {"record": "supplied_plan", "quantity": tts["role"], "source_sha256": tts["plan"]["sha256"],
               "sample": trace["sample"], "condition": tts.get("declared_temperature_C"),
               "notes": ("Excluded observations declared in the plan." if "excluded_points" in tts
                         else "Exclusion decisions not recorded.")}
        for item in tts.get("excluded_points", ()):
            for axis, coordinate in trace["coordinates"].items():
                raw = coordinate["original"]
                yield {"record": "excluded", "quantity": axis, "sample": trace["sample"],
                       "raw_value": item[axis], "raw_unit": raw["unit"], "row_0": item["row_index"],
                       "sheet": raw["table_selection"]["sheet"], "column_0": raw["column_index"],
                       "source_sha256": raw["sha256"], "source_label": raw["column_label"],
                       "notes": item["reason"]}
    relaxation = trace.get("stress_relaxation")
    if relaxation is not None:
        from .archive_relaxation_rows import relaxation_rows

        yield from relaxation_rows(trace, relaxation)
        return
    for point in trace["points"]:
        common = {"point_index": point["point_index"], "sample": trace["sample"]}
        for axis, origin in trace["coordinates"].items():
            raw, mapped = origin["original"], origin["mapped"]
            value = point["original"][axis]
            mapped_value = point["mapped"][axis]
            if "displayed" in point:
                plotted_value = point["displayed"][axis]
            else:
                plotted_value = mapped_value if stack is None else stack["curve"][axis][point["point_index"]]
            notes = []
            if value["value"] is None:
                notes.append("Missing source value.")
            if stack is not None and axis == "y":
                notes.append("Display-only baseline and vertical offset; mapped_value retains the scientific response.")
            if interpolated:
                notes.append("Scientific point; interpolated line coordinates are listed separately.")
            yield {**common, "record": "coordinate", "quantity": axis, "source_sha256": raw["sha256"],
                   "sheet": raw["table_selection"]["sheet"], "row_0": value["row_index"],
                   "column_0": raw["column_index"], "source_label": raw["column_label"],
                   "raw_value": value["value"], "raw_unit": raw["unit"],
                   "mapped_value": mapped_value, "mapped_unit": mapped["unit"],
                   **({} if interpolated else {"plotted_value": plotted_value, "plotted_unit": mapped["unit"]}),
                   "display_policy": stack["stack"] if stack is not None else "pchip" if interpolated else None,
                   "operation": json.dumps(mapped["transforms"], ensure_ascii=False),
                   "notes": " ".join(notes)}
        if point.get("temperature_C") is not None:
            yield {**common, "record": "acquisition_condition", "quantity": "temperature",
                   "raw_value": point["temperature_C"], "raw_unit": "°C"}
        if "supplied_y_error" in point:
            yield {**common, "record": "supplied_uncertainty", "quantity": "y_error",
                   "plotted_value": point["supplied_y_error"], "plotted_unit": trace["coordinates"]["y"]["mapped"]["unit"],
                   "notes": "Supplied symmetric uncertainty; not inferred to be SD."}


def _interpolated_rows(context: dict[str, Any], projection: dict[str, Any]) -> Iterator[dict[str, Any]]:
    settings = projection["interpolation"]
    operation = json.dumps(settings, ensure_ascii=False)
    common = {**context, "record": "display_coordinate", "mark_id": projection["mark_id"],
              "display_policy": settings["method"], "operation": operation}
    curve = projection["curve"]
    for index, point in enumerate(zip(curve["x"], curve["y"], strict=True)):
        gap = None in point
        for axis, value in zip(("x", "y"), point, strict=True):
            yield {**common, "quantity": axis, "display_point_index": index, "plotted_value": value,
                   "plotted_unit": projection["units"][axis],
                   "notes": "Display gap; not an observation." if gap else "Display coordinate; not an observation."}
