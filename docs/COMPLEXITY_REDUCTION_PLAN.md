# SciPlot complexity: retained design and evidence

The [development roadmap](../DEVELOPMENT_ROADMAP.md) owns work order and completion
criteria. This reference records boundaries and historical observations, not
current-run results or another active queue.

## Ownership and deletion boundaries

| Concern | Authority and constraint |
| --- | --- |
| Original data | Original bytes/hash, source membership, physical table/row identity and explicit selection. One observation can supply an operation; never pool or truncate original observations to match rendering. Raw bytes, scientific UUIDs, exact file/tree versions, admitted source members, host paths and executable views are different facts. |
| Scientific preparation | The sealed operator version, confirmed units, source bindings, transform and sample identities. Display/view aliases or inferred labels cannot supply science. Rendering prepared TTS coordinates does not perform or validate scientific shifting/fitting. |
| Figure and rendering | Managed document and deterministic IR for new work; existing VSZ bytes where the old figure is unrepresented. Python owns application/science and Veusz/Qt owns native rendering. Retiring manual Qt/React authoring does not retire headless Qt, native rendering, or AI-driven layout. |
| Edit, publication and history | The existing command and Store generation owners hold scientific/revision and writing authority; ownership stays distinct from source, export and QA receipts. The detached candidate may not authorize a write by itself. Keep preview/approval, exact version and recovery; read-only queries do not materialize or recover data. |
| Interfaces and compatibility | CLI and MCP route to the same owner. A bounded older reader is not a second writer. Immutable normalized commands retain actual payload, journal/digest and strict JSON semantics; a digest is not authorization. A separate PDF review copy is a reference, not saved state or a source of values. Keep disclosure, transport/cancellation and actual provider facts separate from permissions and edits. |
| Verification | Actual child startup, wait, exit and executed assertions; source/runtime, capture and original input bytes; same-operation evidence remains bound to that operation. Unknown observations, changed input or missing evidence cannot use a cached pass. Distinct public, private access, real science, independent usability and supported-platform gates retain their meanings. |

Retirement evidence connects actual consumers, the remaining owner, the
deleted path, and equal scientific results or preserved refusal/recovery.
Equivalent serialization and absent imports are insufficient if saved task
or native callers remain. See [architecture](ARCHITECTURE.md) and
[project Core migration](DESIGN_PROJECT_CORE_MIGRATION.md) for live owner contracts.
A migration that leaves a second active orchestrator or writer has not retired it.

## Measured history

These are observations on their original inputs, toolchains, modes and source.
Do not represent them as a later candidate's result or as cross-platform savings.

| Observation | Measurement and limit |
| --- | --- |
| Historical Mac full | 10,189 passed bodies; pytest 14,938.07 s, capture finalization 221.70 s, strict access export 800.82 s, and a mapping CALL 610.07 s. These are not independent additive times or a before/after comparison. |
| Access/capture evidence size | 258 original streams, 2,047,284,070 bytes; derived `capture-review.json` 4,970,691,114 bytes. Size is not wall-time attribution. The three-review recipe was an external local operator; production `private_corpus_preflight` reviews once. Preserve original streams, report, actual waits/exits and negative evidence. |
| Resolver and reader (integrated `90be13d2`, `782a98cf`) | Same Store lock promoted the selected generation's reachability into first admission for the ordinary resolver, retaining same-operation scope and active-window exceptions. Ordinary generated mapping was 197.19 → 158.01 s in one pair. Holding the same bytes for hashing and parsing reduced reads 12 → 6, but alternating medians were 0.876958 → 0.880154 s. That is a byte-consistency repair, not a measured speedup. |
| Snapshot batching | One matched native case was 1709.20 → 1161.73 s with unchanged assertions. This does not establish full-suite or cross-platform speedup. |
| Daily check and native preparation | A typed-intent change ran the same 32 bodies and four checks in 11.00 s vs. 10.09 s previously. A separate native memo pair kept 1,260 bodies and four checks at 159.81 → 148.87 s with different index fingerprints. Neither establishes a general suite speedup. A text-projection memo trial's 2.28% difference with different inherited environments was rejected. |
| Comparable full CI | [Run 44228764028](https://github.com/tunghsutian-creator/Science-Plot/actions/runs/44228764028) passed both public tiers in 3h03m30s on its own source/environment. This is not a target or a completion receipt for a new run. |

Existing native evidence uses original environment/source/fixture delivery
bindings; read current results separately. Retain the original success and
interrupted/failed records, including exact prior evidence scope, and use
[task measurements](TASK_CAPABILITY_MEASUREMENTS.md) for operation data rather
than comparing incompatible test counts or summing overlapping timers.

## Local capture reports

Keep the original observer streams and the access receipt. For the operator's
report, run `python -m sciplot_core.verification.private_corpus --access-audit
<receipt> --json` from the source checkout. This preflight verifies the capture
and returns cases and issues. Do not save the intermediate `review_capture`
dictionary as the report: it contains the raw frames already on disk.

The public CI wrapper likewise keeps detailed results, pytest phase reports and
original pytest logs in their per-profile files. Its stage-process log carries
status and any stage error, not a second copy of every selected and completed
node. Direct `public_stage` commands still print the full result by default.

During verification, the receipt comparison retains only unmatched JSON rows.
For 8,192 generated access rows in exporter order, peak Python allocations for
that comparison fell from 11,414,542 to 6,351 bytes; for reversed order, from
11,414,558 to 5,847,628 bytes. Reordering passes; changing one occurrence is
rejected. These figures exclude loading the receipt and raw capture.

## Disposable storage boundary

Routine quick/changed tests use an external tool-cache root shared across
worktrees. Completed pytest successes are removable; the lease-aware policy
retains up to two failures and one successful cache per tool, with seven idle
days and 512 MiB accounted bytes, and a 5 GiB capacity warning. Active, unknown,
caller-owned, recorded and captured outputs are outside this policy.
The 175 custom mypy and 11 Swift cache roots seen historically illustrate why a
folder name is not proof of ownership. Neither a worktree nor a mixed
`.tmp_verify/workflow-reliability` tree is a disposable cache.

The research destination policy (`dd050af7` through `7f3cb7a1`) controls newly
admitted locations across nine writer families and allocates recorded fixture
workspaces before capture. Older mixed directories are not retroactively
reclassified. Preserve protected raw data, dirty and unmerged worktrees,
undelivered outputs, original verification records and cancelled candidate
evidence. Remove generated artifacts only after proving ownership and that
their reproducible content is preserved or no longer necessary.


### Timing the next public long run

The public pytest report records each setup, test body and teardown duration, plus the interval from session start to collection finish. CI uploads a compact summary: aggregate timings for focused tests, and the exact node timings for the comprehensive shards. These files are diagnostic, not a pass condition. Keep the current isolated runners and exact selected-node union until real timings support a faster assignment; compare the two runners' complete critical paths, not just the count of tests.
