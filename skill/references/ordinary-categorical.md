# Original categorical tables

Use the ordinary `task start` request for categorical data without assigning an
experimental rule. Choose a new editable `project_file` or append using
`append_to` with the current `expected_generation`. Explicit `out` or a saved
directory task continues to use the compatibility delivery. The program reads original cells; do not transcribe arrays,
prepare another table or construct a FigureTemplate.

Start with known intent and the original file:

```json
{"version":1,"action":"create","source":"/absolute/original.xlsx","project_file":"/absolute/Figure.sciplot","categorical":{"mode":"given_values"}}
```

```sh
sciplot task start --request REQUEST.json --task-dir TASK --json
```

The returned source-bound question supplies original worksheet/row evidence and
the current response schema. Reply with `expected_question_id` and complete
`categorical` choices in the same task. Indices are zero based; `data_end_row`
is exclusive. Select `table_selection`, `sample_column`, optional
`condition_column`, and `value_columns` containing original `column_index`
and optional series display `label`. The program binds `source_sha256`.

Use existing `metadata_confirmations` to declare missing quantity or units with
the source file hash, target sheet and column, and exact source-cell or user
statement evidence. Existing conflicting facts remain errors; confirmations
never convert measurements. Multiple value columns on one axis require the same
stated unit. Select one original file/table per figure.

`given_values` uses the existing point-line template and requires one provided
value per included sample, condition and value column. It adds no error bars or
replicate aggregation. For repeated long-form measurements select
`mean_sample_sd` or `mean_sample_sd_n`: the existing bar template calculates
arithmetic mean and sample SD (ddof=1), requiring at least two valid values in
each group. The `_n` mode also delivers the source-bound audited summary CSV.
No count or statistic is inferred from a display label. The separate
`compose archive-export-source-data` operation reports the real measured cells
for an archived categorical panel. Saving the file itself does not export.

Missing replicate values require an explicit `missing_values:"exclude"`
instruction on the first request, or the returned source-bound missing-values
answer. Blank cells are never filled with zero. Nonnumeric text, nonfinite
values, incomplete identities and ambiguous given-value duplicates require
correction or clarification. For standalone given-value point-lines only,
explicit `missing_values:"exclude"` lets a physically present blank cell break
its line and suppress its marker. The blank's source row and column remain
traceable. A completely absent sample/condition row still needs correction;
the software does not fill missing combinations or interpolate across gaps.

`include_categories` explicitly selects original sample IDs. `category_order`
orders every included ID and never implicitly excludes a sample.
`condition_order` orders all observed conditions. `category_aliases` changes
display tick labels while keeping original IDs in source and statistical
evidence; aliases must remain unique. Long-form summaries currently reuse the
existing layout for one to three conditions.

New single-condition bars use the light tones of the Fig. 5b reference in both
directory and single-file projects. The first four fills are `#6F6F6F`,
`#7C9DD6`, `#DB828B` and `#75BFB6`. Paired bars keep the sample hue and
progress from light to dark. The default 60 × 55 mm panel uses bars about
2.70 mm wide for up to four samples. Bar bodies have no visible stroke.
Sample SD error bars and caps retain their own stroke. Explicit fill choices
and saved figure styles are preserved.

`series_styles` accepts an existing series label, or a long-form summary's
condition label. Given-value point-lines support hex `color`, `marker` and
`marker_fill_mode` (`filled` or `open`). Repeated-measurement bars support
explicit `color` only; marker and fill-mode requests are rejected because
summary bars have no visible raw-point markers. Both single-file and directory creation support these styles. For example, `{"label":"wet","color":"#215977"}` colors the wet bars across samples; `{"label":"wet","marker":"square","marker_fill_mode":"open"}` uses white-centered squares for a given-value series and its key.
Given-value point-lines accept `yscale:"linear"` or `"log"`; every original value
on a log axis must be strictly positive. Summary bars retain their existing
linear axis and visible zero baseline. A summary log request is rejected before
plotting, without changing its requested scale or statistical method.
For `given_values` point-lines with a native key, `legend_position`
accepts the existing inside corners or `auto`, and `legend_columns` is an
explicit integer from 1 to 12. Existing native QA still blocks clipping or
collisions; explicit placement is preserved, and default axis bounds may use
the existing bounded legend reserve. Explicit axis bounds remain fixed.
Repeated-measurement bars use a fixed legend at creation. The standalone
editor can change the represented key later. Distinct sample colors need a
key for each sample and condition. On `figure_layout_legend_no_space`,
compare `required_size_mm` and `available_size_mm` in width, height order.
Use approved shorter labels for excessive width. If the user wants colors
shared by condition, specify one color per condition through `series_styles`
at creation. Keep every observation, source identity and requested axis
range. Do not silently recolor, abbreviate or hide an entry to fit.

For a standalone file, open its exact saved figure and export that revision
separately. For the compatibility directory route, read the returned final
TIFF; cold export uses `action:"export"` and the saved `project`, or the existing
saved-work continuation. Retry a lost reply with the same task and
request; do not create a replacement project.
For a saved `.sciplot`, use `plot open FILE.sciplot --scope summary --json`
to read the exact figure's `edit_targets`. Plan an advertised edit with
`plot intent FILE.sciplot --request REQUEST.json --json` (or
`sciplot_plot_intent`), then submit the returned `apply_request` unchanged.
Axis titles and eligible series labels remain individually editable. For a categorical
figure, read `edit_targets["figure:main"].categorical_display.current`. Its
category keys are original sample IDs; series keys are original measured series
or original summary conditions, not mutable display names. Use only the fields
advertised for that identity. A point-line supports its represented marker and
fill, while condition bars support color and name, not raw-point markers.
A figure with a visible key also advertises location and column count.

Set `property:"categorical.display"`, `target_id:"figure:main"`, and pass a
sparse value. For example, `{"category_aliases":{"S00":"Control"}}` edits
only that sample's displayed tick. Include the exact project and revision token
from open. Inspect the before/after native previews before applying. To
review point-lines and summary bars together, submit the selected figures'
revision tokens and their individual typed edits in one `project style-cohort`
plan. Apply its returned request once; an invalid member saves nothing.
Pages keep their prior bindings until you explicitly rebind the selected
panels. Export an exact older appearance using its saved revision, without
restoring the project. Source Data uses original sample and condition IDs in
both versions. Do not use `task edit-context` for a standalone file.

For an existing compatibility directory project, use the
[categorical display edit route](categorical-presentation-edit.md) and keep
that same saved directory.
