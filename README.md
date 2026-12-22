# SciPlot 6.0

[中文](README_CN.md) · [Interactive atlas](docs/index.html) · [Example inputs](docs/assets/atlas.zip) · [Layered SVG](docs/assets/showcase_plate.svg) · [PDF](docs/assets/showcase_plate.pdf) · [Source Data.xlsx](docs/assets/Source%20Data.xlsx)

Build a figure at its final print size. Review proposed changes in a local workbench, then export editable artwork and the observations behind it. SciPlot runs on Apple silicon with a bundled Python, Qt and Veusz runtime.

| Five synthetic experiments · 180 × 170 mm | Local workbench |
|:---:|:---:|
| ![Five-panel plate](docs/assets/showcase_plate.svg) | ![Review workspace](docs/assets/workbench.png) |

## First figure

Use a trusted local Mac archive and its independently verified SHA-256. The installer checks the staged runtime and switches the active version under your home directory. It preserves earlier versions and local preprocessing scripts. This local build has no Apple notarization.

```sh
bash scripts/install.sh "$ARCHIVE" "$SHA256"
export PATH="$HOME/.local/bin:$PATH"
sciplot doctor --json
mkdir Atlas && cd Atlas
unzip ../docs/assets/atlas.zip
sciplot study . --request '{"op":"init","title":"Atlas"}' --json
sciplot study . --request create.json --json
sciplot serve . --no-open
```

Open the printed loopback address, normally [127.0.0.1:47120](http://127.0.0.1:47120/). Review and accept the creation proposal. In a second terminal inside Atlas, run `sciplot study . --request compose.json --json` and review the plate. The [atlas](docs/index.html) also opens directly in a browser from an unpacked source snapshot.

## From measurements to publication

- **Draw.** Choose one of 48 rules, including `composite_plot`. Combine polygons, filled contours, lines, points, boxes and intervals. Add significance bridges, insets or broken axes. Choose Cartesian, ternary or polar coordinates. Supply derived values, the method, parameters and input layers. The plotting engine does no hypothesis testing.
- **Review.** Arrow keys navigate. Enter opens an inline SVG. Press P and pin a comment to a curve, axis or legend. Pinch up to 400%. Compare side by side or with a wipe. Lock final panels. Revisit up to 15 snapshots from the menu.
- **Rebuild.** Run `sciplot rebuild . --json` after editing a prepared table. A changed measurement opens a proposal. A shared lock blocks partial updates and stale external statistics require review. Acceptance keeps outstanding comments and refreshes eligible submission files. Verify delivery separately using its pinned manifest.
- **Compose.** Place panels at their physical sizes on a 30 mm grid. Use placeholders for external artwork. The default three rows have 2.5 mm gaps. Manual edits autosave with undo. AI layouts require review. Export layered SVG, PDF, TIFF and a sheet per panel. The workbook excludes display offsets, jitter and derived density vertices.
- **Reproduce.** Choose default, enclosed, minimal or a named inherited style. The project embeds the complete style contract. Keep originals, preparation scripts and the internal trace workbook separate from submission files.

## Connect an agent

Run `sciplot connect --print` for the local client configuration. In Codex, Claude Code, Cursor or another MCP host, register the absolute path to `sciplot` as the command with `["mcp"]` as arguments. The server follows the active study. The running workbench also serves Streamable HTTP at `http://127.0.0.1:47120/mcp`. MCP Apps hosts can display the interactive review surface. Start with `sciplot_study_brief`, request a contract through `sciplot_rules_catalog`, then propose a change or call `sciplot_study_rebuild`. Keep final approval with the researcher.

## Public benchmark

The [12-task synthetic suite](benchmarks/sciplot_bench/README.md) passed on the first attempt, with 9/9 layered SVGs. Median creation time for eight panels improved from 3.015 s to 2.759 s with four workers (1.09×). Total suite time rose from 6.144 s to 6.467 s.

| Payload | Text tokens, 4.0 → 6.0 | Full result, 4.0 → 6.0 |
|---|---:|---:|
| SKILL.md | 1910 → 371 | 1910 → 371 |
| brief | 314 → 13 | 344 → 806 |
| rules_catalog | 3995 → 11 | 4342 → 878 |
| propose | 907 → 19 | 946 → 600 |

The full brief includes a thumbnail. See the benchmark for reproducible inputs, tokenizer and scope.

[Study workflow](skill/references/study.md) · [Single plots](skill/references/standalone.md) · [Native delivery](skill/references/portable.md) · [Revision transactions](skill/references/transaction.md) · [Architecture](docs/ARCHITECTURE.md) · [Tests](checks/README.md) · [License](LICENSE) · [Third-party notices](docs/THIRD_PARTY_NOTICES.md)
