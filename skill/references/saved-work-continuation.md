# Find and continue saved work

Use this when the original source or saved project may have moved, been renamed,
or been copied. Keep the existing exact-path `task find SOURCE --json` behavior
for known historical creation receipts.

The additive public adapters use:

```bash
sciplot task find SOURCE --search-root PROJECT_OR_DATA_FOLDER --json
sciplot task continue SOURCE --search-root PROJECT_OR_DATA_FOLDER --json
sciplot task continue SOURCE --search-root FOLDER --target EXACT_RESULT_TARGET --json
```

Repeat `--search-root` for a small set of known folders. No global filesystem
scan or persistent index is created. Each search visits at most four descendant
levels and 2,000 entries, and stops descending inside a recognized saved
authority. Incomplete searches and invalid records remain explicit. `--limit`
changes only the displayed result count; it does not remove ambiguity.

The source hash only filters candidates. A candidate identifies its saved
request, figures, native/specification hashes, scientific-source state and any
historical task. A known stale source, visible-edit recovery or foreign delivery
owner can retain a blocked candidate before semantic evaluation. In that case
`semantic_documents_evaluated=false` does not certify a semantic revision or its
currentness, and does not authorize editing. A potentially usable candidate must
still pass the complete current-authority checks. A filename or similar title
cannot bind a project. Multiple projects, including identical copies, require an
exact target selection.

Without `--search-root`, `task continue SOURCE` also checks standalone
`.sciplot` files directly beside the source, not its subfolders. Within a
searched folder, a standalone file matches an ordinary source file only when a
saved figure binds its exact sealed bytes. The original source can
be offline. Use the returned `project.open` arguments; pick an exact figure in
a multi-figure file. This does not replace or rebind the sealed source.

Ordinary projects may retain original raw snapshots in their existing
`study_model`, with a prepared directory as `input`. A copied or renamed external
file can match that exact raw-file seal. Continuing uses the preserved recorded
raw and prepared sources; it does not replace them with the file used to search.
When an exact historical source path has different bytes, the search reports a
source revision rather than treating the older saved plot as that new data.
For a confirmed column mapping, the original source seal remains distinct from
the effective table seal in the FigurePlan; both retain their own currentness
checks.

`task continue` reads the selected current authority again and rechecks the
search source after the final authority read. If that input changes, disappears
or becomes a symlink, `source_changed_during_continuation` requires a fresh find;
it returns no obsolete editing arguments. For a LegacyPlot it
uses the saved VSZ, actual native inspection and the existing native scientific
audit. It returns a current `task.start` edit request template and `task.style`
target arguments. Fill the template's operations with the authorized edit; the
existing preview, acceptance, revision and export owners perform the change.
An older Legacy semantic revision can remain stale after legitimate native saves. Discovery
may establish saved-VSZ continuation from a complete applied edit chain, checking
each reviewed identity, native/spec archive and unchanged source baseline. It
reports that evidence separately and leaves that revision unchanged. Attached
semantic evidence comes from the current project generation; an obsolete physical
shadow cannot replace a missing or invalid attachment.
Missing, pending, tampered or discontinuous history cannot establish that bridge.
For a ManagedPlot it checks the sealed head, canonical model, complete recorded
input closure and pending transaction, then returns `plot.open` arguments for
the existing document editor. Missing disposable native artifacts retain
semantic authority and are rebuilt by the existing export owner.
If only the selected original source file has changed bytes at its recorded path,
continuation returns `plot.open --scope summary` for the same saved figure. Its
summary points to the existing `source.sha256` review. Inspect and authorize the
change there before editing or exporting.

An exported delivery is separately identified as a snapshot unless the existing
launcher owner proves its canonical project binding. Modified visible copies or
extra native documents require visible-edit recovery. A copied project still
pointing to another project's bound delivery is blocked, so its later export
cannot silently overwrite the original handoff.

Missing/stale scientific files, external native saves, copied ManagedPlot roots
with original absolute bindings, malformed paths, symlinks, incomplete receipts
and uncertain tasks fail closed. Studio source-revision guidance uses the existing
`update_source` request. That owner may require restoration of missing raw or
prepared evidence before it can create a valid review. Discovery never rewrites
old task/project paths, imports an unbound snapshot, replays a historical apply,
or recreates an absent project.

`status=current` on continuation identifies a current editing authority. It does
not certify delivery readiness: `ready_to_use` remains null and
`readiness_evaluated` remains false.

## Follow up on the same saved figure

For “change the last figure,” keep the selected figure's `saved_witness` from
its confirmed continuation. Give it unchanged to `sciplot_task_continue` with
the previously authorized `search_roots` when those locations still apply. No
need to ask for an original data path, scan additional folders, or recompute
the data. The witness binds the project, exact figure revision, and the archived
original. Choose a witness that actually applies to the requested figure; a PDF
or a dangling old creation receipt isn't another editable target.

A result may carry both an original file SHA-256 and a receipt tree hash. They
identify different objects and aren't expected to match. The location can be
offline while the matching archived original is available. Preserve an explicit
historical selection as read-only; do not switch to the new head or assume
that different live source bytes have already been accepted. Do not choose
between genuinely competing editable copies without evidence from the user.

Use the returned next action rather than repeating discovery or reading the
same exact saved figure again. Apply only the user's requested revision and
export only the requested figure/artifacts. Source Data are the literal bound
rows used by the selected figure, with the exact original-file and PDF hashes,
not an arbitrary choice between source digests or a copy of the whole original.

## Copy a diagnostic summary

Use `sciplot task continue SOURCE --search-root FOLDER --shareable-diagnostic`
to print only the copyable diagnostic JSON instead of the detailed result.
It reports the continuation status, a known reason code, and a next step
without paths, figure or sample names, values, or local diagnostic contents.
The command does not create a report file or send anything. Copy the JSON if
you choose to share it; keep the ordinary result and terminal log local.

## Adapter integration

`sciplot_core.task_saved_work.find_saved_work(source, search_roots=..., tasks_root=..., limit=...)`
implements the bounded additive find entry. With no `--search-root`, retain
`task_discovery.find_tasks` for backward compatible exact-path find. The default
continuation scopes are the source-adjacent named workspace, delivery, task
history and `.sciplot_documents`, not their entire parent directory.

`continue_saved_work(source, search_roots=..., tasks_root=..., target=..., figure_id=...)`
implements the continuation entry. CLI and MCP adapters should convert wire
paths to `Path` and forward the exact returned arguments to their existing
owners. `needs_selection` requires an exact target; `blocked` requires its
reported repair. No task request/response schema change or persistent catalog is
needed. CLI flag registration and MCP tools are composed in the shared adapters.

Focused verification is `tests/test_task_saved_work.py` plus the existing exact
find/project-query coverage. The one native continuation acceptance is
`tests/test_task_saved_work_native.py` (comprehensive): it checks copied-source
discovery, actual editing with returned arguments, scientific audit, original
byte preservation, explicit duplicate selection, copied-project output
protection, a real source-update review and missing-raw rejection.

## Relocate an existing Store

The daily MCP profile has three different paths. Use `sciplot_plot_deliver` to
hand off snapshots for a paper. Use Store relocation to edit the same project
from a new location. Use Save As to make a separate editable copy.

If the project is already a standalone `.sciplot` file, close it, move that file,
and open it at the new path. Do not export or import another bundle. The file
keeps the project identity, saved history, and the original data versions it
contains. To edit an independent copy instead, use
[Save As for a standalone project](#save-a-separate-standalone-project).

For a directory project, use the exact root of an already versioned Store, not a figure handle, raw
VSZ, task directory or paper package. Choose new paths under existing research
directories:

```bash
sciplot project bundle-export STORE_ROOT --out NEW_BUNDLE --json
sciplot project bundle-import BUNDLE_ROOT --out NEW_PROJECT_PATH --json
```

In daily or expert MCP, call `sciplot_project_bundle_export` with
`project` (the exact Store root) and `output_dir` (a new bundle directory).
Then call `sciplot_project_bundle_import` with the returned `bundle` path and
an unused `output_dir` for the project. Both tools use the same Store owner as
the CLI. The export receipt's `next_step` supplies the exact bundle argument;
choose the new project directory yourself. The import receipt supplies exact
`project.open` arguments for one registered figure or asks you to choose from
the returned figure IDs when there are several. A Store with no registered
figures reports that state rather than promising an editable figure.
Compare returned `project_id` and `generation` before continuing at the new
location. Use the returned `project` path to reopen it. Import preserves the
project and admitted history, without granting executor permissions or external
export destinations from another host. New exports stay with the moved Store;
use a new delivery destination for a visible package. An installed paper
snapshot still cannot recover the original Store.

If the original input path is gone, open the imported project directly rather
than using `task continue SOURCE`, which searches from a readable input:

```bash
sciplot plot open NEW_PROJECT_PATH --figure SAVED_PLOT_ID --scope summary --json
```

Use the returned plot handle to edit. The relocated Store supplies the exact
saved source versions. If bundle verification fails, use an intact verified
bundle. If an older project reports a missing unsaved source, restore that
exact source version before bundling. A same-named file or a paper snapshot
is not a substitute.

Keep using one active location for the project. This operation does not give
two independently writable identities and does not remove the previous
location. Export rejects unadmitted project changes. Neither command replaces
an existing destination; inspect any path left by an interrupted operation
before choosing a new destination.

### A saved edit needs a new PDF or TIFF, not a second edit

If a save reply or delivery was interrupted, check the original edit with
`plot resume` using its original lookup request. It is a read-only check. A
confirmed receipt can report `revision: 1` and `current_revision: 2`: the
edit was saved, and another revision now exists. This does not say any
external file was delivered.

```bash
skill/scripts/sciplot plot resume Study.sciplot --request lookup.json --json > receipt.json
skill/scripts/sciplot plot export Study.sciplot --saved-receipt receipt.json \
  --output-dir /absolute/new-delivery --json
```

This exports the receipt's exact saved revision (PDF by default, or
`--tiff-only` / `--tiff`). It regenerates disposable native output from the
saved revision when needed. The project and its current revision are not
changed. Choose a fresh destination; do not overwrite an existing delivery.
Normal export still requires the current selected revision. In MCP, use
`handoff.saved_revision: true` with the receipt's `project_id` as
`expected_project_id` and its `revision_token` as `expected_revision`.
In the native editor, confirming the original save enables
**文件 → 导出已确认修订 … PDF**. If the editor verifies that the original
project has no matching save at that moment, **退出等待并读取最新版本**
checks the same operation again before restoring editing. It never submits
an edit. Keep a receipt file when you need to resume after the editor closes.

### Save the same project as one `.sciplot` file

```bash
sciplot project bundle-export SAVED_PLOT_OR_STORE --single-file --out NEW_PROJECT.sciplot --json
sciplot plot open NEW_PROJECT.sciplot --figure SAVED_PLOT_ID --json
```

With `--single-file`, you can pass the exact saved Managed v2 plot handle from
`task create` or `plot open`, or the exact Store root. Either registered input
saves the **whole project**, including its other figures, source versions and history.
The project and plot IDs do not change for registered inputs. Use `--expected-generation` to require
an already observed Store generation; otherwise SciPlot captures the current
admitted generation. The receipt identifies the new `project_file`, generation,
and archive SHA-256. Open that file directly; `bundle-import` is for directory
bundles. In daily or expert MCP, use the existing
`sciplot_project_bundle_export` with `single_file: true`, the `.sciplot`
filename in `output_dir` and optional `expected_generation`, then
`sciplot_project_open` with the receipt's `next_step.arguments`. If you
accidentally use bundle import on the file, the error gives the same direct-open
arguments and leaves the destination untouched. If there are multiple figures, specify the
exact plot ID when opening; saving does not select or discard any figure.

### Convert a supported old XY plot or finish an earlier conversion

```bash
sciplot project legacy-convert OLD.vsz --out RECOVERED.sciplot --json
sciplot project bundle-export COMPLETED_CONVERSION_DIRECTORY --single-file --out RECOVERED.sciplot --json
```

The first command also accepts an exact old project directory or an explicit
figure ID if choosing among old figures. The second accepts the verified
completed conversion directory or its exact previously returned Managed handle.
It carries certified Managed revisions, not the content of the neighboring old
directory. The output identifies the archived plot, retained revision tokens
and coordinate authority. A source labeled embedded saved VSZ is measured
values retained by that document, not a claim to recover absent instrument data.
If conversion is not supported, use the exact read-only redraw when the
original dependencies remain available. No original file is overwritten.

In Daily, call the corresponding existing legacy convert or bundle export tool
with `output_dir` set to the chosen .sciplot filename. After a lost reply, use
the same target, original destination and options. If the exact completed
archive was moved, add `--moved-output` (Daily: `moved_output`) with the explicit
path to verify that copy. This does not redirect an uncompleted operation;
new exports of registered work keep their existing collision behavior. Once
confirmed, open the returned .sciplot normally at its current path.

### Save the first ordinary XY figure

```bash
sciplot task create ORIGINAL.csv --rule ordinary_xy --x temperature --y heat_flow \
  --project-file NEW.sciplot --json
```

Use a new filename in an existing folder. This saves one editable project
file without exporting a figure or creating another project folder. In daily
or expert MCP, send a version 1 create request to `sciplot_task_start` with
`sources`, `intent` and the new absolute `project_file` path. Reopen with the
returned `next_step.arguments`. Leave source and project selection unchanged
when resuming a confirmed task.

### Append an independent ordinary XY figure

Add a figure from the original data directly. No intermediate plotting project
or request file is needed. Reuse the last successful save receipt’s
`result.generation` if you just created or appended to this project. Read the
current project first only if you do not have its generation or if a save reported
a generation conflict:

```bash
sciplot plot open FILE.sciplot --scope summary --json
sciplot task create ORIGINAL.csv --rule ordinary_xy --x temperature --y heat_flow \
  --append-to FILE.sciplot --expected-generation GENERATION --json
sciplot plot open FILE.sciplot --figure NEW_PLOT_ID --scope summary --json
```

Use `generation` from the open summary, or `repair.generation` when open asks which
saved figure to select. Read `repair.figures` labels to distinguish saved charts
and use the selected row's `open_arguments` or exact `plot_id` to open it; the label
is not an ID. Use `result.plot_id` from the append receipt. Resolve any
ambiguity with the same task's returned response template; selection follows
ordinary XY, including explicit original headers or source blocks. If two
coordinates are ambiguous, read each listed choice and correct both together in
one `task resume` using the returned draft revision template. A blocked science
choice has not changed the project.

In daily or expert MCP, call `sciplot_project_open`, then `sciplot_task_start` with
a version 1 create request containing your `sources` and `intent`, and the fields
`append_to` (absolute .sciplot filename) and `expected_generation`. Pass the
receipt's `next_step.arguments` to `sciplot_project_open`.

Append modifies only the selected project file, preserves prior figures and
revisions, and creates no export. For a lost reply, repeat the same command or
resume the saved task with `--retry`. A new operation needs the current
generation. The older `plot append --request` and `sciplot_project_file_append`
interfaces accept a frozen Managed request for ordinary XY or registered
rheology frequency sweeps. Use the saved request unchanged on retry.

If the original moved, first read the archive itself:

```bash
sciplot project sources FILE.sciplot --json
sciplot project sources FILE.sciplot --query QUERY.json --json
sciplot plot append FILE.sciplot --request REQUEST.json --expected-generation GENERATION --json
```

Call `sciplot_project_file_sources` in MCP for the equivalent read. Start with
`{}` for the catalog, then select by `source_id` and `sha256`. Add the exact
`sheet` (or null for CSV/TSV) to see the original columns, blocks and rows.
For the write, use `sciplot_project_file_append` with the same request body:

```json
{
  "idempotency_key": "second-sheet-temperature",
  "archived_source": {
    "source_id": "<returned source_id>",
    "sha256": "<returned sha256>",
    "table_id": "<selected block candidate_id>",
    "block_id": "<selected block block_id>"
  },
  "x": {"column_index": 0, "quantity": "temperature"},
  "y": {"column_index": 1, "quantity": "heat_flow"}
}
```

Use the actual zero-based physical column indices. Supply `unit` or
`source_unit` only when the axis binding needs it. Reuse the exact body and
key after a lost reply. Keep the source embedded; no separate workbook
or reconstruction from a previously plotted series is needed.

For **named DSC, FTIR or measured DMA from the sealed original**, use the same command or
MCP tool with a plan, not the ordinary single-block request. Take all IDs and
physical columns from the observed source. Multiple blocks can come from one
exact original and worksheet. The old path or filename is not needed.

```json
{
  "mode": "plan",
  "expected_project_id": "<returned project_id>",
  "idempotency_key": "reviewed-spectra",
  "rule_id": "ftir_spectrum",
  "archived_source": {"source_id": "<returned source_id>", "sha256": "<returned sha256>"},
  "blocks": [
    {"table_id": "table:0", "block_id": "block:0", "x_column_index": 0, "y_column_index": 1},
    {"table_id": "table:0", "block_id": "block:2", "x_column_index": 4, "y_column_index": 5}
  ],
  "x": {"quantity": "wavenumber", "direction": "descending"},
  "y": {"quantity": "absorbance"}
}
```

DSC uses rule `dsc_curve`, X `temperature` and Y `heat_flow`; FTIR Y may
be `transmittance` when that is the original measured quantity. To stack
selected spectra, explicitly set `curve_display: "stacked_offset"`. Omit it
for raw overlay. The stack accepts one shared measured response and unit;
it does not normalize or change the original values. Confirm the exact
blocks and gaps before save. A plot-open curve trace distinguishes measured
values from the drawn stack positions; PDF-bound Source Data retains both.

For DMA use
`dma_temperature_sweep`, X `temperature` (measured absolute temperature, not
the ramp rate or nominal schedule) and Y `storage_modulus`. Include the rule ID
in the original-sheet source lookup to get the measured pairs. Review each
sample’s exact column pair, original and mapped units, and gaps. The plan
does not write or change the source. Check its sample, physical rows, exact
columns and units. Submit its returned `apply_request` unchanged with the
same generation after approval. To check uncertain completion without
writing, change only its mode to `lookup`; it returns `already_saved` or
`not_found`. A new plan uses the latest generation. Use the saved revision
token to open and export the actual named figure.

### Read the lowest measured frequency storage modulus

On the storage-modulus figure of a saved standard mean frequency sweep,
`plot open --scope summary` lists `frequency_terminal_report` with exact
layer IDs and revision pins. Select one condition:

```bash
sciplot plot open FILE.sciplot --figure PLOT_ID --scope frequency_terminal \
  --target-id LAYER_ID --project-id PROJECT_ID --revision-token TOKEN.json --json
```

For MCP, use the same figure and the report selector plus `target: LAYER_ID`
in `sciplot_project_open`. The report gives the first finite paired G′ point
at the lowest observed angular frequency. It includes ω (rad/s), G′ (Pa),
the contributing count and original member rows. This is neither a zero-
frequency limit nor an estimate from the visible axis. The full token may
select historical science or current science, even with external files missing.
The report does not render or write; if exact evidence is unavailable it will
not substitute a precomputed scalar or another metric.

### Reopen the evidence for a mark selected in the native viewer

Select a displayed measured point, replicate summary, or scalar cell in
the native viewer and copy its evidence locator. If more than one mark
can be hit, select the exact candidate first. Save the copied locator
object unchanged to a JSON file, then reopen it without re-rendering:

```bash
sciplot plot open STUDY.sciplot --scope mark_evidence --mark-locator MARK.json --json
```

For Daily `sciplot_project_open`, pass the same archive as `target` and
`description: {"scope":"mark_evidence","mark_locator":LOCATOR}`. Do not
supply a new figure alias, display coordinates, or substitute the latest
revision. The locator names the displayed saved figure and mark. When
copied from a placed native panel, keep its exact page token and panel ID.
If its current scope became stale, reselect the
native mark on the current view; a retained historical mark is read only
under the exact history recorded by its locator.

A measured point reports bound cells and units, not an interpolated pixel.
A replicate mark reports the saved statistic and its contributing and
excluded cells. A scalar cell reports its measured X/Y/Z identity or the
saved missing value. Evidence reads do not write the project. Any supported
annotation uses the separate reviewed plot edit and must preserve its
scientific source.

### Check one saved curve against its original observations

Use a stable layer ID from `plot open`'s `curve_trace_targets` when listed.
Ordinary directly bound curves report the exact original columns. Standard
rheology frequency figures report each point's measured contributors,
including on pooled curves with different available samples at each exact
frequency. The check reads sealed evidence even if the original file has moved. With no range it returns the point count and first and last
bound points. To inspect nearby points, request at most 100 in a zero-based,
half-open range of bound point indices:

```bash
sciplot plot open FILE.sciplot --figure PLOT_ID --scope curve_trace \
  --target-id LAYER_ID --point-start 10 --point-end 15 --json
```

In MCP, call `sciplot_project_open` with the file and figure plus
`description: {"scope":"curve_trace","target":"LAYER_ID","point_start":10,"point_end":15}`.
Original columns are zero-based positions. Original rows are zero-based table
records for CSV/TSV (not text-file line numbers) or worksheet rows for Excel.
Original values
are parsed numeric observations (not literal cell text); mapped values are
the stored data after scientific transforms, not display pixels. Missing
measurements stay null. On standard frequency figures, observe the
per-metric `contributor_count`; a missing measurement at the same frequency
is not counted. `contributors[].inputs` identifies each measured input's
original column, raw value and unit. A derived complex-viscosity magnitude
reports the original frequency and storage/loss modulus inputs; an imaginary
viscosity column is not a magnitude. The operation neither changes the
project nor renders or exports a figure.

To identify a retained figure by its old axis title, use `sciplot_project_open`
on the selected file and exact plot ID. Pass `description.scope: "history"`
with `expected_project_id` and `expected_revision` from that plot's current
summary. This is a read-only list, not a restore. Match the saved axis label
and unit; continue using `next_before_revision` as `before_revision` before
assuming a title is unique. If multiple retained revisions match, ask which
one rather than picking by age. For an exact paper item use the matching
retained token, not the live head.

For a historical observation, use the exact plot ID, project ID and full
`revision_token` from that history (or the Expert `plot rollback` history).
For CLI, save the token object alone to a JSON file. Add `--project-id PROJECT_ID --revision-token TOKEN.json`
to the command above, or add both `expected_project_id` and
`expected_revision` (the token object) to the MCP description. The same pins
with `--scope summary` (MCP: `scope:"summary"`) list that revision's trace
targets without offering historical edit targets. The result reports
`observation_revision` separately from `current_revision`; it never falls
back to the current figure if the selected history is unavailable.

### Inspect one saved group of measured replicates

Open the selected .sciplot figure's summary and use
`grouped_replicate_report.selector` with an exact layer ID from its `targets`.
`sciplot_project_open` takes that selector in `description`; CLI equivalent:

```bash
sciplot plot open STUDY.sciplot --figure PLOT_ID --scope grouped_replicates \
  --target-id LAYER_ID --project-id PROJECT_ID --revision-token TOKEN.json --json
```

The report distinguishes sample and condition identities from display labels.
It separates observed mean, sample SD
(`ddof=1`), valid count and excluded missing count from the graph's saved mean
and bounds. Use paired `point_start`/`point_end` (`--point-start`/`--point-end`)
for up to 100 cells in original physical order, including declared missing cells.
These indexes count cells in the selected group only; the returned row and column
are zero-based in the original source. No renderer or live original is needed.
Use its exact saved revision token for historical evidence, not the current head.

### Find measured extrema on the selected archived curve

The saved figure summary lists eligible `observed_peak_targets` with their
exact mapped X units and current visible windows. Use a known figure and full
revision token, even for the current figure. This reads original supported
unstacked ordinary XY, DSC or FTIR measured line data from the archive.

```bash
sciplot plot open FILE.sciplot --figure PLOT_ID --scope observed_peaks \
  --project-id PROJECT_ID --revision-token TOKEN.json --target-id LAYER_ID \
  --peak-min 115 --peak-max 175 --peak-unit C --polarity maximum --json
```

In Daily MCP, use `sciplot_project_open` with
`description: {"scope":"observed_peaks","target":"LAYER_ID","expected_project_id":"PROJECT_ID","expected_revision":TOKEN,"window":{"min":115,"max":175,"unit":"C"},"polarity":"maximum"}`,
where TOKEN is the full revision object, not a revision number. Use
`minimum` to inspect troughs. Each candidate has three adjacent measured
rows, recorded original X/Y cells and the mapped plot values. Shared
`coordinates` include source SHAs, worksheet/region, units and physical
columns. No fitting, interpolation, smoothing or assignment is performed;
gaps, plateaus and endpoints are not peaks. Duplicate or nonmonotone
paired X values are refused; narrow the window if the result exceeds the
candidate limit. This read does not render or change the project.

### Add one original curve to an existing figure

For a saved ordinary XY figure in one `.sciplot`, open the exact figure first
and retain its plot ID, revision and project generation. Use the physical column
indices (zero-based; Excel column C is 2), not a repeated heading. Specify the
exact worksheet when the workbook has more than one matching table. When
multiple physical blocks on that sheet reuse the same columns, use
`--block-id` (MCP: `block_id`) from the returned `block_choices` or `candidates`. The compact list includes all
matching row blocks; distinguish repeated Test names by sheet and original row range. Match the literal
Test name, not a display alias.

```bash
sciplot plot add-series FILE.sciplot MEASURED.xlsx --plot-id PLOT_ID \
  --revision REVISION --expected-generation GENERATION --sheet Measured \
  --x-column 0 --y-column 2 --sample 'Run B' --json
```

Read the planned selection. To confirm it, repeat the command with `--apply`,
`--plan-id` and `--source-sha256` from `apply_request`. MCP users call
`sciplot_project_file_add_series` with the same `target` and `request`, first
in `plan` mode and then passing the returned `apply_request`. The incoming
curve uses its own observed X grid. This saves one revision of the selected
figure without altering other figures or exporting. If the data or archive
changed, reopen and plan again. The exact applied request can be retried after
reply loss, even once the source is no longer at its original location.

If the measurement is already in the archive, omit the positional original
filename and use `--archived-source SOURCE_ID SHA256` from `project sources`.
In MCP supply `"archived_source": {"source_id": "...", "sha256": "..."}`
instead of `source`. Both add and replace read just that version, even when
the old filename is occupied by different data. The plan still selects the
original sheet, block and columns and must be explicitly applied.

### Replace the original for one saved curve

Use `plot replace-series-source FILE.sciplot REVISED.xlsx --review-native` with the same
`--plot-id`, `--revision`, `--expected-generation`, `--sheet`, `--x-column`,
and `--y-column` selectors as above, plus `--layer-id` from `plot open`'s
`edit_targets` instead of `--sample`. MCP uses
`sciplot_project_file_replace_series_source` with `replace_layer`,
`mode: "plan"` and `review_native: true`. Choose the measured column using
`selection_witnesses` (zero-based physical indices, exact original SHA and
literal samples). A matching printed label is not a selection. Review the
native before/after and `page_impact` before approving the returned request
once. The source workbench can open the same prepared AI review. The new original must retain the same
worksheet, physical columns, row region and scientific metadata; a shared
original or changed layout needs a different operation. Only the selected
curve's version changes. Other curves and figures, and the old revision's
sealed source, stay intact. To restore an earlier acquisition already stored
under the same original filename, choose its exact archived SHA-256; the
locator and selected layer ID stay the same.

### Save a reviewed native edit or restore a saved style

For an exact archived viewport or FTIR stack line edit, or a presentation
restore from history, review the native candidate returned by the existing
plan. Submit its `apply_request` unchanged. The reviewed candidate is what
gets saved; no new preview is generated on approval. If reconnecting while
the original review is still held, reuse its `apply_request` or recover that
same `review_id` through `plot intent` / `sciplot_plot_intent` with
`mode: "recover"`. Do not create a new plan just to approve a preview the user
already reviewed. If the old proof cannot be recovered or the project changed,
show the new proof and get a new approval. Use `plot resume` only to check an
already submitted save; an already saved receipt does not require the temporary
review to remain available.

### Change the existing marks of a measured point-line figure

Open the exact saved .sciplot figure and choose a measurement layer that
advertises `style.point.marker` or `style.point.marker_thin_factor` in
`edit_targets`. Use its layer ID as `target_id` in `plot intent --request`
(MCP: `sciplot_plot_intent`). For example, with the current plot ID and revision:

```json
{"mode":"plan","plot_id":"PLOT_ID","base_revision":2,"idempotency_key":"curve-markers-3","property":"style.point.marker_thin_factor","target_id":"LAYER_ID","value":3}
```

Review the plan, then submit its returned `apply_request` unchanged to save to
the same file and exact selected revision.
A manual factor of 3 shows every third marker; 1 shows them all. Physical
marker density instead selects native marks for the final frame; it does not
use the manual factor. It does not remove
scientific points or change the continuous line. For marker shape, use
`style.point.marker` and a shape such as `"diamond"`. Use a fresh idempotency
key and the new revision for a separate edit. This does not add point marks
to line-only curves, modify other curves, or export.

For a saved measured frequency figure or DMA temperature sweep that advertises
these properties, the same review can include line width and marker changes on
several measurement layers. Put only the requested changes in one batch plan
and approve its returned request once. For "every third marker", select manual
density if the layer currently uses physical density. Line width uses points,
not axis units. Read the native before/after review and keep exact saved tokens
for later current or historical export. No style change remaps the acquired data.

## Make a new, independently editable copy

Use Save As for **one current Managed plot**, not for moving a whole project or
packaging figures for a paper. Read that plot's exact handle, ID and revision
first. If it is a member of a multi-figure project, identify the specific member
rather than just its parent project.

```bash
skill/scripts/sciplot plot describe PLOT --scope summary --json
skill/scripts/sciplot project save-as PLOT --plot-id ID --revision REVISION --out NEW_PROJECT_DIRECTORY --json
```

The destination must be unused and outside the original project, its data and
outputs. Save As creates a new project ID and plot ID, starting at revision zero.
It carries the selected plot's measured bytes, units, sample bindings and saved
presentation, not the old project's revision history or its paper exports.
The copied data stay bound even if the original files later move or change.
Open the returned new plot handle; use the ordinary edit and export commands
there. Retrying the exact same Save As after a lost reply returns the existing
copy, not a second one. Choose another new path to make another copy.

This command does not transfer executor permissions. Plots that declare
external executors are refused; restore or operate on them in their original
project. For a standalone old VSZ, use the explicit legacy conversion if the
old figure is supported. Moving an entire project with its history and same
identity is a different operation. In daily or expert MCP,
`sciplot_project_save_as` takes `plot`, `plot_id`, `revision` and `output_dir`.

### Save a separate standalone project

Use `project save-as-file` to give all current figures in a supported standalone
Managed project a new, independent home. Use the project ID and generation
from `plot open` (MCP `sciplot_project_open`):

```bash
skill/scripts/sciplot project save-as-file ORIGINAL.sciplot --project-id ID --expected-generation GENERATION --out COPY.sciplot --json
```

The new file contains the current figure state and all sealed source versions,
with fresh IDs and revision zero. Open any figure using its returned
`open_arguments`. Old revisions, permissions and regenerable render caches
stay behind. A project with unsupported assets or pending edits is refused as
a whole, and an existing destination is never overwritten. If a reply was lost, inspect the
destination before trying a different name. In daily or expert MCP use
`sciplot_project_file_save_as` with `target`, `output_file`,
`expected_project_id` and `expected_generation`.


## Find and organize a figure inside a standalone project

The editor's **管理项目图目录** uses the same saved names and ordering as
`sciplot project catalog PAPER.sciplot --json` and the daily MCP tool
`sciplot_project_file_catalog`. A catalogue name is not a curve, axis title or
plot ID. Select a figure by its returned `plot_id` even if two names match.

Read first, then intentionally save a new order/name set with `--request`
(MCP: `request`). Supply the observed `expected_project_id`,
`expected_generation`, a unique `idempotency_key` and one
`items: [{plot_id, name}, …]` entry per current plot in the desired order.
Use `name: null` to restore the automatic label. This saves the whole catalogue
once, without changing figure revisions, measurements, existing page bindings
or exports. A stale generation needs a fresh review. After an uncertain save,
retry the identical request. Groups of original tables added to one archive
save each explicit group label at the same time as its new figure.

## Keep a whole PDF or photo inside a saved layout

For a portable paper layout, inspect the current project with
`compose archive-inspect`. In `compose archive-save`, a native scientific
panel uses its exact `archive_figure` binding. For external artwork use:

```json
{"kind":"archive_asset_import","binding":{"path":"ABSOLUTE_PATH","expected_sha256":"CHECKED_INPUT_SHA256"}}
```

Import a single-page PDF or a supported image. The saved layout returns an
`archive_asset` binding. Use that exact binding when moving or relabeling
the whole panel; the project holds the artwork bytes and no longer needs the
external path. To revise curves or a scientific axis, edit the native figure
and rebind its new revision. The layout does not edit the inside of an
imported panel. Use `compose archive-export-pdf` to output the requested
layout revision to a new PDF; vector artwork stays vector and photos stay
images.

## Correct a saved batch or start an independent batch

Use `sciplot project batch-data PAPER.sciplot --request REQUEST.json --json`
with the saved plot ID, revision, archive generation and absolute source path.
Plan first; inspect the returned impact and use its confirmed continuation.
A correction explicitly names the samples to revise. A new batch uses an
unused output `.sciplot` path and does not modify the starting project.

For mechanical repeats, a correction reseals the **whole** selected source
table at its new digest. Unselected samples must retain their measurement-value
multisets and missing counts; the plan reports when their actual source cells or
values assigned to individual cells move. Inspect both the numerical changes
and the provenance changes. If a unit or header needs manual confirmation, bind
the confirmation to this replacement file, not the original table's digest.
Only pages that reference the revised figure are reported as affected.

For a frequency sweep, a correction names exact series IDs in `layers`.
For a new batch, `mapping` pairs every old series ID with its exact new
`sample` and `result`. A native instrument suite is supported here only for
directly measured single-repeat curves. Rebuild the suite to change pooled
means or a derived response. If custom ticks no longer fit the candidate,
preview reports the issue before any write.

## Save selected figures as a separate project

For a smaller independently editable copy, save only a chosen list of **current**
figures. Use their full `revision_token` objects from `plot open`, ordered as
wanted in the new project. Put those tokens in `{"revisions": [...]}` in
`selection.json`:

```bash
sciplot project save-as-file STUDY.sciplot --project-id PROJECT_ID \
  --expected-generation GENERATION --selection selection.json --out TWO-FIGURES.sciplot --json
```

This returns a disclosure without creating a file. Read `figures` and
`complete_originals`. **Each listed original is included in full**, even a
workbook with unselected sheets or a table with extra rows or columns. No
worksheet-level redaction is attempted. If that scope is okay, rerun the same
command with `--approve-plan PLAN_ID` from the returned plan. In MCP
`sciplot_project_file_save_as` uses the same optional `selection` object; send
its exact `apply_request` only after approval. The new file has fresh project and
plot IDs, selected figures in order at revision zero, and no other figures,
pages, history, or exports. The original stays unchanged. The whole-project
default does not change.

## Correct all current curves using one exact original

List a standalone project's originals with `sciplot project sources STUDY.sciplot --json`.
Set `source_id`, `sha256`, and `usage: true` in the query JSON. The same
`sciplot_project_file_sources` query returns exact plot revisions, physical layer
columns and named current/historical page bindings. Matching filenames do not
identify a source.

For a corrected original with the same physical table layout, start with the
following JSON request and `plot replace-series-source STUDY.sciplot --request REQUEST.json --json`
(or the equivalent MCP tool):

- `mode: "review"`, `expected_project_id` and `expected_generation` from source usage;
- `shared_source` containing that exact `source_id` and `sha256`;
- exactly one replacement: `source` with the absolute corrected original path,
  or `archived_source` with the corrected original's exact saved `source_id`
  and `sha256` from this project. Select a sealed version in place without
  exporting the workbook;
- a new `idempotency_key` for the whole correction.

Inspect every reported current curve and changed column, and compare each native
before/after image. MCP supplies image resources; reopen them with
`mode: "review_preview"`, the project ID and review ID if reconnecting.
Send only the returned `apply_request` to approve. Use the same IDs with
`mode: "cancel"` to discard the private review, or `mode: "lookup"` to check for
a saved result without repeating a write. The older `plan` only checks structure
and is not a visual review. If the unchanged project file was renamed or moved
on the same volume, use its explicit new path with the same review ID; do not
restage to discover it. The old location must be vacant and the move must be
verifiable. This does not follow a copy, link, or cloud rematerialization.
For a held ordinary display edit at a new path, use `plot.intent` with
`mode: "recover"` and the same review ID. Approve only the returned unchanged
request, after approval from the user. A changed project needs its own review.
To review a corrected workbook and new independent DMA temperature sweep or
measured XYZ workbooks together, choose the same experiment checkpoint and add
one `new_acquisition` per distinct source. Bind explicit physical inputs using
the existing DMA selection or heatmap grammar. One `new_comparisons` entry
pairs each new figure with the exact current compatible reference, specimen
matches and measured conditions; for DMA include the recorded independent
acquisition columns. Select the new `comparison_page` and affected old panels
explicitly. Get exact fields from
`task_capabilities(section="request", name="tool.project_file_replace_series_source.request")`.
Inspect the corrected measured cells, grouped before/after values and new
native comparisons before the one scientific save. Publishing is separate.

For an XLSX workbook, ordinary XY, grouped replicate
bars, DMA temperature sweeps, and stacked FTIR can share one review across
different worksheets. The correction keeps the archived row/column layout,
sample identities, units, and existing missing positions. Edit values in a
separate copy of the workbook; the command never writes to that workbook.
Corrections to metadata or unsupported inputs require an explicit rebind rather
than a partial update. The receipt identifies revised figures and retained
unchanged figures, and counts edits to cells outside the plotted inputs.
The archive keeps both raw versions and all historical figure revisions.
For ordinary CSV and TSV, shared correction still requires two direct XY
curves with the same region. For a saved native frequency-sweep campaign,
the same review can correct an exact archived instrument CSV: keep specimen,
headers, units, measured coordinates and missing positions intact. A corrected
G′ updates G′ and any response genuinely derived from it, not measured G″,
tanδ, or independently measured viscosity. Read `changed_columns` and
`retained_uses`; a retained figure still seals its original raw version.
If the user elects a current paper panel change in this review, use the current
`expected_page` and select only its affected panel and existing plot ID in
`page_rebinds`. After this save, issue only the separately selected pages and
formats; native paper Source Data links their verified physical contributors
to the exact PDF. No export is made during the correction.
A source-usage row can list `peak_anchors` with annotations tied to that
exact original version. Remove a still-current measured anchor before replacing
its source; after replacement, observe and approve a new peak if needed. An
unrelated source or label-only edit does not invalidate the anchor.

No page is implicitly rebound. Its previous bindings stay historical until an
explicit reviewed rebind, and no exports are generated by the correction.
The same confirmed request recovers the single saved receipt even if the input
files were moved. If another writer changed the archive before publication, review
the complete current dependency set again.

### Review an experiment checkpoint in one archive

Use the same `plot replace-series-source … --request REQUEST.json` command or
`sciplot_project_file_replace_series_source` in Daily. Keep the top-level
`mode: "review"`, `expected_project_id`, `expected_generation`, and
`idempotency_key`; replace the single input selection with `operations`:

- `workbook_correction`: `shared_source` plus exactly one corrected `source`
  or `archived_source`, as above.
- `scoped_retest`: exact current `plot_id`, `base_revision`, original
  `source`, and categorical `replace_samples` or frequency `layers`. Retest
  inputs must leave every unselected sample or curve unchanged. For competing
  categorical columns with the same heading and unit, pin the observed indices
  with `role_columns` (`sample`, `value` and, when mapped, `condition`).
- `new_runs`: recipe donor `plot_id` and `base_revision`, an unused
  `figure_id`, and an uncaptured original `source`. For frequency recipes,
  `mapping` must assign every donor layer ID one literal instrument
  `{"sample": "...", "result": "..."}` pair. The donor supplies the scientific
  recipe and appearance, not the incoming measurements. For two independent
  categorical runs in the same original workbook, give distinct `batch_id`s
  and choose nonoverlapping physical measured cells. Shared sample labels are
  not themselves independent measurements.

An exact retained XLSX scalar map may be included in workbook correction.
Only finite Z values at existing measured cells can change; preserve the
worksheet, X/Y values, grid order, units, and both blank and unobserved cells.
Use comparison_updates to refresh affected measured scalar, grouped or DMA
comparisons in the same review, or explicitly keep an exact historical
comparison. Scalar review reports the changed paired X/Y cells, both operands
and observed-minus-reference values in the original unit. No interpolation or
new independent-run claim follows from the correction.

Use the source workbench’s **打开 AI 准备的联合审核…** to open an operations-only
draft for the current project. Review before/after images for changed plots and
after-only images for new figures. One approval returns revision tokens, grouped as `modified` and `created`. A
checkpoint retains current pins by default and never places new figures on a
page. To rebind a subset in the same approval, include `page_rebinds` with
each exact current `expected_page` token and its explicitly changed `panels`
(`panel_id` and `recipient_plot_id`). The review distinguishes those panels
from retained exact historical pins and untouched views. Use a current and an
explicit historical page selection to export the same named layout's two
versions; historical exports still read their previous revisions. Use the same review ID to look up a
saved result, even after moving the archive. A new run in the legacy standalone
batch command still writes its own new project instead.

### Review current and previously submitted paper views together

Use the existing paper task with `version: 1`, `mode: "review"`, a title, the
absolute `project_file`, its `expected_project_id`, a new `out` directory
and an ordered list of `items`. An item has a unique ASCII `label`, a
`policy` of `"current"` or `"exact"`, and `formats` containing `"pdf"`
plus optional `"tiff_300"` and `"source_data"`.

- Page: `kind: "page"`, with the full `page_token` in `expected_page` from
  `compose archive-inspect` or the archive page catalogue. Keep the token
  from the submitted Main/SI for later exact delivery. It names the original
  saved layout, not the current layout with older figure pins.
- Exhibit: `kind: "figure"`, with its `plot_id` and full `expected_revision`
  token. Two different revisions of the same plot can have different labels
  in this review.

`task paper start --request REQUEST.json --paper-dir PAPER_STATE` prepares
sealed review PDFs without creating the final output directory. Check each PDF,
its layout/version label, and the selected Source Data. External artwork
appears by its asset identity and has no original measurements to export.
A client can open the same proof in the native page workbench or in Daily.
Only after review, run `task paper approve PAPER_STATE --review-id REVIEW_ID`
(or the corresponding Daily tool). Pass `--project-file` if the archive was
moved. The exact reviewed files appear in one new folder, and nothing is
re-exported on approval. A changed current selection requires a new review;
a retained exact one can still be delivered. `task paper inspect PAPER_STATE`
distinguishes a still-uninstalled review from a completed exact delivery,
including after a lost approval reply. Do not reuse an occupied output folder.

### Reissue the complete paper and retain already approved unchanged pages

Use the same paper review with both changed and unchanged ordered items.
Use named `reuse_issues` and each item's explicit `reuse_from` for selected
already-issued formats. A PDF with physical Source Data needs no TIFF.
See [reuse selected previously approved artifacts](paper-figures.md#reuse-selected-previously-approved-artifacts-in-a-new-issue)
for exact page and panel selection and multiple or relocated prior issues.
The older `reuse_issue` form is only for a complete PDF/TIFF/Source Data
trio from one prior issue at its original directory.

Leave `reuse_from` off changed or new pages, so they receive native
rendering. The review marks previously issued versus newly drawn PDFs.
A retained page's requested issued files are copied exactly, and are never
silently redrawn when a receipt, selection, or requested file no longer matches.
Start a new review without reuse when intentionally asking to redraw.
After the unchanged bytes are sealed into the new review, approval needs
the selected archive (use its new path if moved), not continued access to
the prior output directory.

### Reuse a reviewed measurement style across selected saved figures

Use the saved donor's exact revision and captured recipe fingerprint. The target
choices address scientific samples, not plot labels or input column position.
With the current project ID and generation, call
`project style-cohort PROJECT.sciplot --request PLAN.json --json` (daily MCP
`sciplot_project_file_style_cohort`, same request) with:

- `mode: "plan"`, `expected_project_id`, `expected_generation`, `idempotency_key`;
- `donor_revision` (full revision token) and `recipe_sha256` (the capture's
  `fingerprint`); repeat any explicit `donor_selection` or historical
  choice (`saved_donor: true`) used in the capture;
- `targets`: an ordered list of 1–12 unique records with full `revision_token`
  and explicit `unmatched: "reject"` or `"skip"`. Without `pairs`, each
  supported curve matches its exact scientific sample and role; ambiguity
  does not auto-match. To restrict the scope, supply ordered
  `pairs: [{"donor_layer_id": "…", "target_layer_id": "…"}]`.

The reply lists every affected, unchanged, or skipped curve and reports exact
paper panels that will still refer to the previous revision. Nothing writes
during review. For a changed plot, obtain the actual native side-by-side pair
with `{"mode":"preview","approval": <apply_request>,"plot_id":"…"}`. It reads
the retained comparison, not a freshly rendered chart. To abandon this
review, use `{"mode":"cancel","approval": <apply_request>}`. If the review
expires without a save, return to plan instead of resubmitting. A
`no_change` result has no apply step. After reviewing the entire cohort, send
the **unchanged** `apply_request`; it makes one project generation for all
actual changes, never copies source data or rebinds paper panels. If the
reply was lost, use `{"mode":"lookup","approval": <apply_request>}` for
read-only confirmation of the original operation.

### Seal complete original tables without making a figure

Use an existing `.sciplot`, not a source folder. Send
`project source-capture PROJECT.sciplot --request REQUEST.json --json` (Daily
MCP `sciplot_project_file_source_capture`, same request) with `mode: "plan"`,
`expected_project_id`, `expected_generation`, `idempotency_key`, and ordered
absolute `paths` for the explicitly selected CSV, TSV, or standard XLSX
originals. Accepts 1–8 files, up to 32 MiB per file and 64 MiB total.

Read the disclosure first. This retains each exact **complete original**,
including hidden and very hidden workbook sheets and any embedded workbook
contents, not just a table or selected cells. The preview lists sheet names
and visibility but does not reveal their values. It creates no temporary plot
or published output. After consent, send only the complete `apply_request`
unchanged. A `no_change` reply means the selected bytes are already retained
under the version shown; it needs no apply. Identical bytes in the same
format reuse that exact stored version. Different originals with the same
basename are not identified by name. A changed file at an already-known
exact location retains the old version alongside the newly approved version.

Use the returned `source_id` and `sha256` to browse the saved version or
continue a separately reviewed draw. If the capture reply was lost, use
`{"mode":"lookup","approval": <apply_request>}` with the current location of
the same project. This is read-only and works after the original source
paths have disappeared. Capture approval is not approval to export an
original workbook.

### Append reviewed measurements to the same saved ordinary XY figure

In **项目原始数据**, choose a sealed original's exact sheet and one physical
block, or pick a local original directly. Choose each X/Y pair, scientific
sample, and optional display alias in the order the curves should appear.
An optional line-only or point-stride choice applies only to that new curve.
Inspect the actual before/after before choosing to save; cancel leaves the
archive unchanged. The edit creates one revision and leaves older paper
bindings unchanged.

For CLI use `plot add-series PROJECT.sciplot --request REQUEST.json --json`
(the same request is accepted by Daily `sciplot_project_file_add_series`).
Request `mode: "plan"` with exact `plot_id`, `base_revision`, full
`expected_revision`, `expected_project_id`, and `expected_generation`.
Provide one absolute `source` or exact `archived_source` ID and SHA, the
literal `sheet` when needed, and `block_id` where row blocks are ambiguous.
Supply an ordered `curves` list of up to 32 pairs with physical zero-based
`x_column`/`y_column`, real `sample`, optional `label` and optional
`display: {"line_only":true}` or `display: {"marker_every":2}`. With a
previously observed local original, pin its exact `source_sha256`.

Send the returned `apply_request` only after seeing its actual pair of
native previews. Use the same address with `mode: "review_preview"` to read
the retained pair without a new review, `"cancel"` to discard an unsaved
review, or `"lookup"` to recover a committed receipt without writing again.
An expired or stale review requires a fresh plan before approval. The
legacy original single-curve CLI flags and plan/apply requests still work.

For an earlier verified conversion, the receipt's `original_vsz.custody` distinguishes an exact embedded VSZ from a missing or unverified original. The latter cases preserve the measured saved-coordinate and edit history only. Keep the old VSZ; the portable project has not replaced it.


A verified detached delivery remains in search as a read-only reference. It does
not compete with a unique editable original. A bound delivery with independent
visible edits still requires explicit recovery; incomplete search and two
genuinely editable matches require a decision.
