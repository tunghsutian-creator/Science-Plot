"""Source observations for the existing measured DMA pair authority."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_X_METRIC, DMA_TEMPERATURE_Y_METRIC
from sciplot_core.foundation.text_values import clean_text
from sciplot_core.semantic_sources.dma_sources import (
    _read_dma_temperature_series, dma_temperature_physical_role,
)
from sciplot_core.source_inspection.input_errors import SourceInputError


def dma_temperature_candidate(frame: Any, *, source: Path, sheet: str | None,
                              position: int, read_column: Callable[..., dict[str, Any]]) -> dict[str, Any] | None:
    if not any(dma_temperature_physical_role(clean_text(cell)) == DMA_TEMPERATURE_Y_METRIC
               for row in frame.itertuples(index=False, name=None) for cell in row):
        return None
    try:
        series = _read_dma_temperature_series(source, raw=frame)
    except ValueError as exc:
        raise SourceInputError("dma_temperature_source_contract_invalid", str(exc), repair={
            "action": "inspect_original_table", "source": str(source), "sheet": sheet,
            "message": "Use measured absolute temperature and exact storage-modulus columns with original units.",
        }) from exc
    blocks: list[dict[str, Any]] = []
    columns: list[dict[str, Any]] = []
    for order, trace in enumerate(series):
        measured = trace.dma_temperature_measurement
        evidence = trace.diagnostics
        assert measured is not None and evidence is not None  # established by the measured DMA reader
        header = evidence["source_header_row_index"]
        region = {"sheet": sheet, "header_rows": [header], "data_start_row": measured.start_row_index,
                  "data_end_row": measured.end_row_index}
        detected = {evidence[f"source_{axis}_unit_detection_row_index"] for axis in ("x", "y")} - {header}
        if len(detected) == 1:
            region["unit_row"] = next(iter(detected))
        pair = []
        for axis, quantity in (("x", DMA_TEMPERATURE_X_METRIC), ("y", DMA_TEMPERATURE_Y_METRIC)):
            index = evidence[f"source_{axis}_column_index"]
            unit_row = evidence[f"source_{axis}_unit_detection_row_index"]
            column = read_column(frame.iloc[:measured.end_row_index], index, header,
                                 None if header == unit_row else unit_row, measured.start_row_index)
            pair.append({**column, "unit": evidence[f"source_{axis}_unit"], "quantity": quantity,
                         "quantity_candidates": [quantity]})
        columns.extend(pair)
        count = len(measured.rows)
        complete = len(trace.points)
        blocks.append({"block_id": f"block:{order}", "order": order, "sample": trace.sample, "label": trace.sample,
                       "columns": pair, "column_indices": [column["column_index"] for column in pair],
                       "data_start_row": region["data_start_row"], "data_end_row": region["data_end_row"],
                       "point_count": count, "table_selection": region, "time_column": None, "time_columns": [],
                       "temperature_columns": [pair[0]["column_id"]], "response_columns": [pair[1]["column_id"]],
                       "segments": [], "source_interval": None,
                       "dma_temperature_measurement": {"sample_position": measured.sample_position,
                           "physical_row_count": count, "finite_pair_count": complete,
                           "missing_pair_count": count - complete, "original_x_unit": pair[0]["unit"],
                           "original_y_unit": pair[1]["unit"]}})
    if not blocks:
        return None
    first = blocks[0]["table_selection"]
    extent = {**first, "data_start_row": min(block["data_start_row"] for block in blocks),
              "data_end_row": max(block["data_end_row"] for block in blocks)}
    return {"candidate_id": f"table:{position}", "sheet": sheet, "table_selection": extent,
            "columns": columns, "blocks": blocks, "ambiguities": [], "format": "dma_temperature_pairs"}
