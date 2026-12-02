# Regular scalar heatmap: one editable project file

Bind one original long-form CSV or TSV. Inspect its actual column numbers and rows before choosing X, Y and Z. The first published path uses physical columns and a measured rectangular grid, not a matrix workbook, image, contour plot, or interpolated field. If the measurements are in Excel, check formula/error cells, then export the measured values to CSV/TSV; SciPlot does not silently use cached results.

Use `sciplot task start --request REQUEST.json --json` or send the same request to `sciplot_task_start`. Example: one file with a header row, unit row, then five records of X, Y and signal (Z); adjust all positions and measured centers to the original file.

```json
{
  "version": 1,
  "action": "create",
  "source": "/data/original.csv",
  "heatmap": {
    "table_selection": {
      "sheet": null,
      "header_rows": [0],
      "unit_row": 1,
      "data_start_row": 2,
      "data_end_row": 7
    },
    "column_indices": {"x": 0, "y": 1, "z": 2},
    "grid": {"x_values": [0, 1, 2], "y_values": [0, 1]}
  },
  "project_file": "/data/Study.sciplot"
}
```

- Column and row positions are zero-based; `data_end_row` is exclusive. Use three distinct columns. An empty cell in the designated unit row means no unit is shown, not an inferred unit.
- Provide exact finite, equally spaced cell centers on each axis, at least two each. Every listed center requires an original row. A missing X/Y combination and a recorded row with blank Z are distinct in the source; neither receives a color. Zero is an observation. Duplicate pairs, nonnumeric data, unmatched or irregular centers are rejected.
- The default linear color range is the minimum to maximum of finite Z. For constant Z or for comparing two plots on the same scale, set `heatmap.color_range` explicitly in the measured Z unit. Color limits affect only the color encoding, not saved numbers. Colorbar edits are not currently exposed; use the X/Y axis title and tick controls for already-supported presentation changes.
- Use `project_file` only for a new file. To add one independent heatmap to an existing project, replace that field with `append_to` and the current `expected_generation` from `project_open`. Save creates or appends an editable figure, includes the original input, and exports nothing.
- Open the selected `.sciplot` figure in the editor or with `project_open` / `plot open`. Use its exact plot ID and `revision_token` for a selected PDF or plotted CSV handoff to a fresh directory. The CSV includes the original observed rows in source order with blanks and zeros preserved, mapped column roles and units, and the exact source hash in the handoff receipt. If original column labels repeat, identify columns by position and the ordered `column_ids` in the export receipt, not by header text. It does not fabricate records for unobserved pairs. For independent editing use the `.sciplot` file; standalone VSZ is not supported for this scalar route.
