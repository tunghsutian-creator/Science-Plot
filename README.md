# SciPlot

### Publication-ready figures. One request away.

**AI 辅助，一键出图。让实验数据直接成为可编辑的论文图稿。**

Ask your AI assistant for the figure you need. SciPlot turns experimental data into **vector PDF,
300 dpi TIFF, plotting CSVs, and an editable project** in one workflow.
Bring the result into your manuscript, then keep refining it as your research evolves.

[**Download source ↓**](https://github.com/tunghsutian-creator/Science-Plot/archive/refs/heads/main.zip) · [Get started](#get-started) · [See the figures](#gallery) · [Connect your AI](#connect-your-ai)

![SciPlot — One request. Ready for paper. Native stacked spectra, rheology curves, and a five-metric comparison](docs/assets/sciplot-banner.png)

## How the AI draws locally

Use the SciPlot skill and `sciplot task create` for a new figure. Keep the
returned editable project for later changes. The CLI works without a running
MCP server or desktop window. Qt and Veusz render and export the figures.
MCP clients can select a compact tool list (`daily`) or the full list
(`expert`). Both use the same experiment rules and project operations.

## From experiment to manuscript

- **Ask for the figure, in your own words.** Your AI assistant interprets the request;
  SciPlot handles data preparation, plotting, checks, and export locally.
- **Start with publication-sized output.** Consistent typography, physical dimensions,
  and vector graphics help your figures fit together across a paper.
- **Keep control after export.** Reopen the editable figure, adjust its appearance,
  and regenerate the files. Your original data stays intact.

For example, tell your AI assistant:

> Use SciPlot to plot the five samples in `/path/to/spectra.csv`.
> Keep the original sample names and units. Make a 60 × 55 mm figure
> and export PDF, TIFF, and the editable project for my paper.

**Give it your data → describe the figure → review the result.**
Once the data and intent are clear, one local task carries the figure through to
export. If samples, units, or worksheet choices are ambiguous, SciPlot asks for
clarification before proceeding.

A task can also accept several attachments and a small explicit coordinate
intent, including a secondary axis. The program reads the source tables and
expands their current facts into the existing Managed figure contract. It returns
one source-bound plan for unresolved scientific choices, such as temperature
column roles or how reset-time stages join. When worksheets are ambiguous, the
task first asks which original tables to use, then asks only the remaining
questions for those tables. Explicit secondary-temperature selectors bind the
actual original column; conflicting selectors stop before plotting.
Choose the experiment before the coordinates. Use `--rule tensile_curve` for
a tensile suite, or `--rule rheology_frequency_sweep --x angular_frequency --y storage_modulus`
for one frequency curve. SciPlot sets scales and bounds. For raw values alone,
use `--rule ordinary_xy`. See [Create](skill/references/ordinary-create.md) for source
requirements and saving options.

When only submission files are needed, a standalone structured `task start`
request with `sources` and `intent` can set `"formats":["pdf"]` or
`"formats":["pdf","tiff_300"]` through the CLI or daily MCP. The delivery folder
contains only those files, and the task returns a separate editable plot path.
Omit `formats` to keep the existing native snapshot. See
[ordinary plotting](skill/references/ordinary-create.md).

Mixed instrument tables can select exact observed Test values or qualified source
blocks in that same task. The source plan retains selected and excluded original
rows, counts and reasons, while the original file and its hash remain intact.
Selection happens before scientific coordinate derivation and unit conversion.

With no experiment rule, confirmed numeric coordinates and original units can
create an ordinary XY figure without inferring an experiment from its axes.
Acquisition context remains a user statement in provenance; signed values,
gaps, duplicate coordinates and original order remain intact. For original
Impact replicate tables, `box`/`box_strip` with `--summary-statistic raw_only`
draws the original points without calculating or adding summary statistics.
Explicit linear/log choices validate the complete mapped coordinate. Original
storage/loss-modulus curves can share one compatible Y axis while retaining
each pair's own X grid. Wide replicate bars can deliver audited mean, sample
SD and valid n in a visible source-bound summary CSV after an explicit missing
value policy. For tidy performance tables, the
[Metric selection route](skill/references/performance-selection.md) binds two
original Metrics and any missing per-Metric units; original X positions can be
preserved without display jitter.
Original [categorical tables](skill/references/ordinary-categorical.md) can bind
sample, condition and value columns without selecting an experiment. Supplied
results use point-lines without invented errors; declared replicate groups use
the existing mean/sample-SD bars. Subsets, category order and display names are
explicit, and source bytes and physical cell identities remain intact.
Saved ordinary categorical figures in compatibility directories also expose
[later display edits](skill/references/categorical-presentation-edit.md): category
aliases, bar colors, given-value marker styles and represented native-key layout.
Current source selectors and expected values bind the existing edit transaction;
original observations, statistics and scientific identities remain unchanged.
For a standalone `.sciplot`, use `plot open` and plan only its advertised managed edits.

New registered `xrd_pattern`/`curve` figures use a qualitative peak-pattern default:
with linear Y and no normalization by the recipe, hide Y numbers and major/minor
ticks while retaining the axis title, axis line and X ticks. This is not inferred
from `a.u.` labels or values in 0–1. A `render_options.show_y_ticks` boolean
recorded in the canonical plot request takes priority; without it, explicit Y
limits, manual ticks or log scale retain the readout. UV–vis absorbance, SAXS log
plots and generic Managed XY get no new hiding default. Saved VSZ figures are
not rewritten.

Confirmed phase concatenation records original row lineage and its boundary
policy. Unit conversion records both units and the exact conversion. Optional
PCHIP interpolation creates a separate display curve through the measured knots;
all measured points remain available in the native document and marker binding.
It does not smooth away noise or add measurements. Reference images guide
presentation and cannot supply missing numerical values or elapsed time.

Correct an uncommitted intent in the same task. Once an attempt commits, its
scientific request stays immutable; retry continues its export and a revised
intent creates another bound attempt. Receipts distinguish semantic commit,
native audit, rendering and completed delivery. Failed native attempts retain
their command, exit code and streams in separate local diagnostic files.

For an understood group of figures, include the requested presentation batch in
each `task group start` create item. One group response returns all bound
candidates and the acceptance template; review them together and continue with
`task group resume`. Later changes remain separate intents and previews. The
group checks original source bytes before applying a saved continuation.
For a new source-only group with a shared sample-style preset, eligible
ordinary plots stay Managed. The exact original sample names select the
preset's colors and line widths, and each native candidate still requires a
review response before saving. Native per-item operations and previously
started native groups keep their original route.
After the selected figures have current saved exports, `task paper start
--group GROUP --out NEW_OUTPUT --paper-dir NEW_CHECKPOINT --json` packages them
in order. Managed groups use each figure's exact current revision; legacy groups
retain their saved native versions. Use separate packages for mixed authority.
An explicit `plot deliver` list can select a single non-primary Managed
frequency figure alongside other Managed plots. Packaging never redraws missing
or changed exports. See the [create route](skill/references/ordinary-create.md)
and [paper route](skill/references/paper-figures.md).

Saved ordinary figures also support a persistent semantic editing engine. For a
previously identified ManagedPlot, start with `sciplot plot open TARGET --scope
summary --json`; it returns currentness, revision and stable edit targets without
the full template/schema payload. Request the chosen target/property's current
value, exact schema and risk with `plot describe --scope edit --target-id ID
--property NAME`, then send `plot.patch` with the returned plot ID and revision.
For exact FigureSpec v2 axis titles, major ticks or annotation text, `plot.intent`
can plan the literal edit and then apply it through that same patch transaction. A safe width/color/title
visibility edit validates, commits and exports in one transaction; the program
owns native paths and recovery. Repeating its idempotency key resumes the same
work. Structural changes return a bound preview when needed. CLI and MCP share
this engine; existing projects retain their native VSZ and explicit partial-import
coverage. See the [saved-figure route](skill/references/saved-figure-edit.md).

For an existing standalone `.sciplot` file, use
`sciplot plot open FILE.sciplot --scope summary --json` or the MCP
`sciplot_project_open` summary. Pass `--figure PLOT_ID` (MCP `figure_id`) when
there is more than one selection. This reads the saved ID, revision, project
generation, exact `revision_token` and available `edit_targets` without
rendering or modifying the file. To change an axis title, major ticks or an eligible ordinary XY line
color in place, use
`sciplot plot intent FILE.sciplot --request REQUEST.json --json` or daily MCP
`sciplot_plot_intent`, with the file as `plot`. Use the returned plot ID,
revision as `base_revision`, and the exact axis or curve ID as `target_id`. Apply
the reviewed plan's returned `apply_request` unchanged. This binds the selected
figure's content even if two copies share a revision number. Success is reported
only after the file is replaced.
Save the first ordinary XY figure directly from original data with
`sciplot task create ORIGINAL.csv --x temperature --y heat_flow --project-file NEW.sciplot --json`
or daily MCP `sciplot_task_start` with `sources`, `intent` and `project_file`.
This is the default workflow for new editable ordinary XY plots. The command creates one
new project file at the supplied path and does not overwrite or export. Directory handoff
through `--out` or `formats` is a separate workflow; it does not replace a project file.
Use `--x-min/--x-max` and `--y-min/--y-max` to set a display window in the
displayed units. This does not filter measurements or bypass the positive-value
requirement for a logarithmic axis.

Saving audits the figure without rendering PDF or TIFF. To deliver PDF alone
or PDF with 300 dpi TIFF, select the saved revision with the separate
`plot export` command, using the opened figure's `revision_token` with
`--revision-token JSON_FILE` (MCP `handoff.expected_revision`). To add a separate figure to the same file, use
[`task create --append-to` / `sciplot_task_start`](skill/references/saved-work-continuation.md#append-an-independent-ordinary-xy-figure)
with the original data, ordinary XY intent and current project generation. This
append creates no exports and preserves all existing figures and revisions.
To add an original curve to an existing figure instead, use
[`plot add-series` / `sciplot_project_file_add_series`](skill/references/saved-work-continuation.md#add-one-original-curve-to-an-existing-figure).
Revised original files for one independently sourced curve use
[`plot replace-series-source` / `sciplot_project_file_replace_series_source`](skill/references/saved-work-continuation.md#replace-the-original-for-one-saved-curve).

On a Qt desktop, `sciplot plot editor PLOT` opens the exact Managed FigureSpec v2
`plot` path from that summary. The native view is read-only. Choose an axis,
check the before/after values and save through the same plot transaction used by
CLI and MCP. For major ticks, enter comma-separated numbers or clear the field
to restore automatic ticks on current-view figures. The editor saves standalone
projects back to the same `.sciplot` file. When opening a multi-figure project,
choose the figure in the editor or pass `--figure PLOT_ID` to open it directly.
Axis edits leave the scale, units and data intact. Eligible ordinary XY
figures also offer a curve color editor. It changes only the selected line mark,
not its point markers or original data.
If another client saved first, read the latest revision and choose the change
again; the editor will not overwrite it. A missing current verified native
artifact must be rebuilt through the existing project command before editing.

`task style` selects represented series by stable ID or a unique source/display
label. For ordinary FigureSpec v2 measurement line/point layers, color updates
both line and point symbols; width updates line marks only. Existing line
patterns, marker geometry, opacity and unrelated explicit styles remain intact.
Point-only layers accept color, while line width requires an actual line mark.
Ambiguous selections and unsupported v2 mark families reject before saving a
style request. Existing
v1/Legacy properties and their review requirements remain in force; v2 uses its
advertised generic style risk and color schema.
Represented curves support display names and hide/show edits while retaining
their complete source data. In figures with auto/fixed endpoint rules, automatic
axis endpoints follow visible curves while explicit limits remain fixed. Showing
a retained curve restores its contribution to the automatic window; manual ticks are never
silently dropped. Older saved numeric windows retain their original behavior.
Legend contracts expose column count and complete
member order, retaining hidden members for later restoration. Managed line styles
use the existing native pattern catalog, including `dash-dot`; saved `dash` and
`dot` spellings still replay. Export checks the requested layout. An
original-value Managed XY view can
[append a new original table](skill/references/source-append.md) through a
scientific preview in the same plot. The program reads its columns and validates
quantities, units and scale domains before acceptance; existing styles and axes
stay bound to that plot.
An unused response pair or an exactly identified independent Test block from
the same unchanged original file can be appended through that contract. The
literal Test name remains the scientific sample; display aliases are separate.
Registered numeric unit conversions require explicit target units matching the
current axes. An already bound response and overlapping rows cannot be duplicated
by changing its label or visibility.
After an uncertain reply, retain the original plot ID, base revision and
idempotency key. `plot describe` exposes the frozen pending receipt and its next
step; `plot resume` loads that exact saved request under the existing source,
native and revision guards. A pending preview still requires its bound decision,
and a committed edit can continue export without applying it again. CLI, RPC and
MCP share the same recovery owner.
When authority is unknown or the figure is a LegacyPlot, omit the scope for the
unchanged full open. Reuse that response; legacy imports retain their full open
behavior and native coverage, with no automatic conversion to ManagedPlot.
The managed summary also includes `rebuild_explanation`: observed changed input
reasons, affected descendants from the saved dependency graph, and nodes not
marked invalid by those observations (first 32 IDs plus the total count). That
last list is not a verified future cache hit; `verified_reused_nodes` stays empty
until execution validates reuse.
The summary reads fingerprints and build receipts but does not run scientific
transforms, native inspection, compilation, rendering or export. For a changed
native artifact it defers inspection, retaining the explicit external-mutation
resolution action; the full description retains its existing inspection behavior.
An observed renderer-identity mismatch can be a rebuild trigger even while saved
input status is current and the saved graph marks no node invalid.

The same patch surface covers supported axis limits, legend placement/visibility
and managed annotations. FigureSpec v2 also exposes supported legend locations
and annotation coordinates through the same typed contract. View and figure
coordinates are presentation edits within `[0, 1]`; data coordinates require
scientific intent. Template creation separates the format, theme and explicit
data binding, then produces one final export. A saved native-only change can return
one audited reimport preview; source or mapping changes still require their
scientific workflow. The local service reuses its native worker between operations.

Creation replies include `plot_objects` handles for supported continuation.
Prepared rheology figures use the same describe/patch/decide/resume/export surface
for advertised legend and existing-note edits, retaining saved VSZ authority.
The program reads current native values, checks unchanged scientific evidence and
preserves unrelated native settings. Each selected figure can be edited and
exported independently of optional suite figures; a presentation delta does not
resubmit numerical arrays or repeat the scientific analysis. Inspect the returned
capabilities before choosing an operation. Native revisions are content-bound
identities, while Managed revisions retain their existing revision sequence.

For a common presentation change, use one bounded local entry:

```bash
sciplot task edit TARGET --intent '换配色 tol_bright；统一字号 9pt；图例字号 7pt' --task-dir STABLE_EDIT_DIRECTORY --json
```

The clauses and palette names are exact. Font family and legend controls depend
on the saved figure's advertised authority; unsupported changes are rejected
before applying any part of the request. Keep `--task-dir` stable from the first
call to recover an uncertain reply. A pending preview still needs its returned
revision-bound continuation. Raw values and scientific hashes remain unchanged.
For saved ordinary figures, export checks legend clearance against current
native geometry. Generation-time diagnostics remain available as history;
stale or unsupported native measurements cannot establish a current pass.
See [common saved edits](skill/references/saved-figure-edit.md).

If a source or project moved, `task continue SOURCE --search-root KNOWN_FOLDER
--json` finds exact source matches in a bounded folder search. Identical copies
remain separate choices; select the returned exact `--target` within that folder.
An exact known .sciplot target is rechecked directly. An unavailable recorded
original may still match the archive; if the match is to a retained version,
only the returned historical revision is opened read-only. No original is
rebound or recreated. The macOS welcome screen offers the same lookup within an
explicitly chosen folder.
See [find and continue saved work](skill/references/saved-work-continuation.md).

### Deliver, move, or make a separate copy

| What you want | Command | How to recognize the result |
|---|---|---|
| **Deliver figures** for a paper | Use `plot export` for [only PDF or PDF + TIFF](skill/references/managed-delivery.md#copy-one-current-figure-without-its-editable-or-source-files), or [`plot deliver`](skill/references/managed-delivery.md) for a full handoff of directory-backed plots with figures, plotted data and editable VSZ snapshots. | A selected export lists only the files you requested. The full handoff reports `mode=native_snapshot` and `portable_managed_project=false`. It does not move or create a Managed project. |
| **Move the same project** to another location | Move an existing `.sciplot` file and open it at its new path. For a directory Store, use [`project bundle-export` then `project bundle-import`](skill/references/saved-work-continuation.md#relocate-an-existing-store). | The project ID, generation and history stay the same. A directory import returns the new `project` path without transferring host permissions or outside deliveries, and does not remove the old directory. |
| **Save As** to edit a separate copy | Use [`project save-as-file`](skill/references/saved-work-continuation.md#save-a-separate-standalone-project) for all supported current figures in a `.sciplot` file, or [`project save-as`](skill/references/saved-work-continuation.md#make-a-new-independently-editable-copy) for one current directory-based Managed figure. | The separate project and copied figures get new IDs and begin at revision zero without old history. The original stays unchanged; these commands do not export figures. |

[Selected paper figures](skill/references/paper-figures.md) explains how to
package an ordered figure selection across saved projects. Use the exact plot
handle and revision to select one Managed figure from a multi-figure item.
To audit the plotted values without an entire package, [export only plotted data
CSVs](skill/references/managed-delivery.md#export-only-the-plotted-data-columns).
For a separately editable native copy, [export only one Veusz
file](skill/references/managed-delivery.md#export-only-one-editable-veusz-file).

AI-driven panel assembly brings saved figures and microscopy images or diagrams
onto named physical pages in one `.sciplot` project. A source change reports
which placements need review. Update the chosen placement and export just that
page to a new PDF; other pages and earlier exported PDFs are not changed. The `compose` commands and matching MCP tools use one
saved layout, revision and history. A bounded batch
sets panels, grid spans, millimetre gaps, panel letters and image crops. There is
no manual workbench: historical `compose open` reports `manual_composer_retired`
without reading or changing the layout.

Supported scientific panels reflow through native Veusz at the target size;
PDF text and scientific graphics retain physical size. `compose export` produces
vector PDF, TIFF and editable layout/native sources.
For layouts with only existing PDF diagrams and images, `compose export-pdf`
writes a standalone PDF without native rendering or a delivery package. Source drift,
unsupported native geometry and actual text clipping block export with a reason. Preview images
do not certify target-size export readiness. See the
[panel assembly route](skill/references/panel-assembly.md).

[Performance radar figures](skill/references/performance-radar.md) now show units,
raw axis ranges, improvement direction and the declared normalization formulas.
Radius is dimensionless, and polygon area is not an overall score. The fixed
60 × 55 mm scientific plot panel keeps its coordinates; a new one-column radar
uses a 120 × 55 mm page with a reserved interpretation panel. Conflicting explicit
page dimensions are rejected. Existing saved VSZs retain their visual authority.

Template-based `plot.create` now creates a **ManagedPlot** by default for the
supported Cartesian and FigureSpec v2 contracts. Its SciPlotDocument is authoritative:
resolved PlotIR compiles into disposable VSZ, previews and PDF/TIFF. Keeping raw
sources and the standalone `.sciplot_documents` store supports rebuilding deleted
artifacts with `plot export`. For figures attached to a SciPlot project, keep the
complete project directory and original data: its saved history and source versions
belong to that project. An exported VSZ/PDF or an old semantic-folder copy alone
is not a complete project backup. Source/transform/executor updates require explicit scientific
intent; theme edits preserve scientific identity. Fixed-file external scientific
executors carry interpreter/script hashes and provenance and require an exact
[host grant](src/sciplot_core/host_grants/README.md) before new execution. A saved
descriptor or AI request cannot grant that permission. Unknown manual Veusz
changes block rather than enter the canonical document.

You can create, edit and export through an AI client. To edit a supported
Managed plot yourself, use the native `plot editor` described above. SciPlot uses Veusz internally:
ManagedPlot compiles its authoritative document into VSZ for native rendering,
while a LegacyPlot keeps its saved VSZ as the complete visual baseline. VSZ is
therefore still part of the current project and editable delivery; a rebuildable
Managed artifact does not mean the rendering backend has been removed.

To open or redraw an archived plot without creating an editable project or
rewriting its saved content, use:

```bash
skill/scripts/sciplot plot open OLD_PROJECT --json
skill/scripts/sciplot project legacy-redraw OLD_PROJECT --out NEW_DIRECTORY --formats pdf,png_300 --json
```

Use `--figure` to select a registered figure in a multi-figure project, or
give the exact saved `.vsz` instead. The new output directory must be outside
the original project. Redraw uses the first page of the selected saved native
document as-is, not the current recipes or raw-data pipeline. If the VSZ links
external data, the original linked files are still needed.

For a copied delivery with its current `SciPlot_delivery.json` and unchanged
primary VSZ, use `skill/scripts/sciplot studio COPY --export pdf,tiff_300 --json`.
This writes a new sibling directory named `COPY_exports`. Use `--out` to
choose another new directory outside the copy and original project. The copy
stays detached. Use `--prepare-only` without `--export` to inspect it.

For new-format editing, make a separate Managed project:

```bash
skill/scripts/sciplot project legacy-convert OLD_PROJECT --out NEW_DIRECTORY --json
```

Conversion currently accepts one page with one ordinary linear Cartesian XY
curve and embedded finite values. A single recognized unit at the end of an
axis label may be reused. If a label is ambiguous, use `--x-unit` or `--y-unit`
to specify the original unit explicitly. Unsupported settings, objects and
layouts are rejected before creating the copy. If conversion is interrupted
after it starts, rerun the exact same command to continue the pending copy.
The new copy preserves the exact
plotted values and units, but uses Managed layout and typography. To reproduce
the original appearance, use `legacy-redraw`.

New Managed native builds are saved in an owned staging directory, audited and
previewed before the complete VSZ is published without replacing an existing
file. An interrupted save can leave diagnostic staging files; retry never
adopts an unknown partial native file as a successful build.

Existing saved VSZ figures can be opened or redrawn read-only. To edit a supported
XY figure, convert a separate copy with `sciplot project legacy-convert`. Explicit
`mode: legacy` only resumes an existing frozen template creation; it cannot start
a new one. Unmigrated source-only tasks retain their compatibility workflows.
FigureSpec v2 adds physical single/concat/grid
composition, independent scientific Scales and visual Axes, seven generic Marks,
scoped themes, semantic legends and data/view/figure annotations. Dual Y and
multipanel scientific figures use this common grammar. Native text bounds and
scientific mapping checks gate export; soft layout warnings remain explicit.
Arbitrary native features and non-deterministic execution remain unsupported.
Unmarked FigureTemplates retain the extracted `sciplot-house-style-v1` visual
contract. New semantic figures bind `sciplot-house-style-v2`, using the same
style values with dedicated logarithmic minor ticks and inside-best legend
placement that respects both displayed axis directions. Extremely narrow
ranges keep the retained legend fallback.
Omitted layout uses the original 60 × 55 mm panel and fixed physical
margins. New semantic tasks select a versioned presentation policy that reserves
additional space for decorated right/top axes before native compilation. Older
saved figures retain their layout interpretation. The resolved layout records
the selected policy. Single-axis defaults and
theme/figure/view/layer/mark overrides stay explicit. Existing unbound
Managed revisions and fully explicit Cartesian v1 templates retain their saved
presentation. Old-versus-new visual regression is independent of rebuild QA.
See [rendering contract](docs/DESIGN_RENDERING_CONTRACT.md),
[Figure grammar, schemas and capabilities](docs/DESIGN_FIGURE_GRAMMAR.md) and
[managed authority guarantees](docs/DESIGN_MANAGED_PLOTS.md).

Real historical mechanical and PP frequency-sweep deliveries now have independent
golden-master profiles: frozen accepted artifacts, fresh legacy production replay,
and ManagedPlot must pass native structure, data, environment and raster checks.
See [research compatibility profiles and evidence](docs/RESEARCH_COMPATIBILITY_PROFILES.md)
for exact coverage, the bounded mechanical antialias difference, and unsupported cases.

Ordinary raw creation starts with the registered scientific plan. For verified
CSV/TSV inputs, `task create`, structured `task start`, plain source-based
`task group start` items, and MCP task creation use the same Managed admission.
Eligible `project create` and source-only `plot.create` share the scientific
proof. A task reports why it used native compatibility; a Managed execution
failure never changes its authority. Verified default coverage:

- Single-sample UV–vis, DSC, TGA, DTG, XRD and SAXS keep their original
  coordinates, units and registered analysis. SAXS retains its logarithmic
  intensity axis and 120 × 55 mm frame; XRD retains its qualitative Y axis
  and uses zero as an automatic lower bound only for nonnegative data.
- FTIR accepts one explicitly identified response mode per file. Eligible
  single spectra retain a quantitative Y readout. Fully bound, same-mode
  paired tables also retain the default multi-spectrum stack, with its
  display-only offsets, sample labels, descending wavenumber and per-spectrum
  analysis. When choosing named samples for an unshifted CSV/TSV overlay,
  spectra may end on different rows. Only completely empty trailing sample
  cells are excluded; a missing coordinate within a spectrum is not filled.
- GPC–SEC accepts eligible single calibrated molar-mass/`dW/dLogM`
  distributions, including the exact supported adjacent `g/mol` and blank
  distribution unit row. The registered column header, not a user statement,
  establishes the dimensionless distribution.

Separately, supported standard `rheology_frequency_sweep` mean workflows
create a Managed group for the complete selected figure plan. This includes
ordinary tasks and the public `project create` route. It requires exact
condition and replicate bindings and supported metric origins and units.
The returned figure IDs and document handles distinguish the individual
figures; an ordinary default plan has four.

These are scoped routes, not a migration of every family or input shape.
Unverified variants, custom profiles or mappings may still use an existing
compatibility path. Once a Managed creation is admitted, runtime or
transport failure does not start a Legacy creation; follow the returned
recovery. See the [ordinary creation guide](skill/references/ordinary-create.md)
for scope, commands and how to inspect existing results. `render --auto` also
uses the production planner; plain `render --template` remains a low-level
plot-ready operation. Use a fresh output directory for each plain render.
SciPlot does not overwrite existing target files or reuse a previous render's
`_veusz` directory. If an export stops after writing a file, the JSON error
lists the files that were written; keep them or retry in a fresh directory.

Frequency instrument exports preserve explicitly labelled temperature Results as
separate traces. Complex-viscosity magnitude is distinct from a recorded real or
imaginary component. With original G′, G″, frequency and compatible unit evidence,
SciPlot can derive the missing magnitude through its recorded deterministic
transform. The [ordinary creation guide](skill/references/ordinary-create.md)
shows the small public coordinate intent; original measurements stay unchanged.
The same semantic attachment route retains quantity/sample/unit rows and each
explicit sample's independent numeric grid, including unshifted spectral
overlays from one multi-sample CSV. Closed machine-header spellings
such as `temperature_C` and `heat_flow_W_g` supply explicit units. Unknown fields
need exact original selectors; missing units need a separate `source_unit`
declaration in the small intent, retained as user evidence. `unit` remains the
requested output unit and never silently supplies a missing source unit.
An explicit coordinate `direction` reuses the existing ascending/descending
display scale; it never reverses, sorts or shifts the source arrays.

## Gallery

These figures were rendered by **SciPlot / Veusz** from synthetic demonstration
data. Standard figures use **60 × 55 mm**; performance comparisons use
**120 × 55 mm**. Click an image for the full-size view.

<table>
  <tr>
    <td width="50%" valign="top">
      <b>Spectral fingerprints, clearly separated</b><br>
      <a href="docs/assets/showcase/v2/curves/stacked-spectra.png"><img src="docs/assets/showcase/v2/curves/stacked-spectra.png" width="420" alt="Five color-matched synthetic FTIR spectra, stacked vertically with direct sample labels"></a><br>
      Compare five spectra with direct labels and consistent sample colors.
      Curves are offset for display; source values are preserved.
    </td>
    <td width="50%" valign="top">
      <b>Rheology, across five decades</b><br>
      <a href="docs/assets/showcase/v2/curves/rheology-point-lines.png"><img src="docs/assets/showcase/v2/curves/rheology-point-lines.png" width="420" alt="Five synthetic rheology curves with 16 supplied points per curve on logarithmic axes"></a><br>
      Distinct markers and a shared color palette make five rheology curves easy to follow.
    </td>
  </tr>
  <tr>
    <td colspan="2" valign="top">
      <b>Five properties. One comparison.</b><br>
      <a href="docs/assets/showcase/v2/performance/performance-radar-rich.png"><img src="docs/assets/showcase/v2/performance/performance-radar-rich.png" width="860" alt="Three colored synthetic material profiles compared across five properties, with incomplete references shown as separate hollow markers"></a><br>
      Compare the balance of properties across samples. Reference materials retain only
      their available measurements; polygon area is not an overall performance score.
    </td>
  </tr>
</table>

<details>
<summary><b>More examples: absorption spectra, distributions, composition, response maps, and scatter comparisons</b></summary>

<table>
  <tr>
    <td width="50%" valign="top">
      <b>Absorption spectra</b><br>
      <a href="docs/assets/showcase/v2/spectra/spectra-rich.png"><img src="docs/assets/showcase/v2/spectra/spectra-rich.png" width="420" alt="Five synthetic absorption spectra with distinct colors and labeled axes"></a><br>
      Bring multiple samples into one consistent figure.
    </td>
    <td width="50%" valign="top">
      <b>Replicate distributions</b><br>
      <a href="docs/assets/showcase/v2/distributions/replicate-distributions.png"><img src="docs/assets/showcase/v2/distributions/replicate-distributions.png" width="420" alt="Five synthetic sample groups, each shown as a box plot with all ten individual observations"></a><br>
      Show the distribution and the individual observations together.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <b>Composition</b><br>
      <a href="docs/assets/showcase/v2/distributions/composition-bars.png"><img src="docs/assets/showcase/v2/distributions/composition-bars.png" width="420" alt="Five synthetic formulations with two components totaling 100 percent each"></a><br>
      Compare the composition of five formulations at a glance.
    </td>
    <td width="50%" valign="top">
      <b>Response maps</b><br>
      <a href="docs/assets/showcase/v2/distributions/response-heatmap.png"><img src="docs/assets/showcase/v2/distributions/response-heatmap.png" width="420" alt="A synthetic continuous response field with a labeled color scale"></a><br>
      Make trends across two variables easy to read.
    </td>
  </tr>
  <tr>
    <td colspan="2">
      <b>Performance comparison</b><br>
      <a href="docs/assets/showcase/v2/performance/performance-scatter-rich.png"><img src="docs/assets/showcase/v2/performance/performance-scatter-rich.png" width="860" alt="Four synthetic samples compared with twelve references using filled and hollow markers"></a><br>
      Put your samples in context. Shading shows the sample range, not a confidence interval.
    </td>
  </tr>
</table>

</details>

[Explore the example data and reproduction notes →](docs/assets/showcase/v2/README.md)

SciPlot supports **mechanics, rheology, DSC/TGA, FTIR/UV–vis, XRD/SAXS, GPC/SEC,
torque, swelling, and material performance comparisons**, using supported
instrument exports and CSV, TSV, or Excel tables. Multi-sheet workbooks and
curves with different row ranges can stay in their original files.

## What you get

Each delivery includes the figure and the files needed to revisit it:

| Output | Ready for |
| --- | --- |
| **Vector PDF** | Manuscripts, presentations, and crisp scaling |
| **300 dpi TIFF** | Submission workflows that require raster figures |
| **Editable VSZ** | Native source for SciPlot and optional advanced Veusz editing, with plotting data embedded |
| **Plotting CSVs** | Inspecting and reusing the source-derived data behind the figure |

Outputs are saved beside your source data in `SOURCE_SciPlot/` by default.
Original files, sample identities, units, and data provenance are preserved.
Missing reference values stay missing.

Normalized stress-relaxation wide tables with explicit `t_s` and
`sigma_over_sigma0` pairs use the ordinary task route, including independent
curve lengths and source-bound column choices. `task create --xscale linear`
retains zero-time observations; `--xscale log` records the explicit positive-time
selection. Neither choice normalizes an already-normalized ratio again. Use
`--choose-columns` when the sample subset needs confirmation. Existing export
QA still applies; style and legend constraints use the saved-figure edit route.
See [ordinary creation](skill/references/ordinary-create.md).

Physical-size and export checks are part of the workflow. Match the final
dimensions, resolution, and styling to your target journal's requirements.

## Your figure stays editable

Keep working with the same AI assistant:

> Make the E0 and E3 curves thicker and show me a preview.

> Reuse these sample colors in my FTIR figure, matching by sample name.

> Show me three style alternatives for this figure so I can choose one.

Saved edits use the same local task and document commands as creation. The AI
queries the current figure and its advertised operations, previews a bounded
change, then saves and exports through the existing transaction and QA owners.
A failed export resumes the saved operation instead of applying it twice.

The React canvas and its browser session are retired. `sciplot edit` reports
`manual_editor_retired` without opening or changing the target. New ordinary
deliveries do not create `Open_in_SciPlot.command`. Recorded historical launchers
remain checked legacy artifacts; reading them does not execute or upgrade them.

Keep PDF review notes on a separate copy so canonical export hashes stay valid.
For a current registered ordinary figure, `project pdf-review-create` creates
that independent copy and records its project/figure/document/export binding.
After marking it in an external PDF tool, `project pdf-review-read` returns
bounded standard annotations for the AI to interpret through the existing typed
edit and preview flow. Reads recheck currentness; marks never execute commands,
change science or send data to a model. Unknown standalone PDFs, flattened marks
and OCR are outside this route. See the [PDF reference guide](skill/references/pdf-review.md).
For small changes, mark a region and comment on it, or highlight existing PDF
text and add a comment. The AI uses the checked original figure and project
together with those positions and words. The marked copy is reference only;
PDF paths are not scientific object IDs.

## Get started

**[Download the source ZIP](https://github.com/tunghsutian-creator/Science-Plot/archive/refs/heads/main.zip)**
or clone the repository below. The current download is source code; a signed
macOS installer has not been published yet.

Source installation requires **Python 3.11+**, a **C/C++ compiler**, and
**Qt 6 development tools**, including `qmake`.

The declared numerical dependency window for this source version is
**NumPy 2.4.6–2.4.x** and **pandas 3.0.6–3.1.x**. Upgrading outside that window
requires a compatibility review. These bounds define the compatibility target;
they do not certify every admitted combination. The concrete references used
for these checks are:

| Reference | Python | NumPy / pandas / SciPy | PyQt / loaded Qt |
| --- | --- | --- | --- |
| Local macOS native runtime | 3.14.7 | 2.4.6 / 3.0.6 / 1.18.1 | 6.11.0 / 6.11.2 |
| Ubuntu 24.04 CI | 3.12.3 | 2.4.6 / 3.1.0 / 1.18.1 | 6.6.1 / 6.4.2 |

These references identify installation and compatibility checks; they do not
certify every combination admitted by the Python 3.11+ language floor. CI pins
its numerical, PDF and image package versions to keep those listed versions
fixed during repair; other dependencies and OS packages can still change.
Its SciPy pin applies only to that Python 3.12
job. Package versions alone cannot reproduce system Qt, native helpers or fonts;
Doctor and the corresponding native/data acceptance remain necessary.

```bash
git clone https://github.com/tunghsutian-creator/Science-Plot.git
cd Science-Plot

python3 -m venv .venv
.venv/bin/python -m pip install -e '.[studio,mcp]'
(cd third_party/veusz && ../../.venv/bin/python setup.py build_ext --inplace)
skill/scripts/sciplot doctor --json
```

If you downloaded the ZIP, open a terminal in the extracted folder and start
with the `python3 -m venv .venv` command. Continue when Doctor reports
`status=ready`. If `qmake` is outside your `PATH`, set `QMAKE_EXE` to its location
before building.

The build resolves `sip-build` from the invoked Python environment, so a direct
`.venv/bin/python` invocation does not require activation. Interrupted binding
generation is retried in a new build directory. Doctor requires all five
vendored native helpers to load successfully.

On macOS, the wrapper uses a matching local Qt runtime from
`.local/runtime/qt/lib` when present. `SCIPLOT_BUNDLED_QT_LIB` selects an explicit
library directory instead. Keep the selected Qt frameworks compatible with the
PyQt platform plugins and native helpers. A Homebrew upgrade can change its
`opt` links independently of an existing virtual environment; restore the
matching runtime locally before continuing native work.

Doctor's `execution_identity` reports the loaded source, checkout HEAD when
applicable, Python, Veusz and runtime roots. Its continuation identifies the
command and environment for the next CLI call. Use this when several checkouts
or an installed command coexist. A Git HEAD identifies checkout metadata;
native execution and uncommitted source bytes require their own verification.
Opening another checkout does not migrate existing projects or running sessions.

Source setup has been checked locally on macOS. Windows and Linux installation
are not yet verified; independent installation and beginner acceptance are
tracked in the [acceptance protocol](docs/INDEPENDENT_ACCEPTANCE.md).

### Connect your AI

SciPlot is a local scientific plotting tool for use with an external AI assistant.
It runs plotting and exports locally. SciPlot itself needs no model API key;
your assistant uses its own model connection.

**With a coding assistant:** give it the repository path and ask it to read
[`skill/SKILL.md`](skill/SKILL.md). Then describe your figure and provide the
path to your data, as in the example above.

**With an MCP client:** add a local stdio server using the absolute path to
`skill/scripts/sciplot` as the command with arguments `mcp --profile daily`.

<details>
<summary>Example configuration for clients that use <code>mcpServers</code></summary>

Replace the example path with your checkout location:

```json
{
  "mcpServers": {
    "sciplot": {
      "command": "/absolute/path/Science-Plot/skill/scripts/sciplot",
      "args": ["mcp", "--profile", "daily"]
    }
  }
}
```

</details>

The CLI works directly without either MCP profile. Both profiles use the same
plotting and validation code. Daily lists common operations for creation, editing,
recovery, export and panel assembly. For registered PDF review copies, low-level
tools and full upfront schemas, use `mcp --profile expert`.
Existing unflagged `mcp` configurations keep the complete catalog; to opt into
the daily catalog, update the arguments and reconnect.

The assistant needs access to your local files. See the
[AI connection guide](skill/references/external-control.md) for CLI and MCP details.

The external AI client controls its own provider connection and disclosure.
SciPlot's CLI/MCP validates the received local command against the current
document, capabilities and scientific contract. It does not call a model to
create or change a figure. Pure provider transport, cancellation and factual
usage contracts remain available to existing integrations; they are separate
from edit authorization. Missing provider usage remains unknown, never an
estimated zero or a fee calculation. Historical native-assistant records have a
strict read-only compatibility reader; the retired dock and history writer are
not part of the current workflow.

## Explore and contribute

- [Example data and figure recipes](docs/assets/showcase/v2/README.md)
- [Advanced workflows: editing, style reuse, comparisons, and source updates](skill/references/advanced-workflows.md)
- [Architecture](docs/ARCHITECTURE.md) · [Development roadmap](DEVELOPMENT_ROADMAP.md)
- [Report a bug or request a feature](https://github.com/tunghsutian-creator/Science-Plot/issues)

For small code changes, run `skill/scripts/sciplot verify --quick` for reviewed
short checks. If no short check covers the change, the command reports it as unverified. Add `--base main` to include committed
branch changes or `--plan-only` to inspect selection. This is development feedback;
the [development guide](skill/references/development.md) keeps full merge/release
acceptance separate.

If SciPlot helps with your research, **star the repository** to help other
researchers discover it.

Licensed under [GPL-2.0](LICENSE). See [third-party notices](docs/THIRD_PARTY_NOTICES.md).
