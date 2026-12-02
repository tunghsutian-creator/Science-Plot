# Regular scalar heatmap: one editable project file

Bind one original long-form CSV, TSV or XLSX worksheet. Inspect actual physical columns and rows before choosing X, Y and Z. Use `sheet: null` for CSV/TSV or the exact named worksheet for XLSX. The whole workbook is saved byte-for-byte; only the selected physical rows and columns are plotted. This is a measured regular grid, not a matrix workbook, contour or interpolated image. Formulas and explicit errors in the selected measurements are refused rather than treated as missing values.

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
- Provide exact finite, equally spaced cell centers on each axis, at least two each. Each axis center must appear in the original coordinates. An unobserved X/Y combination and a recorded row with blank Z are distinct; neither receives a color. Zero is an observation. Duplicate pairs, nonnumeric data, unmatched or irregular centers are rejected.
- The default linear color range is the minimum to maximum of finite Z. For constant Z or for comparing two plots on the same scale, set `heatmap.color_range` explicitly in the measured Z unit. Color limits affect only the color encoding, not saved numbers. For a saved plot, change only the color interval through Edit Current Figure or a reviewed `scalar.color_range` intent against the exact scalar mark ID and full current revision token. Set two finite increasing literal endpoints in the existing Z unit; review the actual candidate and apply only the returned approved request.
- Use `project_file` only for a new file. To add one independent heatmap to an existing project, replace that field with `append_to` and the current `expected_generation` from `project_open`. Save creates or appends an editable figure, includes the original input, and exports nothing.
- Open the selected `.sciplot` figure in the editor or with `project_open` / `plot open`. Use its exact plot ID and `revision_token` for selected PDF, 300 dpi TIFF, or plotted CSV handoff to a fresh directory. In a saved paper page, Source Data is opt-in for selected scalar panels. The CSV includes the original observed rows in source order with blanks and zeros preserved, mapped column roles and units, and the exact source hash in the handoff receipt. If original column labels repeat, identify columns by position and the ordered `column_ids` in the export receipt, not by header text. It does not fabricate records for unobserved pairs. For independent editing use the `.sciplot` file; standalone VSZ is not supported for this scalar route.

## Inspect an exact saved cell

In the editor, select **标量图 → 读取封存单元格**. The same inspection is
available on a saved historical revision. Choose the zero-based grid row and
column. A measured zero, a physical origin row with blank Z, and a cell
combination with no observation are different. The color input can be clipped
to the selected display interval without modifying original Z.

For CLI, obtain the mark ID, project ID, and full exact revision token from
`plot open`, then use:

```bash
sciplot plot open Study.sciplot --figure PLOT_ID --project-id PROJECT_ID \
  --revision-token token.json --scope scalar_cells --target-id MARK_ID \
  --cell-window 0 2 0 3 --json
```

The four bounds are half-open, zero-based grid row start/end and column
start/end, up to 100 cells. Omit them for verified field metadata only.
Official Daily uses the existing `sciplot_project_open` with
`description.scope: "scalar_cells"` and optional `cell_window` containing
`row_start`, `row_end`, `column_start`, `column_end`. The query returns only
the bound cells and their exact source witness, not workbook contents or a
new rendered artifact.
