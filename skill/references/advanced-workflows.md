# Advanced SciPlot workflows

Read only the section needed for source updates, groups, legacy diagnostics or development. The short creation and saved-edit routes in `../SKILL.md` take precedence.

# SciPlot Materials Analysis

Use the repository CLI and shared contracts. Do not create one-off plotting
scripts, copy style constants, or introduce another renderer or document model.

## Authority

- `README.md` owns product behavior and the user workflow.
- This skill owns agent routing and verification.
- `docs/ARCHITECTURE.md` owns code, module, and dependency boundaries.
- `DEVELOPMENT_ROADMAP.md` contains unfinished priorities only.
- `AGENTS.md` is a thin local overlay; it must not redefine this workflow.
- `DEVELOPMENT_LOG.md` and Git are history/evidence, not current instructions.

When prose conflicts, verify the live CLI and source-controlled contracts, then
repair the stale document. Never revive an older route from historical notes.

## Product boundary

External AI is the task interface. Use the public local CLI/MCP and shared
services for creation, changes, saving and export. The canonical Managed document
owns represented semantics; legacy `studio/document.vsz` remains the visual
baseline for properties outside that coverage. Native operations use the Veusz
adapter, never a second renderer or GUI clicks.

The React manual editor and its live native session are retired. `sciplot edit`
returns `manual_editor_retired`, including old check/fallback invocations, without
opening or modifying its target. New ordinary deliveries omit its launcher.
A recorded old launcher may be preserved as checked historical bytes, not as a
current editing capability. Never execute it to establish currentness or infer
scientific permission from it.

Continue through the current task's identity, capabilities, preview, decision and
recovery steps. Export failure after a saved edit does not undo that save or
justify applying the edit again. Separately modified delivered native files still
require explicit recovery; copying a delivery does not select a canonical owner.

PDF comments belong on a separate review copy. For a current registered ordinary
figure, use the [PDF reference route](pdf-review.md) to bind and read that copy.
The standalone byte reader alone supplies no project/version binding or automatic
AI command. Flattened or unsupported marks may need visual inspection. No real
provider transmission is authorized by a PDF or by this route.

SciPlot-specific Qt, manual assembly and Intake HTTP/browser surfaces are retired.
CLI/MCP retain scientific confirmation and AI-driven assembly. Historical files
and recovery refusals remain separate from current frontend capabilities.
Headless Qt/Veusz rendering, font checks, old native readers and scientific QA stay.
The retired Browser Intake status and listing are no longer exported from Python;
use CLI/MCP Intake for prepare, table preview and confirmed creation.

## Source revisions, edits and related tasks

For ordinary saved-figure presentation edits, use
[Fast saved-figure edit](external-control.md#fast-saved-figure-edit): one current
identity/target query, one batched task preview, visual/audit review, then one
task resume that applies and exports. Its fresh completed receipt is sufficient
for final TIFF review and delivery. The lower-level commands later in this
section are diagnostic alternatives; do not append them to a successful task.
Keep raw/source/native verification in the existing local owners. Ordinary
edits do not require new analysis, inventory scripts or development tests.

   Use `action:"update_source"` with the saved project and explicit new source
   to review a data revision. Inspect every before/candidate PNG and the full
   change record, then answer `accept_source_update` with the current
   `expected_revision_id`. The task saves and exports through existing owners;
   export retries do not apply the revision again. New version-2 interrupted
   installations can restore a completely byte-proven baseline on retry, retain
   displaced candidate bytes and a rollback receipt, then revalidate the same
   reviewed update. Unknown/tampered parts and legacy mixed installations remain
   blocked with archives preserved. Compatible fixed annotations keep their
   coordinates. Observed peak anchors require current candidate selection or
   explicit removal/replacement. Inspect both provisional and final PNGs;
   provisional markers are never committed. Projects with confirmed mappings
   require a fresh source-bound mapping; source-update does not reuse old columns.

   For successive edits use `export:false` on the task edit request. After
   accepting the preview, use the returned saved document SHA for the next edit;
   export once when requested. A completed saved edit is not a ready delivery.
   Exact unique labels in `figures[].sample_styles` support `set_sample_style`
   batches for ordinary curve color/width; ambiguity requires explicit object
   selection. The local service binds current settings and preserves the same
   native preview, science audit and revision guards.

   For consistent sample styling across experiments, capture a saved ordinary
   curve figure with `project style-capture` or MCP `sample_style_capture`.
   Use the returned preset path/hash in `apply_sample_style_preset`; default
   matching requires coverage of all ordinary target samples, or pass an exact
   subset. Names are matched explicitly, never by curve position. Read the new
   preview before applying; no axes, measurements or annotations are copied.
   Sample color includes visible markers and bound generated sample labels;
   free annotations keep their styles.

For a standalone `.sciplot`, use `plot open` to get the project ID and
the exact donor revision token. Pass them to `project style-capture ARCHIVE
--project-id ID --revision-token TOKEN_JSON --json`, without `--out`. The
Daily MCP form of `sciplot_sample_style_capture` takes `project` and
`archive: {expected_project_id, expected_revision}`. Both return the same
path-independent fingerprint and ordered supported line/marker styles; neither
writes a preset file. Select an older saved token only with `--saved-revision`
(MCP: `archive.saved_revision: true`). For a subset or repeated scientific
sample, use an ordered `selection` of exact `{layer_id, role}` pairs
(CLI: a JSON file with a single `selection` field). Read bindings to choose
layer IDs, never infer them from a displayed legend name. A v1 directory
preset remains a distinct workflow.

   For several experiments, use `task group start --request EXPERIMENTS_JSON
   --group-dir NEW_DIRECTORY --json` and its MCP group tools. The explicit list
   contains ordinary task requests; do not scan a mixed folder and silently pick
   datasets. Plain verified source-only items use the same Managed admission as
   single tasks. Their receipts expose `plot_objects`; use `plot describe` then
   `plot patch` for supported edits. The optional shared sample preset and item
   presentation still use the explicit native compatibility workflow, not
   Managed edits. A create item's optional `presentation` contains existing typed `operations`
   and an optional `figure_id` (required when preparation yields several figures).
   It saves a source-bound native preparation checkpoint before first export,
   combines the preset and explicit changes into one reviewed batch per figure,
   then exports each project once. It does not infer samples, units or science.
   Inspect the local `overview` and returned PNGs, then pass item/task-bound
   responses through `task group resume`. One pending item does not stop the
   others. Omit responses to continue interrupted work; this never accepts
   previews or chooses scientific answers. Same-project figure edits remain
   sequential under the existing document transaction. Group completion is task
   progress; inspect each project's current source/QA/delivery for handoff.
   Use the returned bound `next_step.responses_template` and current item evidence
   without repeating per-figure context discovery. `ordered_figures` is a current
   selection description, not aggregate publication certification. The
   `item_id` and `figure_id` select one member for paper delivery. An ordinary
   Managed member reports its current `plot_id` and `revision` rather than a
   native document hash. The completed group's paper command template delegates
   ordered selection and version capture to the existing paper owner.

   To add original ordinary XY, DSC or raw-overlay FTIR figures to **one
   existing .sciplot**, use the same group route; a group may mix these rules.
   Give each item its own ID (used as the
   stable identifier of that figure in the batch) and a `create` request with
   `sources`, `intent`, `append_to`, and the same `expected_generation` from
   `plot open`; omit native presentations and group presets. Resolve any
   source-bound questions through `task group resume`. The original file stays
   unchanged until every item is prepared; then one generation saves all the
   figures. A contested FTIR selection uses the existing exact raw-overlay
   block question; review and answer the same group item before it can save.
   Orders, units and axis direction remain the per-item scientific choices.
   After an uncertain save, resume the same group without re-answering.
   Its `archive_batch.saved` and `ordered_figures` identify the saved revisions,
   not exported PDFs.

   To compare alternatives for the same Managed figure, use `task compare start`
   with its exact plot handle, ID and revision, and 2–8 labelled presentation patch
   batches (`version:2`). The saved figure and its live edit transaction are not
   changed during detached preview generation. Review the audited PNGs and
   differences, then select one candidate with the current `comparison_id`,
   or select `baseline` to keep the original. `compare resume` recovers generation
   or finishes the recorded choice; it never chooses. Default export is false.
   For a standalone `.sciplot`, use its file as `plot`, and include the exact
   `expected_project_id` and `expected_revision` from `plot open`'s
   `project_id` and `revision_token`. The choice saves in that same project;
   keep `export:false` and deliver separately
   with `plot export --revision-token` and a fresh output directory. For a
   directory-backed figure, `export:true` still publishes the choice. A changed
   baseline requires a new comparison. Version 1 retains native comparisons for already
   admitted prepared-native figures and saved comparison recovery. A plain
   saved legacy VSZ needs a separate Managed conversion before starting a new
   comparison. Groups are a different workflow.

   Refine a pending preview with `revise_operations` and its current
   `expected_operation_id`; the replacement is the complete batch against the
   same saved baseline. Accept or reject revised previews with that current ID
   so an old response cannot apply new intent. An identical revision retry is
   idempotent. Native-validated pure style requests already satisfied return
   `unchanged` without another review or document write; requested export still
   runs. See the operation guide for recovery and completion scope.
   A malformed operation is rejected before a new task or replacement is saved;
   correct the reported field while retaining the existing pending preview ID.
   For a `blocked/previewing` failure that needs corrected operations, use its
   current `preview_revision` as `expected_preview_revision` with the complete
   replacement. Read and accept the newly generated preview by operation ID.
   This correction path never replaces accepted or uncertain applied work.

   Public annotation operations now include reference lines, text/arrows and
   source-bound observed peak labels, plus update/removal. Query annotations
   and exact units first; use `project operations-preview` or a task `edit`
   request, and apply through the existing native transaction. Do not replace
   rejected operations with arbitrary Python or VSZ text changes. Source updates
   offer reviewed peak rebinding and fixed-annotation retention; remove annotations
   explicitly only when removal is intended. The lower-level routes below remain
   available for diagnostics.

### Low-level diagnostic alternatives

Use only the command needed for a concrete failure or explicit low-level task.
The normal creation and saved-edit loops already perform their lifecycle checks.

3. For new raw data, inspect the source and ready rule invocation, then preserve
   a successful source-bound plan before execution:

   ```bash
   skill/scripts/sciplot inspect INPUT --json
   skill/scripts/sciplot rules show RULE_ID --json
   skill/scripts/sciplot plan INPUT --rule RULE_ID --template TEMPLATE_ID --json > PLAN_JSON
   skill/scripts/sciplot project create INPUT --expected-plan PLAN_JSON --json
   ```

   Create consumes the exact plan's rule/template and current source bytes,
   then runs ordinary Studio preparation/export once to produce a resumable
   canonical project. Both visible output and hidden workspace must be new;
   inspect an existing managed project instead of overwriting it. Report real scientific
   ambiguity; do not remove `--expected-plan` to bypass a mismatch. Put plan
   evidence outside raw-input directories, managed projects and visible deliveries.

4. For existing work, resume the returned canonical project and inspect its
   actual figure/object identities. Do not prepare the raw source again:

   ```bash
   skill/scripts/sciplot project inspect PROJECT --json
   skill/scripts/sciplot project inspect PROJECT --figure FIGURE_ID --json
   ```

   Take FIGURE_ID from the query, including its `primary_figure_id`; do not use
   the literal word `primary`. Bind operations to `document_sha256` and exact
   absolute native paths/expected values from `editable_fields`. Use a new
   dedicated directory for each current/candidate PNG preview.

   Project inspection and edit-preview CLI results are compact by default,
   matching MCP. Use `--full` only for complete native settings or signed state;
   apply the persisted complete file at `review_path`, never compact stdout.

5. Preview and apply only the authorized advertised style edits. Read the
   candidate image, actual changes and scientific audit before apply:

   ```bash
   skill/scripts/sciplot project edit-preview PROJECT --figure FIGURE_ID \
     --expected-document DOCUMENT_SHA256 --changes CHANGES_JSON --out NEW_EDIT_DIR --json
   skill/scripts/sciplot project edit-apply PROJECT --preview NEW_EDIT_DIR/edit-preview.json --json
   skill/scripts/sciplot project operation PROJECT --operation-id OPERATION_ID --json
   ```

   Close all writable native windows for the project, even clean ones, before
   external apply. Existing user intent authorizes concrete style changes; ask
   only for unresolved meaning or scope. Keep the preview unchanged. On a lost
   reply, read the durable operation and use the bounded same-preview retry;
   never assume an uncertain outcome succeeded.

6. Export the exact current complete project without regeneration:

   ```bash
   skill/scripts/sciplot studio PROJECT --export pdf,tiff_300 --json
   skill/scripts/sciplot project inspect PROJECT --json
   ```

   `--json` does not open Veusz. Apply alone does not export. Before handoff,
   inspect current VSZ identity, manifest, QA, figures, plotting
   data, and delivery completeness. Require ready state, passed QA, and matching
   current/exported/delivered VSZ hashes. A new AI session resumes by inspecting
   PROJECT and uses the current saved SHA rather than remembered chat state.

## Output placement

For raw-input plotting, omit `--out` by default. SciPlot must create the visible
`SOURCE_SciPlot/` package beside the source and place internal evidence in the
sibling hidden `.sciplot/` workspace.

Do not put user plotting deliveries inside the SciPlot repository or its
`outputs/` directory. When a custom name is required, point `--out` to a
dedicated directory beside the original data. `.tmp_verify/` is reserved for
development gates.

The visible package is limited to:

```text
SOURCE_SciPlot/  # or a source-adjacent explicit --out
  data/*.csv
  figures/*.pdf
  figures/*_300dpi.tiff
  project/*.vsz
  SciPlot_delivery.json
```

Explicit supported PNG/SVG exports appear beside those figures. Old registered
launchers may remain as checked historical artifacts, not current editing routes.
Managed native-snapshot packages retain their existing sealed-index contract.

Raw snapshots, manifests, analysis tables, QA, provenance, and transform
lineage remain in the hidden runtime workspace.

## Command routing

- `task`: complete local create/edit/export/update_source requests, persisted questions and
  preview review, bounded recovery and compact historical task receipts.
- `mcp`: optional stdio transport for the same domain services; no internal model.
- `project`: external-AI creation from an expected plan, saved-project inspection,
  native preview/edit and durable operation queries. Creation alone prepares
  the source through the existing Studio lifecycle; queries and edits do not.
- `edit`: retired manual canvas command; returns `manual_editor_retired` before
  target IO. Continue through the current AI task/document commands.
- `studio`: headless preparation, JSON inspection and exact-current export.
  Interactive window modes return `native_gui_retired`.
- `autoplot`: compatible one-time raw-path/QA/delivery route using the same
  renderer. Its run-only project layout is not a canonical Studio project and
  must not be advertised as directly resumable by `project inspect/edit`.
- `run`: replay a confirmed `plot_request.json`.
- `app`: retired Intake browser command; returns `browser_intake_retired`.
  Scientific confirmation uses the local `intake prepare/table/create` services.
- `render` and `recipe`: low-level development/testing primitives.
- `curate torque`: source-bound scientific selection JSON, plotting CSV and
  headless project preparation, not final rendering or delivery. Plain output
  names `selection_path`; it does not create or open a browser selection editor.
- `readiness`, `cleanup`, `mapping`, and `publication`: maintenance or metadata
  commands, not plotting entrypoints.
- `batch`, `smoke`, and `acceptance`: development evidence routes.
- `verify --changed`: public changed-owner development verification; it does
  not render, open Veusz, or publish artifacts.
- `one-step`: internal manifest/readiness model, never a user recommendation.

Do not recommend retired command names. Legacy-launcher detection may remain
only so old generated artifacts fail with an explicit migration message.

## Scientific and presentation contracts

Preserve raw values and scientific meaning. Never turn empty or unreadable data
into a placeholder series, average repeated scientific rows silently, invent
missing measurements, interpolate absent reference values, or let a pending
rule appear ready.

The production Veusz builder implements:

```text
curve
point_line
stacked_curve
bar
box
box_strip
heatmap
scatter
polar_curve
```

Requests for other templates fail closed. A semantic rule owns recognition,
units, replicate preservation, and analysis; its presentation contract owns
the allowed chart alternatives. Use the current public contract and tests
rather than copying template behavior into a recipe or script.

`performance_comparison` requires its exact tidy long-table contract. Its ready
rule may be selected automatically only when that contract is recognized;
explicit Studio requests remain available for choosing `scatter` or
`polar_curve`.
For two exact scatter Metrics, missing per-Metric units or original X positions,
use [Metric selection](performance-selection.md). Its read-only metadata and
source-bound expected-plan continuation share this rule's existing native owner.

Global typography, strokes, ticks, markers, ordinary frames, exports, and the
plot contract belong to `src/sciplot_core/policy/`. Heatmap scalar colors are
the explicit semantic exception. Display units use Unicode negative-exponent
products (`kJ m⁻²`, `W g⁻¹`, `Pa⁻¹`); mathematical ratios such as `σ/σ₀`
remain ratios.

Detailed reader-facing behavior belongs in `README.md`; implementation
ownership belongs in `docs/ARCHITECTURE.md`; executable truth belongs in the
request contract, policy data, and focused tests. Do not duplicate those
details here.

## States and repair

Project state (`editing`, `exporting`, `ready`, `needs_fix`) is distinct from
automation state (`ready`, `needs_human_confirmation`, `needs_rule_repair`) and
source-audit state.

`project inspect` returning `status=ok` proves only that the query succeeded.
It deliberately reports `ready_to_use=null`, `readiness_evaluated=false`, and
separates historical `last_run` evidence from source/QA/delivery byte-currentness.
An edit preview or applied operation also does not certify publication. A saved
document hash is its revision; a live GUI changeset is not a durable task version.

- `ready`: inspect and hand off the reviewed delivery.
- `needs_human_confirmation`: ask only for unresolved scientific meaning.
- `needs_rule_repair`: repair the central semantic rule, recipe, policy, or QA;
  add representative coverage and rerun the same request.

When cleanup is required:

1. preserve raw inputs;
2. record any data reshaping and inspect `cleanup_result.json`;
3. patch the central owner, not a one-off plot;
4. add focused fixtures/tests;
5. rerun Studio export and inspect the final delivery.

## Repeated friction and environment

After the second occurrence of one symptom, or the second unsuccessful change
for one defect, stop guessing and record:

1. symptom and scope;
2. root cause;
3. stable replacement command or contract;
4. discriminating verification;
5. limitations.

Use the existing project environment:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m pip --version
```

If `.venv/bin/python` is absent, probe `python3` once and follow the README
installation route. Do not repeatedly invoke a known unavailable executable.

## Specialized development routes

```bash
skill/scripts/sciplot curate torque INPUT \
  --name PROJECT_NAME \
  --out /原始数据所在目录/Torque_SciPlot \
  --json

skill/scripts/sciplot qa OUTDIR --strict-publication
skill/scripts/sciplot batch INPUT_DIR --out /path/to/new-batch --mode smoke
```

Strict QA requires a profile from `--publication-profile` or
`OUTDIR/journal_profile.json`. Without one, the report retains the file checks
but marks the publication checks as not evaluated and exits nonzero.

Batch output must be a new directory outside the input, tensile allow-list,
and SciPlot checkout directories. Choose a new destination for each run.

Curation returns the source-bound selection JSON for the AI workflow; `--open`
and the browser editor are retired. Existing saved selection files, including
historical HTML references, remain readable without rewriting them. Continue
through saved-project AI commands and headless exact-current export. The saved
Legacy VSZ remains visual authority for native properties outside semantic coverage.
The returned selection describes already registered science, not an editable
draft. Do not rewrite its request or selection file in place; use an advertised
scientific operation or a new task for a changed scientific selection.

## Test tiers and verification

Default to the source-controlled changed-owner route while iterating:

```bash
skill/scripts/sciplot verify --changed --json
```

By default it selects staged, unstaged and untracked paths against `HEAD`.
`--base REV` also selects committed paths from the resolved base to resolved HEAD,
so a clean commit does not lose the development delta. Staged and unstaged sets
are separate: a worktree edit cancelling an index change still selects its owner.
Renames/deletions retain both path endpoints. `--plan-only` only selects checks;
zero work is `NO_TESTS` (exit 2), not a pass. Tests execute the current worktree,
not a different staged-index image. It runs at most one Ruff command over existing changed
Python files, one focused pytest command over explicit owner targets, and one
mypy command only when the changed owner intersects the scope declared in
`pyproject.toml`, plus one tracked diff whitespace check. Unknown production or
configuration paths fail closed; they
never trigger a repository-wide focused, comprehensive, full, smoke, or
acceptance fallback. The command does not render, edit, hash-check, or export a
Veusz document.

```bash
skill/scripts/sciplot verify --changed --base BASE_COMMIT --plan-only --json
skill/scripts/sciplot verify --changed --base BASE_COMMIT --json
```

Selectors remove exact and whole-module/ancestor redundancy while preserving
their node union. Dedicated typed-intent changes use their contract owner; a
mixed backend change retains the broad native/scientific owner. Unrecognized
new paths remain fail-closed.

For a single known behavior, the smallest discriminating test remains valid:

```bash
.venv/bin/python -m pytest -q tests/test_module.py::test_changed_behavior
```

Run the source-controlled scoped static type gate when changing a source file
declared under `[tool.mypy]` in `pyproject.toml`:

```bash
.venv/bin/python -m mypy
```

Its exact scope and strictness belong to `pyproject.toml`. It proves only the
files configured there; imported modules outside that owned scope are analyzed
for type information but do not enter the diagnostic baseline. A passing
result is not a claim of repository-wide type safety.

Pytest assigns every test to exactly one logical tier:

- `focused`: single-owner, in-process behavior. All tests without an explicit
  `comprehensive` marker enter this tier automatically.
- `comprehensive`: real Veusz worker/export, cross-process wrapper, or complete
  Studio lifecycle behavior.

Real-native TTS render/edit/style/error cases explicitly enter comprehensive;
pure validation, request/compile and publication-fault checks remain focused.
Every historical node remains in full regardless of its tier.

Input requirements form a separate exact-node partition. `public-focused` and
`public-comprehensive` execute reviewed public behavior, including generated
native controls; `private-science` requires the authorized local corpus. Use
`--input-scope PROFILE` on pytest or the durable start command for diagnostics.
The comprehensive public CI entry is
`python -m sciplot_core.verification.public_stage --profile public-comprehensive
--out .tmp_verify/public-comprehensive` with a fresh output directory. It runs
the entire selected profile in a source-only temporary checkout, retains the
original tests and assertion rewriting, records its own Git identity and checks
both origin and copied source/runtime bytes. Private fixture namespaces and
`.local` are excluded from the copy; original files remain untouched. Inherited
private roots, aliases and unknown generated-control callers fail closed.
This bounded composition is not an OS sandbox or a private-access certificate.
Unknown/stale
membership and missing/unsafe private inputs block before bodies. Unfiltered
full retains all public and original private cases; public execution does not
establish the real scientific values. The two public tiers are the clean-source
CI gate, while authorized Mac full is the scientific release gate.

Run the tier that matches the changed boundary:

```bash
.venv/bin/python -m pytest -q -m focused
.venv/bin/python -m pytest -q -m comprehensive
.venv/bin/python -m pytest -q
```

Do not run the full suite after intermediate edits or use it to compensate for
an unknown owner. Full pytest is a release/merge gate. A documentation-only or
isolated fixture change may close with its directly related owner tests when no
executable contract changed.

For one unchanged frozen snapshot, full already executes both tiers. Run tiers
as development checkpoints, then one unfiltered final full; do not mechanically
execute focused + comprehensive + full as three release proofs. New prose can
be checked separately while matching executable evidence remains valid. An
inventory correction still needs its own closure proof, not a prose-only waiver.

A gate is invalid if it passes only because coverage was deleted, types or
assertions were weakened, checks were disabled, errors were ignored, or broad
suppressions were added.

Run `doctor` once at handoff for command/runtime contract changes. Run runtime
smoke once at the final cross-boundary milestone when the completed change
crosses Studio, renderer, worker, export, QA, delivery, launcher, or runtime
environment:

```bash
skill/scripts/sciplot doctor --json
smoke_root=$(mktemp -d "$HOME/SciPlot-smoke.XXXXXX")
skill/scripts/sciplot smoke --out "$smoke_root/full" --json
git diff --check
```

Intermediate bounded native feedback is available:

```bash
smoke_root=$(mktemp -d "$HOME/SciPlot-smoke.XXXXXX")
skill/scripts/sciplot smoke --profile quick --out "$smoke_root/quick" --json
```

Quick runs one actual native creation/export, source/document/artifact seals,
QA and delivery path. It reports included/deferred coverage. Full/default keeps
the probe matrices, manual-edit/reexport/source-update lifecycle, launchers and
provider wire path. Quick cannot close the full milestone. Comparing their
timings compares different coverage, not a speedup of the same suite.

### Durable original execution

```bash
skill/scripts/sciplot verify --start full --out .tmp_verify/final-full --json
skill/scripts/sciplot verify --status .tmp_verify/final-full --json
```

The depth profiles are `focused`, `comprehensive` and unfiltered `full`; the
named input scopes above are separate explicitly selected profiles.
Starting requires a new ignored directory and no `PYTEST_ADDOPTS` filtering.
The detached supervisor seals its request, exit, completion and original logs;
status reads that execution without a retry, re-collection or reuse claim.
`RUNNING` is not a pass. Optional paired `--audit-plugin-dir` and `--audit-out`
bind the source-owned bootstrap from `private_observer.write_bootstrap` and a
fresh separate output. Closure is computed from actual startup, stream, terminal,
exec handoff and original durable exit evidence. Normal native EOF/recycle is
observed; interrupted, lost, truncated or unobserved epochs remain BLOCKED.
Legacy arbitrary helpers provide diagnostics, not a completeness certificate.
Access closure and scientific acceptance remain separate claims.

### Local checkpoints

```bash
skill/scripts/sciplot verify --changed --base BASE_COMMIT \
  --record .tmp_verify/checkpoint --json
skill/scripts/sciplot verify --changed --base BASE_COMMIT \
  --reuse .tmp_verify/checkpoint --json
```

Record executes the selected checks once with immutable local completion/log
evidence. Reuse freshly hashes trusted inputs and independently verifies known
execution files; it never follows a receipt-supplied command or expands scope.
Missing/corrupt/stale evidence is `BLOCKED`, not a fresh pass or automatic replay.
Receipts are unsigned local developer evidence, not an untrusted-host attestation.
Private paths stay in ignored requests; environment values are hashed, not saved
as credentials.

Inputs include implementation/tests/resources/config, owner policy, actual
Python/dependencies/Qt/native/fonts, raw/golden/corpus bytes, membership and aliases.
Before/after capture detects changed bytes and new members. Pytest requires exact
collected IDs, successful call bodies, exit and session finish; selected skips or
abrupt exit zero cannot mint `PASS`. Unknown closure blocks reuse. Declared
fixture closure explicitly excludes fresh access audit/scientific acceptance;
the complete private receipt remains a separate gate.

Reuse is per check. A code check may survive an unrelated prose-only commit;
documentation checks still bind documents they read, and Git whitespace checks
bind changing index/HEAD/diff state. Therefore the whole plan can be `BLOCKED`
while some matching original checks are explicitly reused.

| State | Meaning |
| --- | --- |
| `PASS` / legacy `passed` | Selected checks passed, or an exact original proof is explicitly reused; later gates remain separate. |
| `FAIL` / legacy `failed` | An executed check failed. Unknown-owner/scope failures remain fail-closed without fallback. |
| `BLOCKED` | Required identity/completion/data evidence is absent, changed or incomplete; no reusable pass. |
| `NO_TESTS` | Zero selected work; exit 2, not successful test verification. |
| `planned` / `RUNNING` | Selection only or work still executing; neither is a pass. |

Fingerprint time, command time and elapsed wall time remain separate. Recording
is opt-in; directly running a cheap leaf may cost less than validating a broad
environment. Timing budgets are targets until matching environment and coverage
are actually measured.

Acceptance and full pytest are release/merge gates. At that gate, shared style,
renderer, rule, QA, or delivery changes also run:

```bash
skill/scripts/sciplot acceptance rules \
  --out "$(mktemp -d /tmp/sciplot-acceptance.XXXXXXXX)" \
  --json
```

Keep generated acceptance projects outside the software checkout. Save the
machine report under ignored `.tmp_verify/` for the development record.
Synthetic smoke is a runtime gate, not real-data evidence. Acceptance contact
sheets are uncalibrated previews and do not prove final-size readability;
machine lifecycle, provenance, human review, and journal compliance remain
separate claims.

For every non-trivial development turn, update `DEVELOPMENT_LOG.md` with the
change, current state, and verification before reporting.
