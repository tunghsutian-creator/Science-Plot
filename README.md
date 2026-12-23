# SciPlot 6.0.5

[中文](README_CN.md) · [Interactive atlas](docs/index.html) · [Example inputs](docs/assets/atlas.zip) · [Layered SVG](docs/assets/showcase_plate.svg) · [PDF](docs/assets/showcase_plate.pdf) · [Source Data.xlsx](docs/assets/Source%20Data.xlsx)

Build a figure at its final print size. Review proposed changes in a local workbench, then export editable artwork and the observations behind it. SciPlot runs on Apple silicon with a bundled Python, Qt and Veusz runtime.

| Five synthetic experiments · 180 × 170 mm | Local workbench |
|:---:|:---:|
| ![Five-panel plate](docs/assets/showcase_plate.svg) | ![Review workspace](docs/assets/workbench-en.png) |

## Your first figure with AI

**1 · Install** on an Apple silicon Mac. Download the source snapshot and a trusted Mac archive for the same release. Run these commands inside the unpacked source directory.

```sh
bash scripts/install.sh "$HOME/Downloads/SciPlot-6.0.5-macos-arm64.zip"
export PATH="$HOME/.local/bin:$PATH"
```

Look for `ready`. Earlier versions and local preprocessing scripts stay in place. Reinstalling the same build reuses it. For an independently verified SHA-256, supply the digest as the second argument. A mismatch stops installation. This build has no Apple notarization. Add the PATH line to your shell profile to keep the command available in new terminals.

**2 · Connect your AI client.** For Codex, run the following command.

```sh
sciplot connect --client codex
```

Use `claude-code`, `antigravity`, `cursor` or `claude` (Claude Desktop) in place of `codex` for those clients. Preview the configuration with `sciplot connect --print`. Restart the client and open a new session in a writable project folder.

**3 · Ask for a plot.** Place a two-column CSV with headers `Time` and `Signal` in that folder. Give your file-enabled agent this prompt.

> Use SciPlot to create a study called FirstPlot inside this folder. Keep the original CSV. Plot Signal against Time in seconds as a 60 × 55 mm line chart named Fig1a. Show me the proposal for approval.

The agent calls `sciplot_study_init` with the new directory’s absolute path, prepares a table in `prepared/` and proposes the figure. Review it in an MCP Apps client or run `sciplot serve` to open the latest study. Approval publishes the panel. For sample data, try the [synthetic atlas](#advanced-automation).

## From measurements to publication

- **Draw.** Use the 48 measurement and drawing rules or declare a multi-view figure with named data bindings. [Multi-view examples](skill/references/standalone.md#multi-view-figures) cover independent insets, shared legends and statistical evidence. Combine polygons, filled contours, lines, points, boxes and intervals. Add significance bridges, insets or broken axes. Choose Cartesian, ternary or polar coordinates. Supply derived values, the method, parameters and input layers. The plotting engine does no hypothesis testing.
- **Review.** Arrow keys navigate. Enter opens an inline SVG. Press P and pin a comment to a curve, axis or legend. Pinch up to 400%. Compare side by side or with a wipe. Lock final panels. Revisit up to 15 snapshots from the menu.
- **Rebuild.** Click the rebuild banner or run `sciplot rebuild . --json` after editing a prepared table. A changed measurement opens a proposal. A shared lock blocks partial updates and stale external statistics require review. Acceptance keeps outstanding comments and refreshes eligible submission files. Verify delivery separately using its pinned manifest.
- **Compose.** Place panels at their physical sizes on a 30 mm grid. Use placeholders for external artwork. The default three rows have 2.5 mm gaps. Manual edits autosave with ⌘Z or Ctrl+Z undo. Double-click a panel to annotate it. Choose **Export Page** for SVG and PDF. AI layouts require review. Export layered SVG, PDF, TIFF and a sheet per panel. The workbook excludes display offsets, jitter and derived density vertices.
- **Reproduce.** Choose default, enclosed, minimal or a named inherited style. The project embeds the complete style contract. Keep originals, preparation scripts and the internal trace workbook separate from submission files.

Choose **More → Language** to use English, Chinese, or the system language. For new papers, **Export for Submission** writes to `exports/submission/`, **Export Page** reuses matching submission files or writes to `exports/plates/`, and **Export Project** creates `exports/Project.zip`. Use **Show in Finder** to locate the result. Existing projects keep their original destinations. Manifest-verified delivery stays separate in `delivery/`.

## Advanced automation

Use `sciplot mcp` for stdio or the running workbench at `http://127.0.0.1:47120/mcp` for Streamable HTTP. Reproduce all five figures and the full plate from the source directory.

```sh
mkdir Atlas && cd Atlas
unzip ../docs/assets/atlas.zip
sciplot study . --request '{"op":"init","title":"Atlas"}' --json
sciplot study . --request create.json --json
sciplot serve . --no-open
```

Open the printed loopback address, normally [127.0.0.1:47120](http://127.0.0.1:47120/). Review and accept the creation proposal. In a second terminal inside Atlas, run `sciplot study . --request compose.json --json` and review the plate. The [atlas](docs/index.html) also opens directly in a browser from an unpacked source snapshot.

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
