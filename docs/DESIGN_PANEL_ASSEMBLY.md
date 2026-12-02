# Local panel assembly

Approved scope: select existing figures across projects, add images/diagrams,
arrange whole panels in a physical grid, and export a reproducible figure.
The base is `41f3f88f94f2a76f0ce3d74eb9a3f40f19e4f36b`.
Its original Mac full passed 4,598 tests; its Ubuntu performance font gate and
incomplete access capture remain separate open issues.

## Owners and authority

`panel_assembly/model.py` and `history.py` own a closed versioned layout document,
local operations and undo/redo. All save callers delegate to `storage.py` for
revision checks and publication under one kernel-held directory-inode lease.
They call the existing `plot_layout` physical solver. Spans and empty cells are
an explicit additive capability; existing figure contracts retain their defaults.
Manuscript grids may supply positive relative row_weights and column_weights.
They allocate the available millimetres after gaps, before the solver's existing
label/decoration space. Absent weights keep an old equal grid or preserve existing
weights on an unchanged axis. When resizing a weighted axis, supply one new
weight per cell on that axis or explicitly pass null to reset to equal sizing.
Named-page set_grid and full archive-save share that rule. Null is an edit
instruction, not an archived layout field.
The layout stores source references/bindings, never another copy of plot science.

The lease closes on success, exception or process death. Stage creation, actual
JSON writes, publication and cleanup use held directory descriptors; exchanging
the parent pathname refuses publication and cannot write staged layout bytes to
the replacement directory. Layouts in one directory intentionally serialize.
A persistent versioned `.assembly-lock` fence excludes old O_EXCL writers; it
does not own the lease and is not deleted on PID/age guesses. Unknown historical
markers remain refused with explicit Save As available. This replaces the old
stale-lock lifecycle, while retaining previous-file and revision-conflict guards.

`panel_assembly/sources.py`, `native.py` and `export.py` own current source
capture, native physical reflow and mixed vector/raster delivery. Legacy panels
retain exact saved VSZ authority. Managed panels retain semantic document,
source and transform authority. Export refuses stale bindings and unsupported
reflow instead of stretching a scientific PDF. Cropping belongs to image panels
and never rewrites original image bytes. Scientific text remains native text at
its prescribed point size; the composite places native PDFs at physical 1:1.
Original and reflowed editable native sources accompany the editable layout.

`panel_assembly/service.py` exposes layout selection, placement and export
through CLI/MCP. The former manual workbench and its preview cache are retired.
No statistical toolkit, template system, arbitrary SVG-element editor or second
plotting backend is introduced.

## Shared Python port

All payloads are JSON-compatible dictionaries; functions raise a bounded
`AssemblyError` with a `code` attribute for invalid or stale state.

- `model.new_document(*, rows=2, columns=2, width_mm=180, height_mm=140)`
- `model.validate_document(document)` returns a validated deep copy.
- `model.resolve_document(document)` returns physical `width_mm`, `height_mm`
  and `panels`, each with `id`, `cell_mm`, `content_mm`, `label`, `label_mm`.
- `model.apply_operations(document, operations)` validates the entire batch
  before returning a new revision. Operations are closed `op` records:
  `add_panel` (`panel`), `remove_panel` (`id`), `move_panel`
  (`id`, `row`, `column`, optional `swap`), `set_span`
  (`id`, `row_span`, `column_span`), `set_grid` (`rows`, `columns`),
  `set_spacing` (`gap_x_mm`, `gap_y_mm`), `set_page`
  (`width_mm`, `height_mm`), `set_label` (`id`, `label`, null means automatic),
  `set_crop` (`id`, `crop`, normalized `[left,top,right,bottom]`),
  `replace_panel` (`id`, `source`). A panel has stable `id`, `source`,
  zero-based `row`/`column`, positive `row_span`/`column_span`, `label`
  (null for automatic) and `crop` (null or normalized image rectangle).
- A document has `kind="sciplot_panel_assembly"`, `version=1`, `revision`,
  `layout` (rows, columns, width_mm, height_mm, gap_x_mm, gap_y_mm), `panels`.
  Automatic labels follow row/column reading order. Custom labels retain case.
- `history.AssemblyHistory(document)` exposes `.document`, `.apply(operations)`,
  `.undo()`, `.redo()`, `.can_undo` and `.can_redo`.
- `model.load_document(path)` / `save_document(document, path,
  expected_revision=None)` preserve an existing file on validation/write conflict.
- `sources.capture_source(reference)` returns a frozen bound source, and
  `assert_source_current(source)` refuses source/document/version drift.
  References: `{"kind":"project","project":...,"figure_id":...}`,
  `{"kind":"managed","project":...,"plot_id":...}`,
  `{"kind":"image","path":...}`. The source owner supplies `binding`.
- `export.export_document(document, out, *, dpi=300)` returns paths/status and
  exact scientific/currentness/physical-size evidence. Output destination is
  new; export failure cannot replace an existing user package.

Native output and actual target-size QA decide support. A placement preview or
zero observed calls does not establish font portability, journal acceptance,
private-input completeness or external-client token/fee savings.

## Reference boundary

Interaction research uses polish-sci-figures at
`bc777f283b2e32d678fc93976ddf901fdf74383a`, especially panel selection, grid
movement and saved layouts. Its roughly 636 KB studio is not transplanted.
The upstream concept attribution is retained below.

## Implementation and limits

`compose capabilities`, `new`, `inspect`, `apply`, `export` and `export-pdf`
share `service.py` with the MCP assembly tools. Complete layout batches validate
before save and bind the expected revision; laying out panels does not start the
renderer or call a model. Historical `compose open` reports
`manual_composer_retired` without opening or changing the layout. See the
[active assembly guide](../skill/references/panel-assembly.md) for current operations.

Default gaps are the existing composition contract's 6 mm. Outer letters are
7 pt bold, measured in the reserved band, with an explicit PDF Base14 Helvetica
Bold fallback. Custom letters are printable ASCII, maximum 16 characters; null
means automatic and empty hides the letter. Native scientific labels retain
their original font/text contract. Native PDF canvas rounding may underfill its
allocated box by less than one point; the manifest records actual mm and scale
1.0. No scientific page or glyph is rescaled to fill that rounding remainder.

Legacy layout-relative typography is outside the reflow contract: native settings
that would change prescribed physical font or stroke sizes on canvas resize
are rejected rather than rewritten.

Versioned source references need original roots for later layout re-export.
Copied original/reflowed native files and imports remain manually editable when
relocated. File leases and session-bound original bytes refuse stale writers;
there is no kernel CAS guarantee against an external editor writing after the
last source check. Runtime, scientific QA, cross-machine fonts, human usability,
journal acceptance and external-client cost remain independent claims.

Conceptual interaction attribution: polish-sci-figures, Copyright (c) 2026
Wenting Zhou, pinned commit above, MIT notice preserved in
[POLISH_SCI_FIGURES_MIT.txt](licenses/POLISH_SCI_FIGURES_MIT.txt). No upstream
studio code or its statistical/template toolkit was transplanted.

## Standalone project-file pilot

Do not pass a `.sciplot` to the directory-backed `managed` reference: its
unpacked Store has no persistent host path, and the full-package native copy
path is not valid for it.

The PDF-only pilot used the existing read-only archive scope, managed
scientific reflow and physical layout without converting sources to image
references. Two different saved figures (wind and synthetic thermal data)
produced a 202 × 100 mm, one-page vector PDF at 1:1 native placement.
Both panels passed target-size publication QA, the final page contained
225 vector drawings and no raster images, and both a/b labels and the axis
text were recoverable. Export took about 11 s locally. Rendering succeeded
with the synthetic input removed. The export left both input archives
unchanged. After an intentional saved revision change, the original selection
was refused without publishing a new PDF or changing the prior result.

## One editable layout in a standalone project file

Use `plot open PROJECT.sciplot --figure EXACT_PLOT_ID --json` to read each saved
figure’s `project_id`, `plot_id`, `revision`, `scientific_hash` and
`presentation_hash`. Supply those five exact fields as the panel source’s
`binding`, with `source.kind` set to `archive_figure`. A spec contains a
`grid` object (`rows`, `columns`, `width_mm`, `height_mm`, optional
`gap_x_mm` and `gap_y_mm`) and a `panels` array. Each panel contains
`id`, `source`, zero-based `row` and `column`, with optional `row_span`,
`column_span` and `label`.

```sh
sciplot compose archive-save PROJECT.sciplot --spec @layout.json --plan
sciplot compose archive-save PROJECT.sciplot --spec @layout.json
sciplot compose archive-inspect PROJECT.sciplot
sciplot compose archive-export-pdf PROJECT.sciplot --expected-revision 0 --out Figure.pdf
```

The JSON spec is input to the operation, not part of the deliverable.
`archive-save --plan` resolves placement and verifies tokens without writing
or rendering. The first save creates layout revision 0. To replace it, submit
the complete layout with `--expected-revision` set to the revision returned by
`archive-inspect`. The MCP `sciplot_compose` tool accepts the same actions and
shape (`project_file` instead of `layout`, `grid` and `panels` at request root,
`plan_only` to preview, `expected_revision: null` on first save).

The layout is one Store member of the project file, not a sibling file. Saving
the layout changes the container, not the figures. It stores no archive hash or
host path as a source dependency, so moving the project file does not break its
internal bindings. If a saved figure changes, inspect identifies the stale
panel and its current figure token. Replacing the binding requires an explicit
layout save; exporting never picks a newer figure or overwrites an existing
PDF. The vector PDF is a derivative; the project keeps the native figures and
editable placement. Saved-page composition does not support sources in other
project files, historical-revision re-export, or the full portable package.
The directory-backed and image/PDF composition routes remain separate.

In the native editor, **View paper pages** reads the list and selected layout
from one verified archive generation. Switching to another saved page reads
that page from the same generation, or refreshes both the list and selection
if another client saved in the meantime. A stale panel stays visible with
its source revision and has to be reviewed before export.

Same-archive PDF export generates each scientific panel in one native job:
it saves and reloads a private VSZ, checks exact native scientific and layout
fidelity against the canonical IR, then paints the vector PDF from that same
audited native model. It does not generate a preview PNG or treat an existing
user VSZ as a generated panel. The render admits only one exact IR and one
unused PDF path; page publication still checks the saved source revisions and
publishes the complete output without overwriting another file.

### Submit a saved page with Source Data

The native editor has one **Export page** action. Choose a PDF file or a new
delivery folder for TIFF, PDF + TIFF, PDF + Source Data, or all three. Cancel
before choosing a destination to leave the project and files alone. A revision
conflict leaves no output and reopens the selected page for inspection.

`sciplot compose archive-export-source-data paper.sciplot --page main --expected-revision 2 --out submission`
creates **Figure.pdf** and **Source Data.csv** together in a new folder.

For a full-page 300 dpi TIFF as well, pass `--formats pdf,tiff_300,source_data`;
for TIFF alone, pass `--formats tiff_300`. The MCP request uses a `formats`
array with the same names. The list must be nonempty and unique, and
`source_data` requires `pdf` so every row names a delivered PDF. Omit the
list for the original PDF-and-CSV behavior. `archive-export-pdf` still
writes a single vector file without a destination folder. The TIFF is RGB
and losslessly LZW-compressed, rasterized at 300 dpi from the same full
audited vector page, including the layout margins, labels and vector text.
It is not a screenshot or a second native rendering. The receipt exposes
the page's pixel dimensions, physical dimensions and the PDF hash used for
rasterization. The selected files publish together only after completion.

The CSV identifies the page revision,
panel, plot revision, scientific hash and SHA-256 of the actual PDF. It includes only the selected page:
ordinary measured curves give original zero-based row/column, values and units. For stacked FTIR
curves, `mapped_value` is the unchanged scientific response and `plotted_value` is the exact native
coordinate after the recorded display-only baseline and offset (`display_policy`). For PCHIP,
`coordinate` rows retain the original and scientifically mapped values; the exact native line
instead appears in separate `display_coordinate` rows with the mark ID and zero-based display
index, including gaps. These rows aren't measurements and have no original row/column or source
hash. The figure-level `--plotted-csv` export still gives the bound scientific columns. Supported
replicate groups distinguish observations, excluded missing cells, mean, sample SD and n. Prepared TTS
rows use the saved shifts, not a new fit. Unrecorded provenance is marked missing, never read from pixels.
For an external panel the CSV gives its embedded asset digest and type. An optional `citation_doi` in
the `archive_asset_import` binding records a user-supplied reference for that specific placement; a
filename is not a citation. The package doesn't include raw workbooks, private paths or the project file.
Existing folders and previous submissions are never overwritten. PDF-only and plotted-data exports
keep their existing meanings.
For prepared TTS, an optional per-series `transform_ledger.series[figure][series].excluded_rows`
holds `{"row_index": 5, "reason": "Outside the declared fit window"}` entries. These must identify
distinct unplotted measurements from that very series' source interval. The export records their
original coordinates and declared reason. Gaps in selected rows alone are not exclusions.

### Reuse a sample style across a paper

Use `sciplot project publication-style paper.sciplot --request style.json --json`.
Use this on saved Managed ordinary XY and native rheology frequency-sweep figures. The request selects
**plot IDs**, not page positions or legend labels. Use the full saved sample identity: if a frequency
sweep stores `E2 · 210 °C`, do not use `E2` to match every temperature. Missing results list the exact
available identities.

```json
{"plot_ids":["plot:one","plot:two"],"sample":"E2",
 "style":{"color":"#4433aa","width_pt":1.25,"marker":"diamond","marker_thin_factor":4},
 "font_size_pt":6,"pages":{"main":{"width_mm":95},"supplement":{"width_mm":172,"height_mm":98}}}
```

Preview is read-only. Inspect each matching series, missing sample and selected panel, then pass the returned
`apply_request` to the same command. The current generation and exact choices must still match. Line/marker
fields override that sample only; the optional whole-point font size is a figure default on matching figures, so explicit
axis/legend font overrides survive. Marker thinning never removes data rows. Pages are optional: only named
pages are rebound and resized. An unselected page pinned to an older revision remains untouched, and is
reported as stale if you subsequently try to export it. Use archive-export-pdf with a **new PDF path**.
An ambiguous sample, stale selected panel or native layout QA failure leaves the original archive unchanged.


## Review and publish one saved-page draft

Use the exact `project_id` and current `generation` from `project_open`,
then an `archive-review` request. Its `edit` is one closed
`archive-apply` batch (`page_id`, `expected_revision`, `operations`)
or full `archive-save` layout (`expected_revision`, `grid`, `panels`).
Select the output formats before rendering; source data requires PDF. For CLI,
put `expected_project_id`, `expected_generation`, `edit` and `formats`
in `draft.json`, and use:

```bash
sciplot compose archive-review PROJECT.sciplot --request @draft.json --json
sciplot compose archive-confirm PROJECT.sciplot --project-id PROJECT_ID --review-id REVIEW_ID --mode apply --out NEW_FOLDER --json
```

The review returns the actual vector/mixed page PDF, panel evidence and its
exact SHA without changing the archive. If a scientific panel cannot print
in its allotted space, the review rejects the draft and identifies the panel.
Inspect that PDF before approval. `apply` saves one page; if `out` is selected,
publication uses the same PDF bytes and matching optional 300 dpi TIFF and
Source Data. If saving succeeds but delivering does not, the receipt says
the page was saved. Use read-only `lookup` after a lost result, or `publish`
to ask for an output from the same saved review. Repeating `apply` does not
write again or publish a new destination. `cancel` discards the private
review, not any saved page. Reviews are short-lived local artifacts;
later delivery from the project uses the normal saved-page export.

The same actions are available on `sciplot_compose`. Do not pass a PDF path
or a user-computed render hash into confirmation, only the returned review ID.
`archive-save --plan` is still metadata-only, and direct unreviewed writing
does not certify native print readiness.

### Inspect or reuse a saved manuscript plate

`archive-preview` is an inspection, not a draft or export. For a named
saved page, give its exact page revision and the project ID and generation. In
the editor, **查看已存印刷版面** toggles between the actual native page and the
panel positions. It does not save or refresh any figure binding.

```bash
sciplot compose archive-preview PROJECT.sciplot --page main --project-id PROJECT_ID \
  --expected-generation GENERATION --expected-revision 2 --json
```

Current matching sources remain the default. To reproduce a saved plate
with an older retained plot revision, explicitly add
`--source-policy exact_saved_bindings`, including on a named page export with
the same project, generation and page guards. This uses what that saved page
actually binds, not the latest figure or a previous revision of the page
itself. The editor exposes the equivalent opt-in before viewing or exporting.

To keep the first plate while preparing a revision, start a normal
`archive-review` with this `edit` and the observed project generation:

```json
{"action":"archive-apply","page_id":"response","expected_revision":null,
 "operations":[{"op":"duplicate_page","source_page_id":"main","source_revision":2,
                "name":"Response to reviewers"}]}
```

Review and confirm the copy as usual; no source is refreshed implicitly.
Fork from a page with current valid bindings. Later deliberate rebinds on
one page do not update the other page or its selected output.

### Copy just one stored page to an independent editable project

This is separate from duplicating a page inside the open project and from
exporting its PDF. In Paper Pages, select the stored page, then choose
**将此已存版面另存为项目**. It copies only this page, its exact figure revisions
as new editable figures, and the selected complete originals and embedded
media. A crop does not remove bytes outside the visible region. Review the
actual file disclosure before approving; there is no redaction or sharing.

Use `archive-inspect` for the stored page ID, revision, project ID and
generation. Use the existing Save As action to plan one local copy:

```json
{"page":{"page_id":"main","expected_revision":2}}
```

Pass that JSON file to `sciplot project save-as-file PROJECT.sciplot
--project-id PROJECT_ID --expected-generation GENERATION --out NEW.sciplot
--selection selection.json --json`. After reviewing the returned disclosure,
repeat the same command with its `--approve-plan` ID. Official Daily uses
the existing `sciplot_project_file_save_as` tool and exact `apply_request`.
Current matching bindings are the default. Opt in with
`source_policy: "exact_saved_bindings"` inside `page` (or the existing
saved-binding checkbox in Paper Pages) to copy the retained original
revisions explicitly. This does not rebind the source page.
