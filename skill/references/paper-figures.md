# Selected figures for paper delivery


For an explicitly selected portable archive delivery with `mode: "review"` in
Daily, leave out `paper_dir` unless the user chooses a receipt location. SciPlot
holds the review privately. An identical retry finds the same receipt; use its
returned `paper_dir` and exact `review_id` to inspect, cancel, or separately
approve it. The named output is not published by preparing the review. A
cancelled receipt stays cancelled; don't retry it to manufacture a new review.

## One standalone .sciplot

For separate exports from one editable project file, use
`sciplot task paper start --request REQUEST_JSON --paper-dir NEW_CHECKPOINT --json`
or the daily MCP tool `sciplot_paper_start`. Use `task paper capabilities --json`
for the closed request schema. Run
`task paper capabilities --project PROJECT.sciplot --figure PLOT_ID --json`
for each selected figure. Copy the common `project_file` and
`expected_project_id` from those selections to the request root, alongside
`version: 1`, `title`, and `out` (a new output directory). In each `items`
entry, include the returned `plot_id` and `expected_revision`, a unique ASCII
`label`, and only the wanted `formats` from `pdf`, `tiff_300`, `plotted_csv`,
and `source_data`. The last option requires PDF and is available for supported
named DSC/FTIR figures. It adds an original-row CSV tied to that figure's
exact PDF, not all rows or sheets from the workbook.

The items array is the paper order; exports are numbered to match. The
checkpoint is separate from the output, project file and original locations.
Only requested files appear, and the complete set is installed once. Plotted
CSVs are scientific layer inputs, not raw source files. Data-only delivery
from verified sealed layer data does not claim a native print review. The
archive and originals stay unchanged. Printable figures use the existing
native exporter against sealed data, even without the original paths. Repeat the same request or use
`task paper inspect` / `task paper resume`. Choosing a different order,
figure or revision needs a new checkpoint and output. An intact delivery with
advanced originals is historical, and changed delivery files are never replaced.

## Existing selection across projects

`task paper start --group` packages saved figures in group item order and
registered figure order. It selects the originals, not exported copies.

```bash
skill/scripts/sciplot task paper start --group GROUP_DIRECTORY --out NEW_OUTPUT --paper-dir NEW_PAPER_TASK --json
```

Use repeated `--item-id ID` to package every figure from those items.
To select only specific figures across the group, repeat
`--figure ITEM_ID FIGURE_ID` in manuscript order instead. Read the group
item and registered figure IDs with `sciplot task group inspect GROUP_DIRECTORY --json`.
For a standalone Managed figure, use the item's `plot_objects[].plot_id`
as its figure ID. Display labels preserve the original group text, including
Chinese and punctuation. A multi-figure item adds its registered figure title
or ID to the display label. New group filenames use the explicit order and
registered item/figure IDs, not label text. Use `--title TITLE` to override the
group title.

- A Managed selection binds each figure's canonical `plot`, `plot_id` and
  current `revision`, including each registered frequency figure in order. It
  uses the [Managed delivery](managed-delivery.md) publisher. To deliver exact
  Managed figures from outside the same group, use that route
  with an ordered explicit `plot deliver` request.
- A Legacy selection retains the saved native version and existing paper
  publisher. Its creation, presentation and export child tasks must finish.
- Mixed Managed and Legacy figures require separate packages. Neither route
  advances group tasks, accepts a pending review, or redraws a missing export.
  Follow the failed figure's recovery advice and retry when its exact saved
  export is current.

The paper checkpoint freezes the selection once. Repeat the same start command
or use `task paper inspect` for a read-only status check; `task paper resume`
retries that frozen request. A different selection, order or revision needs
both a new checkpoint and a new output. A completed package is a frozen
snapshot; its original figures may subsequently advance. Inspection checks
current originals and the published byte inventory without a fresh native audit.
The Legacy `--request` format and its original start/inspect boundary are
unchanged.

For an explicit **Legacy** cross-project selection, use the existing v1 wire:

1. Query existing projects with `project inspect` for their registered figure IDs.
   Read the selected version with
   `sciplot task paper capabilities --project PROJECT --figure FIGURE_ID --json`.
   Copy `project`, `figure_id` and `expected_version` into each request item; add
   a safe unique `label`. The full request schema is returned by
   `sciplot task paper capabilities --json`.
2. Write the explicit list following [paper-figures.json](paper-figures.json).
   `items` array order is the paper order. Stems are `001_LABEL`, `002_LABEL`,
   and so on. Labels accept ASCII letters, digits, `_` and `-` and must be unique
   including case. `out` is a new caller-selected external directory outside all
   original sources, native imported data, projects and deliveries.
3. Run `sciplot task paper start --request REQUEST_JSON --paper-dir PAPER_TASK
   --json`. Keep the task receipt outside source/project/output directories.
   Development requests, checkpoints and outputs belong under ignored
   `.tmp_verify/`; ordinary deliveries use the explicitly selected destination.
4. Inspect or retry with `sciplot task paper inspect PAPER_TASK --json` and
   `sciplot task paper resume PAPER_TASK --json`. Resume retains the same list,
   labels, ordering and exact source/document versions. Source, spec, figure ID,
   saved VSZ or sealed stage changes require inspection and a new selection.

Completed start replay, inspection and resume preserve the historical task
receipt and frozen selected versions.
It offers delivery only while both the complete package inventory and those
source versions remain current. Changed package bytes or members return a blocked
preserve-and-new-selection repair, with no overwrite. Changed original sources or
semantic/native revisions leave an intact package labelled historical and require
reviewing the changes before starting a new selection in a new output.

The package uses existing `figures/`, `project/` and `data/` delivery directories.
It contains one PDF, one `_300dpi.tiff` and one editable VSZ per selection,
selected plotted-data CSVs, `data/figure_sources.json`, a CSV source/version
index, and `Open_in_Veusz.command`. The manifest records exact original project,
figure, request/spec/VSZ/source versions, actual scientific and native state
seals, and portable document hashes. It is immutable delivery evidence, not
another scientific or editable document authority.

The original saved project is read only. Packaging copies the existing current,
QA-bound PDF/TIFF bytes from its sealed publication run. It never renders or
exports a figure merely to package it, regenerates data, reapplies edits or
changes an existing delivery. Missing/stale publication, export, request, native
or spec evidence returns `paper_publication_unsealed`/`paper_publication_changed`;
finish the original export explicitly before making a new selection. A sealed
publication must also have completed its original rule, QA and delivery gates;
a passing artifact QA inside an unfinished or blocked publication is insufficient.
A missing completion record blocks capture rather than being assumed successful.
Its complete file inventory is guarded during capture, retries and
publication. Native Save, source inspection and scientific audits still execute;
this route does not claim zero native calls.
Current saved native presentation, including legitimate manual styles, passes
through secure native Save and actual scientific audits. Registered canonical
project figures are supported; standalone VSZs, moved snapshots and ManagedPlot
artifact caches cannot acquire original-project authority. Unsupported or missing
ManagedPlot canonical bindings are not guessed or relabelled as legacy projects.

Actual native linked data join the exact source closure. Only inputs consumed by
selected documents are copied into `data/imports/`, and Veusz serializes relative
imports. Copies securely reopen with matching complete native state and scientific
audits while the sealed original PDF/TIFF bytes are copied unchanged. A moved package opens as an independent
portable Veusz copy without editing an original project.

Successful single figures are byte sealed in the task's private staging for exact
retry. Failed or uncertain attempts are preserved and new attempts allocated;
unknown files in sealed attempts block reuse. A complete package is privately
built and validated, then the existing exclusive atomic directory installer
publishes it without replacing even an empty destination. Lost-publication-reply
recovery recognizes only the frozen candidate with matching sources and complete
file inventory. Task completion, current sources, artifact QA, human review and
journal acceptance remain separate claims.

## CLI and MCP composition

`sciplot_core.cli.task_paper` provides `register_paper_commands(actions)` for
the shared task parser and `dispatch_paper(args)` for a `task_action == "paper"`
dispatch branch. MCP uses the same `task_papers` functions: `paper_capabilities`,
`start_paper`, `inspect_paper`, `resume_paper`. The closed JSON request schema is
owned by `task_paper_contract.paper_request_schema`.

The group CLI delegates through `task_paper_selection.start_group_paper`, then
the same strict `start_paper` owner. It reads hashed group/child receipts and
registered projects without the gallery/preview path. The frozen group origin
and four per-figure version guards remain in the paper receipt. This is an
ordered delivery, never an atomic edit across plots. MCP's existing explicit
paper request contract remains strict; no generic JSON execution surface exists.

CLI and MCP use these owners directly. Ordinary user instructions use the
shared `sciplot task paper` entry above.

## Deliver one exact panel as it appears on a saved page

To deliver a specific panel without its neighbours, use the existing reviewed
paper selection. Inspect the desired saved layout with `compose archive-inspect`
and copy its complete page token and the actual panel ID. In the ordered
`items` list use `kind: panel`, `expected_page`, `panel_id`, a delivery
`label`, `policy: current` or `policy: exact`, and `formats`. A panel ID
is local to the chosen saved page; two appearances of the same graph may
have different physical frames or crops. Do not substitute the graph's
standalone revision token for the panel selection.

The native Paper Pages workbench uses the same draft and approved native
PDFs. Its review identifies the page and panel separately and shows the
original position, physical frame and actual appearance. CLI
`task paper start/inspect/approve` and the corresponding Daily tools use
the same receipt. When handing off, approve that receipt once rather than
starting an equivalent review in another surface.

Selected native plots can retain PDF, 300-dpi TIFF and eligible Source
Data within the ordinary export contract; artwork does not have measured
Source Data. The chosen panel export excludes adjacent panels and their
resources, not hidden or off-frame information inside the selected panel.
A visual crop is not redaction, and the Source Data still represents the
selected plot's bound measurements. Prior approved whole-page artifacts
cannot be reused as exact panel artifacts.

## Reuse selected previously approved artifacts in a new issue

Use `mode: review` and the same paper workflow. Add a `reuse_issues`
object that names each origin you actually select. For example, use
`"submission-a": {"paper_dir": "old-review-a", "review_id": "<approved review ID>", "delivery_dir": "moved-delivery-a"}`.
The review checkpoint identifies the approval; `delivery_dir` identifies
where its files are now. It does not replace the directory recorded in the
earlier receipt. Choose explicit paths rather than asking the app to search.

For each previously issued page or measured panel you want to carry forward,
copy its exact saved page token into the new item and set
`reuse_from: {"issue_id":"submission-a","page_id":"main","prior_label":"Main"}`.
For an already-issued measured panel include its same `panel_id` both in
the item and in `reuse_from`. Request the already-issued PDF and only the
optional formats you need. For PDF and physical Source Data, use
`formats: ["pdf", "source_data"]`; a TIFF is not required even when the
earlier issue included one. Request a 300-dpi TIFF only if it was already
issued for that exact item. An earlier whole-page artifact cannot stand in
for a selected panel. Set the new
item's label independently of `prior_label`; identical labels in two old
issues do not select the same receipt. Include fresh current or exact saved
items in the same ordered draft without `reuse_from`.

Check `artifact_origin` and the exact selected previews before approving.
Missing or modified selected files block adoption; a missing file in another
old item does not make the selected files invalid or certify the rest of
the old issue. Once the new review has sealed the preview and selected bytes,
the prior delivery folders can go offline. Approve the same new receipt
without finding or reopening them, and inspect that receipt after interruption.
The former single-issue `reuse_issue` remains supported for its unchanged
same-root whole-page workflow with the complete PDF/TIFF/Source Data trio.
Use named `reuse_issues` for selected formats. Do not combine both forms.

## Development verification

The registered local-task owner includes the paper modules and public adapter,
`tests/test_task_papers.py` and `tests/test_task_papers_native.py`. Generic
`delivery/install.py` retains delivery-integrity coverage, and the old
`workflow/rheology_tts_creation.py` seam retains prepared-creation recovery
controls. Synthetic native cases use the supported shared CLI. Real private-source
acceptance remains separate ignored evidence; no private inputs are committed.

## Receive editable exhibits into an existing paper project

Use **project transfer**, not Save As or a paper export, when two independent
donor archives must contribute selected editable figures or layouts to a paper
that already exists. Read each exact figure or page token from the donor and
the project ID and generation from the recipient. Use `policy: current` to
require that exact current revision; use `policy: exact` to transfer a named
historical revision. Give each imported layout a distinct new local page ID
and display name. Native review previews the selected donor visuals, lists
the remapped recipient targets and identifies existing figures and pages
that stay in place.

```sh
sciplot project transfer-review "/workspace/intake-review" --request "/workspace/selection.json" --json
sciplot project transfer-approve "/workspace/intake-review" --review-id "<review-id>" --json
sciplot project transfer-inspect "/workspace/intake-review" --recipient "/workspace/moved-paper.sciplot" --json
```

The exact closed request schema is advertised by Daily
`sciplot_project_file_transfer_review`. The workbench action “核对并导入其他项目…”
opens the same typed selection: write its `donors`, `include_whole_originals`,
and a new `review_dir` in a JSON draft. Optionally carry the same
`transfer_key`. The open recipient supplies its identity and generation; the
draft cannot redirect writes elsewhere. Review adds no recipient generation.
Approval imports the whole disclosed original files and original artwork,
including data beyond visible crops. This is not a redaction mechanism.
Selected publication later exports only the physical source rows used by the
selected PDF. After uncertain approval, inspect the original review instead
of requesting a new one. Use `transfer-cancel` and the exact review ID for an
unpublished review; neither action modifies a donor.

An already converted native VSZ can be selected as an exact editable figure
in a version 1 transfer. Use the chosen .sciplot donor and its observed saved
figure token; similar filenames or display names do not identify the same
measurement. The review lists each whole unchanged native VSZ and its separate
derived XY coordinate table, with units. Those coordinates come from the saved
plot, not original instrument records. Approve the same receipt once, then
continue using the receiving project after the donor and original are offline.

### Continue from an explicitly identified later donor result

Do not use a fresh copy to overwrite a manuscript figure. Use the same
`project transfer-review` or the native intake action with a version 2
request. Quote the exact current donor, the committed `base_transfer_key`
and exact current recipient revision for an existing local plot. In
`decisions`, choose `advance` with `preserve_local_presentation: true` only
for compatible science, `keep` to preserve a local branch, or `import` to
create an independent editable figure. Select any recipient `page_rebinds`
by exact current page token and explicit panel IDs. Other panels stay pinned
and historical outputs stay independently accessible. A conflict is not
consent to change scientific data or discard a local annotation.

Use the official tool's closed request schema for field names. The existing
review, approve, inspect and cancel handles apply to version 2 unchanged;
use the same receipt after a relaunch or move. Review the actual native
before/after PDFs for changed plots and layouts, along with after-only
proofs for new arrivals and the disclosed whole originals.


### Send an editable copy and review its return to the original

Ordinary **Save As** makes an independent copy with no right to update the
original. For a returnable copy choose **交付可返还** in the Catalog or on a
saved page, or send a plan to `sciplot_project_file_editable_handoff`
(`sciplot project editable-handoff ORIGINAL.sciplot --request REQUEST.json`).
Select the exact figure fields, measured curve or named page panels allowed
to return, and read the full-original and full-media disclosure before
approving the returned request. Cropping does not redact the source. Return
rights start only when the original has the saved handoff receipt. If the
output exists but original approval did not complete, the file remains an
independent copy. Look up the same receipt or retry its exact approved
request; do not overwrite the copy.

After editing and moving the copies, open the original and review their
return. Use the native return intake or version 4 of
`sciplot_project_file_transfer_review` with the exact current child figures,
original revision tokens, and each original's handoff ID. Add only the typed
edits saved in each branch. A measured curve proposes `source_measurements`
on its stable layer with a null value; SciPlot derives values and units from
the approved original attachment. Select only the named original panels
whose pins should advance. Read changed physical rows and the complete scope
of any newly incoming original; unselected pages and earlier deliveries do
not change.

If the review identifies conflicts, supply an explicit disposition for
each reported ID. An incompatible scientific dependency cannot be
overridden. Compatible effects stay selected while conflicts are decided.
Review native before/after views, then approve the exact return once using
the existing transfer approval. Check that same receipt after an uncertain
acknowledgment rather than starting a second return. A changed copy requires
a new review. Issuing updated PDFs, TIFFs or physical Source Data is still a
separate `task paper` approval.

### Correct a known scientific or layout mistake from retained history

Use version 3 of the same `project transfer-review` request. This is not a
style rollback, a whole-project restore, or a paper publication. Identify
the exact current project identity and generation, then choose the figures
and named layouts to compensate:

- For each selected figure, provide `label`, exact `current` and `restore`
  tokens of the same plot, and `appearance: keep_current` or
  `appearance: exact_old`. If the current data-dependent mark cannot be
  proven on the old science, choose the exact old appearance or omit that
  figure. Do not silently drop a mark.
- For each selected page, provide its exact `current` token, optional
  retained `restore` token for that same page, and explicit `rebinds`
  containing `panel_id` and local `plot_id`. No unselected panel is
  automatically refreshed.
- When applicable, provide a verified `trusted_issue` and a separate
  `superseded_issue`, each with its `paper_dir` and exact `review_id`.
  The issue is evidence for selected versions, not authority to overwrite its
  exports.

The existing Qt workbench “核对导入、更正或历史恢复…” accepts the same typed
preview selection with `review_dir`; the open project supplies recipient
identity and generation. Review the paired native PDFs and exact original
source hashes. Approve this recovery once to create new revisions. The older
history and both issued directories stay untouched.

Review a freshly corrected publication **separately** using `task paper
start` with `recovery_key`. Use exact saved tokens and
`history_role: superseded` for any explicitly included former evidence.
Current slots must select current corrected evidence. The next publication
always goes to a new directory with its own review and approval.

### Start a reviewed paper project from original instrument files

For an original-source batch that should become one editable project, use
the existing Daily group tools, not six separate project saves. In
`sciplot_group_start`, submit explicit items and `archive_review` with the
one destination project, the named page layouts, and the exact catalog fence
when appending to an existing project. The group retains the whole original
files, not just the selected measurements illustrated by the charts. Use the
advertised request schema for the supported item and layout fields.

When the result is `needs_input`, answer its exact
`next_step.responses_template` through `sciplot_group_resume`. A source
selection is not approval to save. When the result becomes `needs_review`,
inspect the physical source disclosure and the native PDF proofs for each
figure and named page. If a panel is too small to retain its native labels,
use the offered exact layout ID and a `revise_layout` review decision to
submit explicit replacement pages without changing the selected science.
The newly rendered review still needs its own approval. You can view the
same proofs in the Qt pane:

```sh
sciplot task group inspect "/workspace/intake-receipt" --review-ui
```

Choose “保存整个绘图项目（不发布）” in the pane, or hand off the exact
review to AI. In Daily, send `{ "group": "...", "review": {
"action": "approve", "review_id": "<exact ID>" } }` to
`sciplot_group_resume`; `cancel` rejects the same review. From the CLI put
the `review` object alone in a JSON file and use
`sciplot task group resume "/workspace/intake-receipt" --review review.json`.
After an uncertain approval, inspect the original receipt. If the already
saved project moved, use `--recipient "/workspace/moved.sciplot"` on
`task group inspect`, or `recipient` in the Daily inspect request. A move
cannot be used to redirect an unapproved save.

Approval saves the editable project only. To deliver selected PDF, TIFF,
or physical Source Data, start a separate `task paper` review.

### Repeat an approved measurement protocol and compare independent runs

Use the existing group review, not the style-only `task compare`.
Select an approved reference generation and exact figure tokens in
`archive_review.reference_protocol`. Provide the newly measured originals
and explicitly bind specimen identity, physical units and conditions where
needed. Use the reference recipe as instructions for interpreting the new
measurements, never as substitute measurements.

Read the inherited choices and remaining data questions before continuing.
Inspect separately which scientific comparisons are supported, which
observations match and which remain unmatched, and why a changed condition
disallows a numerical comparison. For an incompatible acquisition, retain
its own view only when you explicitly selected that scope. Do not treat a
common label, an adjacent panel or a rendered thumbnail as matched science.

Two recordings can be independent even when they are packaged in one
workbook. For the selected item use `acquisition.reference` and
`acquisition.observed`: each locator supplies `source_sha256`, `sheet`,
`header_row`, `run_column`, `record_column`, `record_kind` (timestamp or
batch), and `protocol_column`. Coordinates are zero-based. Select the
original recorded cells, not a new filename or manually assigned run
label. Review the exact
retained workbook identity, the two disjoint observation ranges, and
the original records of acquisition before treating them as independent.
Non-overlap alone is not proof. If acquisition records are missing,
overlap, or show that the same observations were repackaged, use the
explicit separate scope; it must not produce paired differences. Keep
the physical acquisition evidence separate from specimen matching and
unit or condition checks; all apply before a numerical pairing.

The same Daily group receipt and the native `task group inspect --review-ui`
pane present the prepared figures and pages for one approval. Saving the
comparison does not modify the reference or publish the paper. Use the same
receipt to look up an uncertain acknowledgement after restarting or moving
the project. Selected publication still uses its own `task paper` review.

### Visually inspect selected evidence through MCP

For a held paper review, call `paper_inspect`, then use each selected row's
`visual_uri` with `read_result`. It returns a bounded PNG of that exact
selected page plus the occurrence, original PDF checksum and image checksum.
The separate `uri` remains the original vector PDF for standard
`resources/read` or delivery, not the image inspection route. Two placements
can share PDF bytes while retaining different review evidence.
After restarting or eviction, inspect the same held review again to recover
fresh connection-local links. If the editable archive moved, pass its exact
new location as `project_file` to `paper_inspect` (CLI `--project-file`). This
checks the same selected revisions without approving, changing the archive,
or rendering again. If one result or several together exceed the
session limit, SciPlot shows the available links and reports which previews
did not fit. Use the original PDF when offered, or review a smaller selection.
An image read never approves or issues a draft.
