# SciPlot-Bench

For a packaged candidate, use the package paths in [Mac build and checks](../../checks/README.md). All inputs are generated locally. Use a development environment with the dependencies from the repository root, including PyMuPDF for verification. The study fixture sets its own home and is deleted on exit.

```sh
mkdir -p .tmp_verify
PYTHONPATH=src python -m benchmarks.sciplot_bench.run .tmp_verify 1
PYTHONPATH=src python -m benchmarks.sciplot_bench.run .tmp_verify 4
```

Each invocation starts a fresh process. Three basic tasks cover tensile mechanics, powder diffraction and Raman spectroscopy. Five composite tasks cover a distribution, polar order, a scalar field, a ternary mesh and offset spectra. Assembly, a no-op rebuild, a single-table rebuild and a theme change complete the twelve tasks. Every task gets one attempt. The assertions check eight single-panel vectors and one plate, including physical dimensions, group IDs, text and the absence of bitmap artwork. The five example sheets must exactly reproduce the supplied observations.

Earlier measurements on the development Apple silicon Mac used three interleaved runs per worker setting. The table shows medians in seconds. The creation timer covers the two create proposals for eight figures, including worker startup. Total time includes other proposals, review, file verification, exports, temporary data and shutdown. The shorter workload pays for worker startup more than once.

| Workers | Cold creation | Full suite | First pass | Layered SVG |
|---|---:|---:|---:|---:|
| 1 | 3.015 | 6.144 | 12/12 | 9/9 |
| 4 | 2.759 | 6.467 | 12/12 | 9/9 |

## Agent-Bench

Run the ten Chinese requests against disposable synthetic studies. The default client replays scripted actions through the MCP JSON-RPC dispatcher. It reads the actual tool responses, including sheet choices, Pin targets and review state. A separate synthetic reviewer checks the audited proposal files before accepting. The command requires tiktoken with the o200k_base encoding. It never connects to an inference service.

```sh
mkdir -p .tmp_verify
PYTHONPATH=src python -B -m benchmarks.sciplot_bench.agent_bench .tmp_verify > .tmp_verify/agent.json
```

The [Campaign 1 reference run](agent_bench_report.json) records workflow results. To assess a natural-language agent, call `agent_bench.run(scratch, agent=client)`. A client receives `(prompt, call)`, where `call("sciplot_study_brief")` returns structured tool output. Use the supplied callable for all requests. A rejected tool call raises ValueError and can be corrected by the client. The harness limits calls to the synthetic study. The pytest smoke run injects a length counter to stay offline. Use the command above for actual token measurements.

- First pass counts the fraction of tasks whose first proposal passed compilation, scientific audit and native layout QA. The harness also checks final measurements and drawing properties separately.
- Correction turns count rejected proposals per task. The two planned stages of the linked statistics review are both required.
- Drift counts local tasks with any unexpected change across all proposals. Any drift, missing verification or incomplete task fails the command.
- Payload tokens cover compact MCP request parameters and complete results, including structured content. Median wall time covers the task from prompt dispatch through the last tool call and simulated review. Fixture construction, final assertions and tokenization are outside the timer.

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
