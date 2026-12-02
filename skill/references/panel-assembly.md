# Arrange existing figures and images

Use the AI client with the existing local composition commands. Panels may be
saved figures across projects, PNG/JPEG, single-frame TIFF or one-page unencrypted
PDF diagrams. The saved layout owns placement, grid spans, mm spacing, crop and
panel letters. Replacing a source keeps placement and explicitly captures its
current version; export refuses stale references rather than silently rebinding.
The manual workbench is retired. Historical `compose open` returns a nonzero
`manual_composer_retired` result without opening or changing a layout.

For AI layout intent, read `compose capabilities --json` once, then use the
closed operation contract with the returned revision:

```bash
skill/scripts/sciplot compose new /absolute/layout.json --rows 2 --columns 2 --width-mm 180 --height-mm 140 --json
skill/scripts/sciplot compose apply /absolute/layout.json --expected-revision 0 --operations @/absolute/operations.json --json
skill/scripts/sciplot compose inspect /absolute/layout.json --json
skill/scripts/sciplot compose export-pdf /absolute/layout.json --out /absolute/assembled.pdf --json
skill/scripts/sciplot compose export /absolute/layout.json --out /absolute/new-package --dpi 300 --json
```

`operations.json` is an array, for example:

```json
[{"op":"add_panel","panel":{"id":"micrograph","source":{"kind":"image","path":"/absolute/SEM.tiff"},"row":0,"column":0}},{"op":"set_spacing","gap_x_mm":6,"gap_y_mm":8}]
```

Project references identify the saved project and exact figure ID. Managed
references identify the canonical document root and exact plot ID. The local source resolver selects the correct authority. An attempted legacy reference
to a canonical ManagedPlot returns its managed reference without converting it.
Source versions are captured locally on add/replace. Ordinary layout operations
read no scientific source and call no model. MCP exposes the same owner through
`sciplot_compose_capabilities` and `sciplot_compose` (new/inspect/apply/export/export-pdf).

Choose `export-pdf` for a diagram/image-only layout and a single new PDF file.
PDF diagrams stay vector and use the same physical cells, labels, rotation and
crops as the full package. Visible PDF markup and form appearances become
static page marks in both outputs; hidden marks and interactivity do not carry
over. When an annotation cannot be flattened safely, use a separately flattened
PDF copy. For unapplied redactions, apply them in that copy before selecting it.
Existing TIFF/PNG/JPEG panels remain raster. This route
checks frozen sources but writes no TIFF, manifest, layout copy or source copies.
Choose `export` for saved scientific plots or a complete delivery package.

Legacy VSZ remains the visual authority. Managed semantic documents, sources and
transforms remain authoritative; absent native caches are rebuilt in temporary
storage. Supported simple native Cartesian panels reflow at the allocated mm
size and retain data, axis ranges and point typography. Unsupported geometry,
layout-relative typography, impossible margins, clipped scientific text or legends stop export. Resize the
layout or repair that source through its existing editing route. Never stretch
a scientific PDF to make it fit. A relative physical-style refusal identifies the
exact panel and native setting/value. In the original plot change that font or
stroke size to fixed pt, Save, then choose the current source version (or
explicitly replace the reference) and retry export. SciPlot does not rewrite it. A source preview is display-only and may show
a figure whose requested export size fails native QA.

The new export directory contains PDF/TIFF, saved layout, manifest, source copies
and editable native files. Keep original source roots for layout re-export;
native VSZ/import copies retain their represented state; relocated layout
references are not automatically rebound. Custom outer panel letters use up to
16 printable ASCII characters (empty hides, null means automatic); scientific
labels inside plots retain their existing text contract. Font portability and
journal acceptance require their own evidence. Original files stay unchanged.

## Named paper layouts in one .sciplot

In the native editor, **查看稿件版面…** opens saved pages in the same
project. Use **新建版面…** to set its size and add the first saved figure,
**添加原图…** to fill a cell, or **移动或交换面板…** to move the selected
panel. The native editor and command tools share the same page IDs,
bindings and revisions. **导出 PDF 和源数据…** writes a new folder containing
the exact page PDF and its matching Source Data CSV without altering the project.

Use `archive-list` to see the saved page names and which figure placements
need review. Choose the exact page ID, then inspect that page. The old
unnamed layout remains available as `default` without migrating the project.

```bash
skill/scripts/sciplot compose archive-list PROJECT.sciplot --json
skill/scripts/sciplot compose archive-inspect PROJECT.sciplot --page fig3 --json
skill/scripts/sciplot compose archive-apply PROJECT.sciplot --page fig3 \
  --expected-revision 0 --operations @changes.json --json
skill/scripts/sciplot compose archive-export-pdf PROJECT.sciplot --page fig3 \
  --expected-revision 1 --out Figure-3-revised.pdf --json
```

To create a named page, omit `--expected-revision` and begin the operation
list with `create_page` and its name and physical grid. `add_figure` takes
the exact local plot ID instead of making you copy the full revision binding.
For a stale placement, use `rebind_figure` with its panel ID and the current
plot revision. To pin the exact content you observed (including across
copies with the same IDs and revision number), pass its
`expected_figure_binding` with project and plot IDs, revision, scientific
hash, and presentation hash to either operation. This updates only that
placement and never silently updates another page using the same plot.
Read the resulting page revision before
exporting. Write a new PDF; do not overwrite an earlier delivery. A stale
placement on a different page does not prevent exporting the selected current
page. MCP uses the same actions through `sciplot_compose` with `page_id`
and `expected_revision: null` when creating a page. If you are resuming from an open or queued request, pass its `expected_project_id` (CLI `--project-id`) so a different file at the same path is rejected before saving or exporting.

## Native figures in the same .sciplot

For one layout saved in the project file itself, use the `archive-*` actions
instead of an external layout filename or the directory `managed` reference.
Read each figure with `plot open PROJECT.sciplot --figure EXACT_PLOT_ID --json`.
Bind the returned `project_id`, `plot_id`, `revision`, `scientific_hash`, and
`presentation_hash` under each panel’s `source.binding` with
`source.kind="archive_figure"`. Use `compose capabilities --json` for the closed
grid and panel fields. The spec contains `grid` and `panels`.

```bash
skill/scripts/sciplot compose archive-save PROJECT.sciplot --spec @layout.json --plan
skill/scripts/sciplot compose archive-save PROJECT.sciplot --spec @layout.json
skill/scripts/sciplot compose archive-inspect PROJECT.sciplot
skill/scripts/sciplot compose archive-export-pdf PROJECT.sciplot --expected-revision 0 --out Figure.pdf
```

The first layout is revision 0. When replacing it, supply the inspected
`--expected-revision` to `archive-save`. If a figure changed, inspect reports
its stale panel and current token; bind that new token only when explicitly
updating the layout. Export verifies exact current figures and writes only a
new PDF, never an existing PDF or the project file. The same requests are
available through `sciplot_compose`. Cross-file and historical-revision
references are not supported in this mode.

For an embedded PNG, JPEG or single-image TIFF, use `{"op":"set_crop",
"id":"photo","crop":[0.12,0.25,0.88,0.82]}` with the exact panel ID. The
coordinates are left, top, right and bottom in the displayed orientation,
from 0 to 1. Use `"crop":null` to show the whole image again. The crop is only
a placement: the original bytes stay in the project and remain available to
other pages. The PDF receipt records source SHA, the oriented pixel rectangle
and its effective pixels per placed millimetre. That density is not a microscope
calibration; inspect any original scale bar before delivery. Native scientific
plots and embedded vector PDF diagrams cannot be cropped in this mode.
