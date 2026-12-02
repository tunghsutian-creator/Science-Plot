# Deliver selected ManagedPlots without hand-built packaging scripts

This entry packages exact **current ManagedPlot revisions with passed native
publication QA**. Ordinary `task create` still uses its existing authority; do
not promote a legacy figure just to use this route. Legacy deliveries retain
their existing task/paper routes. A Managed v1 export lacking native publication
QA is explicitly unsupported here; absence is never treated as a pass.

## Copy one current figure without its editable or source files

For an already audited Managed v2 figure, take the `plot`, `plot_id` and
`revision` from its current summary. Use a fresh output directory outside the
project:

```bash
skill/scripts/sciplot plot export PLOT --plot-id PLOT_ID --revision REVISION --output-dir NEW_DIR --json
```

This copies only the PDF. Use `--tiff-only` for just the audited 300 dpi TIFF,
or `--tiff` for both formats.
In daily MCP, call `sciplot_plot_export` with `plot` and a `handoff` object
containing `plot_id`, `revision`, `output_dir` and `formats` (either
`["pdf"]`, `["tiff_300"]`, or `["pdf","tiff_300"]`). This never overwrites a directory or
copies a VSZ or data file. On a stale revision, read the current summary again
before selecting new files.

For a standalone `.sciplot` file, pass its path as `PLOT` and use the exact
`plot_id` and `revision` from the save receipt when creating/appending a figure,
applying a style intent, or adding/replacing a source series. The token pins
the saved revision: if the head has changed since then, the export will reject
it. If you did not just save, select the figure with `plot open FILE.sciplot`
or `sciplot_project_open`. Save the returned `revision_token` as JSON for
`--revision-token JSON_FILE`, or copy it into MCP `handoff.expected_revision`.
This prevents exporting a different copy with the same revision number. Older
handoffs without it check only plot ID and revision number. SciPlot leaves the
project file unchanged. It reuses
verified exports when available and renders only the requested PDF or TIFF
formats that are missing. An unverified publication is refused, not replaced. For a directory-backed plot,
finish `plot export PLOT` before handoff if its publication is missing.

## Export an exact earlier saved revision

For an earlier `.sciplot` figure, use its exact historical token and the
original project ID, not the current head. With the token saved as JSON:

```bash
skill/scripts/sciplot plot export FILE.sciplot --saved-revision --plot-id PLOT_ID --revision REVISION --project-id PROJECT_ID --revision-token TOKEN_JSON --output-dir NEW_DIR --tiff --json
```

For MCP, set `handoff.saved_revision: true` alongside the exact project ID,
token, and plot/revision. The returned token and sealed PlotIR hash identify
the export; `current_revision` reports the head separately. If the original
native derivative is absent but the exact scientific evidence remains sealed,
SciPlot rebuilds it privately without writing to the archive. A missing
historical PlotIR is reported, never replaced by a current curve.

## Export an archived DSC or FTIR figure with its traced Source Data

For plain archived DSC/FTIR measurement curves, select the exact plot with
`plot open FILE.sciplot --figure ID --json`. Use its project ID and revision
token, a new directory, and `--source-data`:

```bash
skill/scripts/sciplot plot export FILE.sciplot --plot-id PLOT_ID --revision REVISION --project-id PROJECT_ID --revision-token TOKEN_JSON --output-dir NEW_DIR --source-data --json
```

In Daily MCP use the same `sciplot_plot_export` handoff and set
`formats: ["pdf","source_data"]`, `expected_project_id` and `expected_revision`.
Add `--tiff` (MCP: `["pdf","tiff_300","source_data"]`) to deliver the 300 dpi TIFF
in the same directory, without exporting the figure again. For a previously
confirmed DSC/FTIR revision, use `--saved-receipt RECEIPT_JSON` instead of the
current project/plot/revision flags. The selected files are installed together
or not at all. The CSV records only the selected visible
curves' original row, column, unit, source SHA and raw/mapped/plotted values,
plus the delivered PDF SHA. It contains no workbook or unrelated sheets, and
the export does not write the archive or create a manuscript page. Stacked,
interpolated, categorical and other unsupported figures keep the existing
plotted-CSV or separately supported page evidence route.

## Deliver one archived frequency-sweep figure with its original contributors

Use the same exact current project and revision token and `--source-data`
(with `--tiff` if needed) for a supported saved frequency-sweep response.
The native document and Source Data belong to the same selected revision.
The CSV distinguishes the plotted values, their selected response's count
of contributing observations, and the actual original inputs. An original
cell includes its source SHA, table/block, row, column, and unit. At a
pooled frequency, only exact equal-frequency observations that contributed
to the selected value are written. Omitted rows affect the count but their
unused cells are not released. A derived complex-viscosity magnitude lists
the original inputs to the verified calculation; the imaginary viscosity
column is not treated as a magnitude.

This does not export any sibling response plot, the workbook, or a terminal
analysis report. The plotted-value-only CSV and page/paper deliveries keep
their separate contracts. If an older bundle has no verifiable saved native
publication, an exact `--saved-revision` request can render fresh output
from its retained PlotIR and original contributor evidence. It does not
treat the prior exported files as an audit receipt.

## Export only the plotted data columns

Use the same exact plot, revision and fresh directory with `--plotted-csv`
instead of `--tiff`. In daily MCP, set the `sciplot_plot_export` handoff's
`formats` to `["plotted_csv"]`. The directory contains one CSV per dataset
feeding the figure's visible layers, and no figures or sidecar files.

The returned receipt links each CSV and its byte hash to the saved PlotIR,
dataset, layer, bound sample (where declared), column units, and source-table
selection and transform identities. It preserves original row order, paired
column values (including gaps), and independent dataset lengths. The values
are the sealed data feeding the plotted layers, not screen geometry: presentation
interpolation or offsets are not applied, and no analysis is rerun. Use
`plot deliver` for the exact IR and full provenance in a paper snapshot of
directory-backed plots. First-figure task formats are unchanged.

## Export only one editable Veusz file

Use the same exact plot, revision and fresh directory with `--editable-vsz`
or daily MCP handoff `formats: ["editable_vsz"]`. Only `figure.vsz` is
delivered. SciPlot uses Veusz Native Save and verifies that the relocated
file reopens without linked data. A figure requiring linked files is refused
rather than shipped without its data.

Open this independent snapshot in Veusz to edit or export a copy. It is not
a SciPlot project and does not change or continue the original Managed
figure. Use `plot deliver` for a full paper handoff of directory-backed plots.

## Package editable snapshots for handoff

Full paper packages accept directory-backed Managed plots. Export the chosen
PDF, TIFF, CSV or editable VSZ directly from a standalone `.sciplot` instead.

Reuse each plot's current `plot`, `plot_id` and `revision`. Labels below are
display names for the delivery index and safe file naming; they never rename a
scientific sample, source column or original CSV. Request array order is the
publication order. Supply a stable key and a **new** destination directory:

```json
{"idempotency_key":"selected-figures-1","title":"Selected final figures","mode":"native_snapshot","out":"/absolute/new-delivery","items":[{"plot":"/absolute/original-plot","plot_id":"returned-plot-id","revision":1,"label":"P0.3/0.7"}]}
```

Submit through one public surface:

```bash
skill/scripts/sciplot plot deliver --request DELIVERY_REQUEST.json --json
```

JSON-RPC is `plot.deliver` with `{"request":{...}}`; MCP is
`sciplot_plot_deliver` with the same arguments. No separate source-copy,
launcher-writing, index-building or ZIP script is needed. This is an ordered
delivery checkpoint, **not** an atomic edit across multiple plots. Each plot
retains its own export transaction and scientific/QA owner.

For an existing byte-sealed export, the entry reuses that exact publication and
runs the compiler's existing read-only native scientific/publication audit. It
does not refresh an old compiler environment merely to package its files. A
missing cache or incomplete export set blocks and directs you to finish the
original export explicitly. Delivery never invokes export/recompile on an
original plot. Changed sources,
native state, audited files or ambiguous existing exports block rather than
overwrite them.

The product writes:

- `pdf/`, `tiff/` and `project/`: named final publications and independent VSZ
  snapshots created by native Save, never VSZ text edits.
- `data/originals/`: exact original file bytes, addressed by SHA256; the index
  retains source IDs and original names. No data are silently normalized or
  reconstructed for packaging.
- `data/plotted/`: the exact sealed PlotIR bytes plus one CSV per dataset.
  Each table retains its column order and own row count, without padding,
  truncation, recomputation or `.15g` rounding. Numeric CSV values round-trip
  to the stored values; empty cells represent null. Column IDs, labels, units
  and original row/transform/role evidence remain in the index and exact IR.
  References such as `1/e` are serialized from their sealed dataset, never
  recalculated or described as measurements.
- `index.json`: ordered display labels, physical files, source hashes and
  explicit local ManagedPlot continuation identities.
- Canonical `Open_in_Veusz.command`, `README.txt` and `Figures.zip`. The ZIP is
  inside the same exclusively installed directory and freezes the initial
  package; later manual edits do not silently rewrite it.

`status=partial` lists sealed and failed/conflicted items and does not publish a
partly ready directory. Retry the **identical request**, including key, item
order, revisions and output path. Sealed item bytes are checked and reused;
only unsealed audits/capture resume. Original native bytes must still match
the item’s fresh audit seal on retry, completed replay and final publication. CLI partial/blocked results exit nonzero. A lost
reply after final exclusive installation can be recognized from the complete
byte inventory. Existing destinations, edited completed deliveries and edited
sealed staging are preserved and return conflicts. Choose a new destination
for a new selection or an intentional new edition.

## Continue the original local ManagedPlot

Use the exact item ID returned by an ambiguous package open:

```bash
skill/scripts/sciplot plot open /absolute/new-delivery --figure 001_P0_3_0_7 --scope summary --json
```

The package directory or its `index.json` accepts an exact item ID with
`--figure`. A registered VSZ under the package's `project` directory also
identifies that exact member. If both are supplied they must agree; neither
selector can fall through to another member.

This verifies the exact snapshot file inventory (with only standalone regular
Finder `.DS_Store` metadata excluded), index, original native byte seal, plot identity and revision,
scientific/presentation hashes and current source/native bindings, then opens
the **original local ManagedPlot**. Use its advertised semantic edits and normal
patch/intent/export continuation. The delivery result also returns the exact
`plot.describe` continuation for each original. Changed or unavailable originals
are never restored, reimported or rebound automatically. An edited independent
snapshot blocks implicit reconnection so its changes cannot be discarded by
quietly opening an older original.

## Move and independently edit the native snapshot

The package is explicitly `mode=native_snapshot` and reports
`portable_managed_project=false`. It contains **no relocated Managed registry**;
absolute local continuation paths are provenance, not portable bindings. This
entry provides no human ManagedPlot editor and does not claim that opening a
copied VSZ edits its original ManagedPlot.

Copy the complete directory or unpack its ZIP at a new location, then use
`Open_in_Veusz.command` with a working SciPlot/Veusz installation. Its native
Save snapshots contain their consumed data and can be reopened, edited, saved
and exported independently. Edits stay in that copy and do not update the
original project or frozen archive. Product publication reopens the native
snapshot after a real staging relocation and rejects remaining outside imports.
Generated native acceptance also performs a separate directory move, real
reopen, style edit, atomic Save and PDF/TIFF export with exact dataset equality.
That bounded acceptance does not certify every private figure, GUI workflow,
font installation, journal or a transferable full Managed project.

For an already versioned Store, use [same-project bundle
relocation](saved-work-continuation.md#relocate-an-existing-store). The bundle
retains the original project identity; the native snapshot here does not.

For a saved experiment group, `task paper start --group GROUP_DIRECTORY
--out NEW_OUTPUT --paper-dir NEW_PAPER_TASK --json` freezes the exact ordered
selection. An all-Managed group uses this publisher; all-Legacy selections retain
the existing [paper publisher](paper-figures.md). Keep Managed and Legacy figures
in separate packages. To select just one member of a Managed frequency suite,
use its exact handle in an explicit `plot deliver` list.
