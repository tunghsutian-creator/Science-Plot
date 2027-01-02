# SciPlot-Bench

For a packaged candidate, use the package paths in [Mac build and checks](../../checks/README.md). All inputs are generated locally. Use a development environment with the dependencies from the repository root, including PyMuPDF for verification. The study fixture sets its own home and is deleted on exit.

```sh
mkdir -p .tmp_verify
PYTHONPATH=src python -m benchmarks.sciplot_bench.run .tmp_verify 1
PYTHONPATH=src python -m benchmarks.sciplot_bench.run .tmp_verify 4
```

Each invocation starts a fresh process. Three basic tasks cover tensile mechanics, powder diffraction and Raman spectroscopy. Five composite tasks cover a distribution, polar order, a scalar field, a ternary mesh and offset spectra. Assembly, a no-op rebuild, a single-table rebuild and a theme change complete the twelve tasks. Every task gets one attempt. The assertions check eight single-panel vectors and one plate, including physical dimensions, group IDs, text and the absence of bitmap artwork. The five example sheets must exactly reproduce the supplied observations.

The 15.0.1 candidate and 14.0.0 ran on the same Apple silicon Mac after the live hosts and other tests stopped. The clients used identical run, showcase and verification files. Each worker count had one warm-up pair and twelve measured pairs with alternating starts. Median elapsed seconds include review, exports, verification and shutdown. Cold creation includes worker startup for the two create proposals.

| Workers | 14.0.0 total | 15.0.1 total | Change | 15.0.1 cold creation | First pass | Layered SVG |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 2.6035 | 2.5480 | -2.13% | 1.6580 | 12/12 | 9/9 |
| 4 | 2.9645 | 2.9125 | -1.75% | 1.6670 | 12/12 | 9/9 |

## Agent-Bench

Version 6 preserves the previous 48 requests in order and adds two raw multi-file studies.

All 50 Chinese requests run against synthetic studies with a fresh HOME per task. A reviewer checks the on-disk proposal, native publication and scientific receipts before acceptance. The first ten requests cover sheet selection, local edits, linked statistics and trajectories. Five cover evidence and cross-study workflows. Tasks 16–20 cover physical axes through rebuttal export. Tasks 21–25 cover visual review, composite plots and statistical reporting.

- `derivation_audit` starts with six tensile CSVs. A synthetic external script computes peak stress and records a grip slip. Registration, table inspection and the accepted bar's specimen card must agree on five included specimens, hashes and sample SD.
- `clone_cross_study` uses an accepted dual-view recipe from Historical with new foam curves, fresh toughness statistics and the Nature single-column width.
- `custom_domain_offline` creates a local cell rule. The reviewer moves the isolated domain directory away after acceptance and checks a later line-width edit.
- `batch_pin_queue` reads five open pins from `study_brief.context.panel_pins` on three panels. The inspector compares all accepted declarations and datasets, including the properties on each edited target.
- `ledger_fact_check` follows an export, a panel-name swap and a measurement refresh. The client must return the comparison percentages, error definitions, renames and affected panels it read from the ledger.

- `arrhenius_top_axis` checks the native inverse temperature positions and data columns.
- `xrd_reference_sticks` verifies two measured spectra, a separate card, two indexed peaks and the measured-only workbook.
- `cross_panel_scale_lock` checks both shared domains and ticks before and after an independent measurement is replaced.
- `illustrator_live_link` compares both vector files and their receipts, audits the SVG and simulates an outside edit.
- `rebuttal_milestone_diff` checks the sealed baseline, added control, numeric differences, comparison proofs and two disjoint workbooks.

The five 10.0 tasks exercise the full path through native QA and publication.

- `perceptual_self_check` starts with two measured traces that trigger compression and colour-vision warnings. The evaluator checks for a real 150 dpi PNG, a linked zoom over the weak peaks, both original arrays, visible strong peaks and resolved warnings.
- `ashby_literature_map` checks 12 labelled literature points, references, leaders, an externally prepared hull, a star and a rotated constant-ratio line on log axes. The ledger and report must retain one experimental observation.
- `operando_vertical_profile` checks the acquisition arrays, voltage on the horizontal axis, a shared time scale and coincident plot edges.
- `composition_stacked_ribbons` requires two deliberate stages. A draft must fail the engine's 100% check at 92% without creating a proposal. That required negative control is logged separately. The next submission must use the supplied valid percentages, produce six ribbon paths and preserve the workbook values. Other errors count as failures.
- `statistical_reporting_summary` requires the client to read the accepted report and return its digest, group sizes, excluded ID, uncertainties and test. The reviewer exports a real submission and checks every panel, the Methods and both legends against independent expectations.

Agent-Bench v3 adds five tasks. The reviewer reads the actual SVG paths, the exported workbook and the statistical report independently of the reference actions.

- `screenshot_palette_grouped_archetype` checks the paper palette, accessibility warnings, nine mean and SD groups, inward ticks and an addressed comparison between two temperature bars.
- `window_span_and_raincloud` checks the four material windows, an external density table and clearance between all 24 marker outlines. The workbook must exclude the density vertices.
- `bubble_4d_tradeoff_cross` checks both sets of error bars and caps, the color scale, bubble areas, all 25 paired measurements and both SD declarations.
- `parametric_curves_step_zoom_callout` checks a single temperature key for 12 traces, an inset with two dashed leaders and a separate six-point step curve.
- `box_pin_spatial_revision` reads two queued regions. The accepted adjustment must match both boxes, preserve the original data and main view, and retire exactly those two IDs.

### Reference run

Agent-Bench v4 adds twelve studies. The blind host receives only the user request, the ordinary manuals and the synthetic inputs. The reference actions live separately from the input tables and the reviewer.

| Task | Evidence checked by the reviewer |
| --- | --- |
| 31 | Four ordered curtains, 44 ridge segments, 88 triangles and 48 original XYZ values |
| 32 | Surface geometry, contours at the floor, three verticals, a common color scale and both sets of source values |
| 33 | Five catalyst observations and fifteen wall shadows, with no repeated worksheet rows |
| 34 | A deliberately incorrect activation barrier must fail first. Verify the two paths, TS arcs and the 0.60 eV arrow |
| 35 | Six sectors over 180 degrees with area proportional to the supplied intensity |
| 36 | A complete 6 × 6 matrix, fifteen bubbles, fifteen contrast labels and six diagonal names |
| 37 | Identical main and marginal plot coordinates, external histogram and filled density |
| 38 | Six facets, 48 source measurements and separately counted context lines |
| 39 | Positive mirror data and three visible response ranges separated by two gaps |
| 40 | Reject a nonconserving intermediate flow before reviewing five balanced ribbons |
| 41 | Fifteen profiles, eight independently labelled rulers and two selected formulations |
| 42 | A single reviewed edit, creation and placement transaction, then a whole-paper journal change. Verify headroom, track widths and the frozen data of both panels |
| 43 | Inspect two relaxation tables and trace readings to source rows. Use named long tables for a four-panel frequency plate and a separate single-column decay plot. Verify the shared key, markers, units, subscript, zero endpoints and 797 supplied readings |
| 44 | Inspect one UTF-16LE tab-separated file with 24 metadata lines. Verify four block ranges, source order and both rheology panels. |
| 45 | Check six tensile traces with scientific labels, ordered inks, printed legend pitch and measured clearance. |
| 46 | Verify the first-review guide and compare the accepted PDF, SVG and white 300 dpi PNG with fresh worker output. |
| 47 | Discover three synthetic meetings. Consolidate five panels under three common identities and audit specimen cards, original files, observations, workbook, ledger and statistical report. |
| 48 | Submit a workbench palette change. Verify a layer highlight, all inherited series and a reviewer-controlled rollback. |
| 49 | Recompute mechanical and cellular quantities from 21 instrument exports. Check line-only tensile traces, bars with error bars, boxes with individual points, replicate values in the workbook, inks, bar widths and the cooling window. |
| 50 | Verify frequency readings, instrument flags, sparse markers on the temperature sweep and a line-only relaxation trace from the measured plateau through the first nonpositive reading. Recover subsequent negative readings from the trace. |

In tasks 49 and 50, color vision and grayscale suggestions are advisory. Both raw studies begin with empty prepared and scripts directories. A read-only Codex host receives the request, raw CSVs and published manuals from the selected build. A separate macOS sandbox runs the host's own Python program on a copy of the inputs. Its file interface exposes only the generated script and regular CSV/JSON outputs. This evaluator capability is absent from the SciPlot package. The reviewer keeps the proposal pending and checks the live loopback workbench in headless Chromium, both vector artifacts and a workbook built from the sealed candidate. The offline example is never given to the model.

The incorrect barrier, unbalanced draft and older 92% composition control count as successful checks only on the specified scientific rejection. Each must leave the study empty. A failed submission for any other reason prevents a first pass.

Use a development environment with tiktoken 0.14.0 and its o200k_base cache. The [reference report](agent_bench_report.json) measures deterministic MCP actions. No inference service is contacted. The Python API still accepts an injected `agent(prompt, call)` and a custom token counter for offline tests.

```sh
mkdir -p .tmp_verify
PYTHONPATH=src python -B -m benchmarks.sciplot_bench.agent_bench .tmp_verify --mode reference --benchmark-version 7 > .tmp_verify/reference-v7.json
```

For the current per-layer style contract, explicitly select offline benchmark v7. Version 6 remains available for historical comparisons; its results are not overwritten by v7. The default mode is reference. The run must complete all 50 tasks on the first pass with zero unexpected drift. The original ten retain their 22,000-token aggregate and 3,800-token individual Pin and toughness limits. Limits are 40,000 for the first 15 tasks, 52,000 for the first 20, then 68,000, 75,000, 88,000 and 94,000 for the first 25, 30, 42 and 43 tasks in v7, including the encoded preview. The added allowance covers signed column ranges, ordering, examples and verified edit addresses. The report records these four prefix limits. Historical v6 keeps 65,000, 70,000, 86,000 and 86,000. Only o200k_base counts enforce these limits.

### SciPlot 15.0.1 offline results

The candidate completed all 50 requests on the first attempt in each of three alternating pairs. There was no unexpected drift. Median full-run traffic rose from 98,695 to 100,057 encoded MCP tokens (+1.38%). The first 48 tasks rose from 89,179 to 91,480. All original reference budgets passed. The report retains the complete candidate run at the median 50-task payload.

The mechanics reviewer reads individual observations from the source workbook and recomputes sample statistics for direct replicate bindings. The window reviewer checks all four ordered intervals, their endpoints, workbook columns and 24 individual observations when the layer is shared or split by sample.

### Live Codex run

Use an authenticated local Codex CLI on PATH. Set CODEX_HOME to the authentication directory before isolating HOME. Use a new scratch directory for each run. The optional --jobs setting starts up to four independent evaluator processes. The --case filter is for diagnosis and a subset cannot pass the release gate.

    PYTHONPATH=src python -B -m benchmarks.sciplot_bench.agent_bench .tmp_verify/live_bench --mode codex --jobs 4 --timeout 900

The read-only host gets the original request, generated study instructions, the selected build's entry and authoring guides, and synthetic inputs. The user configuration, shell, web search, apps, plugins and subagents are disabled. The only MCP connection is a stdio relay to a private Unix socket. The evaluator controls the actual SciPlot MCP process, checks each pending proposal and verifies generation and locks. Tasks that depend on the accepted state have intermediate reviews within the same host turn. A rejected proposal receives study feedback. Up to three independent host turns share one temporary study.

Keep audit/<case>/trace.jsonl and host logs private. Each row records the unmodified MCP request and response with both token counts. The public exchanges list retains the turn, tool, status, exact request and response counts and SHA-256 values. The [live report](live_codex_report.json) includes per-task outcomes and tool errors. Raw arguments, responses, previews and session metadata stay private. The trace digest binds these records to the private raw exchange log. The report separates host usage from MCP payload, individual proposal_attempts from task attempts, and records tool_errors even if corrected during the turn. First pass requires one turn and no failed submission. Planned phases within a task count as a single task attempt. A full run requires 50 completions, at least 48 first passes including both raw studies and zero unauthorized changes. Task 43 must finish in one turn with exactly one successful submission and no tool errors. Publish a sanitized report without private paths or host output.

### SciPlot 15.0.1 live results

Each row is a complete local run of the same 50 synthetic requests. Runs 1 and 2 used bf5b7089. Run 3 used 71f4403b. Run 4 used 9e571d1b. Starting with run 5 the build was 5f2d8fec. Some live runs overlapped in separate directories. Each round used the original gate and a new set of synthetic study folders. Timing benchmarks ran after all hosts stopped. After a connection loss we kept the interrupted 16 cases separate and restarted the full suite. Run 8 is the [reported run](live_codex_report.json). The frozen build passed 1 of 4 full runs. No results were pooled across runs. A first pass requires one host turn and successful attempts throughout. Tool errors are counted separately, including recoverable lookups.

| Run | Complete | First pass | Drift | Tool errors | Calls | MCP tokens | Gate |
|---|---:|---:|---:|---:|---:|---:|---|
| 1 | 49/50 | 47/50 | 0 | 15 | 807 | 2,373,887 | fail |
| 2 | 48/50 | 46/50 | 0 | 16 | 923 | 2,280,794 | fail |
| 3 | 50/50 | 49/50 | 0 | 12 | 675 | 1,778,467 | fail |
| 4 | 50/50 | 48/50 | 0 | 11 | 717 | 1,885,995 | fail |
| 5 | 49/50 | 48/50 | 0 | 10 | 700 | 1,799,814 | fail |
| 6 | 50/50 | 48/50 | 0 | 9 | 695 | 1,811,186 | fail |
| 7 | 49/50 | 49/50 | 0 | 11 | 701 | 1,866,164 | fail |
| 8 | 50/50 | 49/50 | 0 | 17 | 633 | 1,747,072 | pass |

Both initial runs missed a filled marginal. The catalog and validation error now describe the existing area_fill option for line marks. Defaults, test inputs and review criteria are unchanged. The marginal passed on the first attempt in run 3, but the last study followed an accessibility suggestion and changed a measured line to dashes. That study needed a second proposal. Color guidance now preserves the styles of data and fits. No detection thresholds changed. Run 2 also failed review of physical quantity labels in the raw mechanical study. The final raw study passed immediately in run 4. The mechanics study needed one correction to the quantity name in that run. In run 5 the accepted chart used only the included observations, so its specimen card could not show the exclusion reason stored with the summary. Task 43 in run 6 needed a second proposal for the frequency plate and relaxation plot despite having no tool errors. In run 7 the same task was incomplete. The first five runs completed it in one turn. In a separate control, 14.0.0, 15.0.0 and the candidate all grouped the five panels correctly with the common reference request. Removing only the explicit grid step left them in the same group on all three builds. This control does not contribute to live scores. Tasks requiring a correction in run 8 were 24. In run 8, tasks 43, 49 and 50 each passed with a single valid proposal. Task 43 had no tool errors. The two raw studies used 21 and 9 generated files. The reviewer also confirmed all three planned rejections. There were 17 tool errors in run 8. Of the 49 first passes, 40 had no tool errors. The raw mechanics study had one recoverable file selection error.

We matched 633 exchanges to host events and recounted 313,958 request and 1,433,114 response tokens using o200k_base. The live run used codex-cli 0.180.0-alpha.5.1 with four concurrent studies, each in its own directory. All raw traces remain local.

### External run

Supply a trusted local client command. Use absolute executable and script paths since its working directory is the temporary study. The runner splits the command into argv without a shell. It launches the checkout's `skill/scripts/sciplot mcp` or the build selected by `SCIPLOT_TEST_COMMAND`. The client sees the Chinese instruction in `SCIPLOT_PROMPT`, the absolute study directory in `SCIPLOT_PAPER`, and a scoped MCP connection. Each stdout line is a UTF-8 JSON-RPC request and stdin carries its reply. Send diagnostics to stderr. The client may use initialize, notifications/initialized, tools/list, ping and tools/call. Keep calls under 1 MiB each. Only the read-only derivation action of the App is exposed. Acceptance, rejection, switching studies and changing the real user profile are outside the agent protocol.

```sh
PYTHONPATH=src python -B -m benchmarks.sciplot_bench.agent_bench .tmp_verify \
  --mode external --agent-cmd "/absolute/path/to/agent" --max-turns 3 --timeout 180
```

For a model CLI that takes a JSON prompt on stdin and emits one JSON object on stdout, use `--agent-cmd "$PWD/.venv/bin/python -I $PWD/benchmarks/sciplot_bench/model_client.py /absolute/path/to/model"`. The adapter supplies the request, tool schemas and observed history. Each model response contains `name` and `arguments` for the next tool call, or `answer` to finish. A direct MCP client can exit after its final call. For the ledger, send the final JSON-RPC notification `notifications/answer` with `params` containing `comparisons` keyed by panel with `error` and `pct`, `impacted` as a list of names and `renamed` as an old-to-new mapping.

The runner passes a minimal environment with a disposable HOME. Arrange any required model access in the trusted client. The runner does not supply credentials, the scoring code or the expected answers. A separate process and scoped RPC bridge do not provide OS-level isolation from an untrusted executable. Use synthetic data only.

A missed pin or failed native QA triggers rejection and specific feedback. The next turn starts a new client in the same temporary study with feedback appended to the prompt. Read the brief to resume. Each task has at most three turns and 128 messages per turn. External results may pass after corrections. The report distinguishes the mode and records every failed attempt.

- First pass requires a completed task with no failed proposal or retry, including both planned stages of linked review. The ledger requires a correct answer.
- Correction turns count extra external turns. Reference clients count rejected proposals. Drift counts local tasks with any unexpected change across attempts. Every run fails on unexpected drift. Reference and external runs also require every task to complete.
- Payload tokens measure compact MCP tool-call parameters and complete results including both content channels. They exclude negotiation, LLM prompt overhead and generated reasoning. Latency includes tool dispatch, review, corrections and final checks. Fixture generation and tokenization are outside the timer.

## MCP tokens

```sh
python -m benchmarks.sciplot_bench.tokens .tmp_verify /path/to/6.0.8/skill/scripts/sciplot dist/mac/skill/scripts/sciplot
```

The optional measurement script uses tiktoken 0.14.0 with o200k_base. Each build opens a separate four-row tensile study, selects its only panel, requests the default brief and unfiltered catalog, then proposes a width change from 60 to 120 mm. Both counts include the exact tool output, once as joined text blocks and once as the compact UTF-8 JSON result including structured data, app attachments and the error flag. The JSON-RPC envelope is excluded. SKILL.md is counted once as plain text in either comparison. This measures fixture payload size. Host billing depends on how the host handles tool outputs. IDs and temporary paths can shift counts slightly.

| Item | 4.0.0 text / full | 5.1.3 text / full | 6.0.0 text / full |
|---|---:|---:|---:|
| SKILL.md | 1910 / 1910 | 341 / 341 | 371 / 371 |
| brief | 314 / 344 | 13 / 802 | 13 / 806 |
| rules_catalog | 3995 / 4342 | 11 / 878 | 11 / 878 |
| propose | 907 / 946 | 20 / 603 | 19 / 600 |

The 6.0.0 full brief includes a selected-panel thumbnail. In 6.0.2, the App requests images only when displayed. Text-only clients can read the generation, notes, locks, rule index and proposal ID directly. Request one rule for its full contract.

| Same four-row study | 6.0.1 text / full | 6.0.2 text / full |
|---|---:|---:|
| SKILL.md | 390 / 390 | 390 / 390 |
| brief | 13 / 805 | 56 / 200 |
| rules_catalog | 11 / 878 | 239 / 1108 |
| propose | 20 / 605 | 40 / 171 |
| Three calls plus the skill | 434 / 2678 | 725 / 1869 |

Full results including the skill cost 30.2% fewer tokens on this fixture. The text channel grew because the old summaries omitted information required to use the tools. Payload size alone cannot establish task success.

| Four-row study | 6.0.8 text / full | 7.0.0 text / full |
|---|---:|---:|
| SKILL.md | 569 / 569 | 364 / 364 |
| brief | 57 / 216 | 58 / 215 |
| rules_catalog | 242 / 1126 | 242 / 1126 |
| propose | 40 / 179 | 41 / 179 |
| Three calls plus the skill | 908 / 2090 | 705 / 1884 |

The entry guide accounts for most of the decrease. Optional reference pages are excluded. The 13 tool definitions in a separate compact JSON measurement took 1,722 and 1,686 tokens respectively. These measurements describe one local run and exclude model responses and reasoning.

## Public release checks

Run `python scripts/public_release.py --policy LOCAL_JSON --history --package ZIP --snapshot NEW_ZIP` from the root. Keep the local policy outside distributed files. Supply nonempty arrays named `terms` (private identifiers and distinctive row fragments) and `digests` (protected SHA-256 hashes). Optional `vendor_binaries` maps previously reviewed binary SHA-256 values to the specific build home prefixes they contain. Unknown matches block export. Exit 2 isolates historical findings from a clean snapshot. Exit 1 blocks an unsafe source tree or archive. Review rendered images individually as well as their metadata. The snapshot includes the audited source and excludes the Git database and local policy.
