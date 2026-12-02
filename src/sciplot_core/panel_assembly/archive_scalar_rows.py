"""Serialize only the original cells behind one verified regular scalar map."""

import json
from collections.abc import Iterator
from typing import Any

from sciplot_core.plot_document.bound_heatmap import XYZ
from sciplot_core.project_lifecycle.project_file_scalar_cells import read_scalar_witness, scalar_cell_targets

SCALAR_FIELDS = ("presentation_hash", "source_id")


def scalar_figure(document: dict[str, Any], spec: dict[str, Any] | None = None) -> bool:
    return bool(scalar_cell_targets(document, spec))


def figure_scalar_rows(session: Any, owner: Any, document: dict[str, Any], *,
                       envelope: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    witness = read_scalar_witness(session, owner, document, envelope=envelope)
    source = witness.source
    frame = {"source_id": source["source_id"], "source_sha256": source["sha256"], "sheet": source["sheet"],
             "layer_id": witness.layer_id, "mark_id": witness.mark_id, "presentation_hash": document["presentation_hash"],
             "series_label": witness.columns["z"]["label"], "record": "coordinate"}
    for point_index, (original_row, raw, display) in enumerate(witness.raw_rows()):
        for axis in XYZ:
            column = witness.columns[axis]
            value, unit = raw[axis], column["unit"]
            display_context = {}
            if axis == "z":
                display_context = {"display_policy": "linear_color_clamp",
                                   "operation": json.dumps({"kind": "regular_scalar_grid",
                                                             "color_range": witness.color_range,
                                                             "color_value": display["z"]},
                                                            separators=(",", ":")),
                                   "notes": ("Original Z cell is blank; no scalar color is measured here."
                                             if value is None else "")}
            yield {**frame, **display_context, "quantity": axis, "point_index": point_index, "row_0": original_row,
                   "column_0": column["column_index"], "source_label": column["label"],
                   "raw_value": value, "raw_unit": unit, "mapped_value": value, "mapped_unit": unit,
                   "plotted_value": value if axis == "z" else display[axis], "plotted_unit": unit}
