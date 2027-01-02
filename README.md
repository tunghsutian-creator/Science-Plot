<h1 align="center">SciPlot 15.4.0</h1>

<p align="center">SciPlot is a research plotting engine and local workbench for AI agents, with fixed print dimensions in millimeters, native data and clearance checks, interactive review and one-click export of editable layered SVG, PDF, traceable Source Data and a statistical reporting summary.</p>

<p align="center"><a href="README_CN.md">中文</a> · <a href="#quick-start">Quick start</a> · <a href="#capabilities-gallery">Gallery</a> · <a href="docs/assets/atlas.zip">Example kit</a> · <a href="docs/assets/showcase_plate.svg">Layered SVG</a> · <a href="docs/assets/showcase_plate.pdf">Plate PDF</a> · <a href="docs/assets/Source%20Data.xlsx">Source Data</a> · <a href="docs/assets/Statistical_Reporting_Summary.md">Statistical report</a></p>

<p align="center">
  <img src="docs/assets/badge-macos.svg" alt="macOS · Apple silicon">
  <img src="docs/assets/badge-mcp.svg" alt="MCP · MCP Apps">
  <img src="docs/assets/badge-vectors.svg" alt="Layered SVG · PDF">
  <a href="LICENSE"><img src="docs/assets/badge-license.svg" alt="GPL-2.0-or-later"></a>
</p>

<p align="center">
  <a href="docs/assets/showcase_plate.png"><img width="61%" src="docs/assets/showcase_plate.png" alt="Seven panels of synthetic measurements at final print size"></a>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/workbench-en-dark.png">
    <img width="37%" src="docs/assets/workbench-en-light.png" alt="Local workbench with twelve panels, two pending comments and a locked spectrum">
  </picture>
</p>

<p align="center"><sub>Composite Films · Synthetic data only · Four filler levels · 180 × 170 mm at print size</sub></p>

## Why SciPlot?

| Task | A typical AI plotting script | SciPlot |
| :--- | :--- | :--- |
| Fit a column | Resize the finished image and recheck the type. | Set the width in mm. Fonts and strokes keep their point sizes through assembly. |
| Verify the figure | Compare the output with the input by eye. | Verify every point against the native output, check text collisions and reopen from frozen inputs. Style warnings stay separate. |
| Combine views | Coordinate axes and positions by hand. | Bind data, scales and legends independently. Compose views from points, lines, segments and polygons. |
| Review and publish | Exchange screenshots and reconcile file versions. | Pin a change, compare proposals and lock approved panels. Export figures and observations together. |

## Capabilities gallery

Select a panel for its layered SVG. Open the [atlas](docs/index.html) locally to inspect each drawing request.

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/tension.svg"><img width="100%" src="docs/assets/tension.png" alt="Four tensile traces and a transparent peel-force inset"></a><br>
      <strong>Two measurements, one legend</strong> · <sub>90 × 55 mm</sub><br>
      The inset pairs each tensile trace with the mean ± SD of 29 peel tests.
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/spectra.svg"><img width="100%" src="docs/assets/spectra.png" alt="Four offset spectra on a common scale"></a><br>
      <strong>Stacked spectra</strong> · <sub>90 × 55 mm</sub><br>
      Four spectra keep a common intensity scale. The shaded band marks the shifting peak.
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/rheology.svg"><img width="77%" src="docs/assets/rheology.png" alt="Complex viscosity against angular frequency"></a><br>
      <strong>Frequency sweep</strong> · <sub>60 × 55 mm</sub><br>
      Logarithmic axes show viscosity across four decades of angular frequency.
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/violin.svg"><img width="77%" src="docs/assets/violin.png" alt="Violin profiles, boxes, medians and individual points"></a><br>
      <strong>From points to distributions</strong> · <sub>60 × 55 mm</sub><br>
      Each violin combines a density polygon, quartiles, a median and all 29 observations behind its bar.
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/ternary.svg"><img width="100%" src="docs/assets/ternary.png" alt="Ternary diagram with haze inset"></a><br>
      <strong>Ternary coordinates</strong> · <sub>90 × 55 mm</sub><br>
      A haze measurement fits in the free corner above the three composition paths.
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/scan.svg"><img width="100%" src="docs/assets/scan.png" alt="Simulated radial domains and line scan"></a><br>
      <strong>Calibrated media</strong> · <sub>90 × 55 mm</sub><br>
      A native 25 µm scale bar accompanies a simulated polarized micrograph and its 800-point line scan.
    </td>
  </tr>
</table>

<details>
<summary>Explore the second plate · Aligned marginals and flow ribbons</summary>

<p align="center">
  <a href="docs/assets/marginals.svg"><img width="65%" src="docs/assets/marginals.png" alt="Intensity map with aligned sums and an independent color bar"></a>
  <a href="docs/assets/ribbons.svg"><img width="32.5%" src="docs/assets/ribbons.png" alt="Five flows connecting three bins"></a>
</p>

The 120 × 55 mm heatmap shares both axes with its marginal sums and keeps a separate color bar. Five ribbons on a 60 × 55 mm panel account for all 16 units transferred between bins.

</details>

[Loss factor curves](docs/assets/damping.svg) · [Second plate (PDF)](docs/assets/coordinate_plate.pdf) · [Layered SVG](docs/assets/coordinate_plate.svg)

### From individual tests to a property map

[![Strength and elongation, stepped rate and temperature spectra](docs/assets/response_plate.png)](docs/assets/response_plate.pdf)

- [Fig. 3a](docs/assets/tradeoff.svg) pairs five tensile specimens per formulation. Both arms show sample SD. Color encodes filler content. Bubble area encodes specific energy absorption (SEA). Compare the specimen IDs in both observation blocks of the worksheet.
- [Fig. 3b](docs/assets/steps.svg) holds each rate until the next observation. The worksheet keeps all ten records.
- [Fig. 3c](docs/assets/temperature.svg) uses one continuous scale for twelve temperatures. The dashed box links the weak peak to its enlarged view.

[Third plate (PDF)](docs/assets/response_plate.pdf) · [Layered SVG](docs/assets/response_plate.svg)

Ask the AI to read a reference image and look up a template with `sciplot_rules_catalog(archetype=...)`. Supply the colors as a `paper_config.palette` array of hex values. For comparisons try `grouped_bars`, `span_bar` or `dumbbell`. For a `raincloud`, provide the individual tests, box summaries and an externally calculated density table. For fields use `quiver_field` with a calibrated vector key.

The last row of each plate shows what happens to the underlying measurements. [XRD curtains](docs/assets/waterfall.svg) and a [response surface](docs/assets/surface.svg) keep the input XYZ coordinates. Compare the two [reaction pathways](docs/assets/pathway.svg) and follow the [energy flows](docs/assets/alluvial.svg) through their intermediate nodes. In the [six facets](docs/assets/facets.svg), gray context lines add no observations.

## How it works

1. **Start a Study.** Even for one panel, ask the AI to initialize a study or read the existing brief. Review the proposed figure and its size, palette, fill and resolution warnings. Use `adjust` for local edits to views, layers and styling and `revise` for data updates.
2. **Review in the workbench.** Click the candidate to zoom up to 400% and annotate a point or region. Once an accepted panel exists, compare revisions side by side or with a swipe. Review a whole-panel redesign with `replace`, discard a panel with `remove` or swap labels with `rename`. Accept or reject each proposal. Lock finished panels.
3. **Publish.** Place panels on 30 mm columns or specify journal widths. A 120 × 112.5 mm panel aligns with two 55 mm rows and their 2.5 mm gap. Export layered SVG, PDF and `Source Data.xlsx`. The violin sheet keeps all 116 observations and omits density vertices.

In the workbench or MCP App, select **Annotate** and click an object, or drag at least 5 screen pixels to mark a region. For a zoom, draw one box around the peak and another where the inset should go. Each Box-Pin records its size in mm and up to 16 target addresses. Eligible Cartesian plots also provide a data interval. A box inside a view carries the relative placement. Drawing a box leaves the artwork unchanged.

Hover over a point to see its frozen values and source row. Press **C** to copy the reading and address. Hold **Shift** and drag to measure the physical distance in millimetres, even while annotating. Compatible linear axes also show changes in the measured quantities.

Use a single `batch` to combine 2–12 edits, new panels and placement steps. One acceptance applies them together. A history entry restores the previous state. Use `retarget` to change journals and verify that frozen tables match. The renderer can adjust automatic bounds or margins after a measured collision. Explicit limits and panel locks remain in force.

In the lightbox, choose **Save & copy AI prompt**. Once the note or pin is saved, paste the study path and `sciplot_study_brief(scope="revision_queue")` request into your AI client. **Revision Queue** lists notes, pins and rejection reasons across the paper. Locked panels are skipped. Click a pin to locate it. Rejecting a proposal ends its review.

For pending panels, give the AI the same `proposal_id` for inspection, preflight and submission. It can adjust the display, replace a chart or quantity, revise the data, rename or remove panels, or combine those steps in a batch before you accept anything. The revised proposal stays pending. List handled pin IDs in `resolve_pins` for partial edits. Renamed panels keep open pins. Removing a panel archives its comments. Accepting a revision archives the comments it resolves.

When you change a theme, palette or preference in the workbench, review the affected panels and locks, then choose **Apply** or **Cancel**. These style changes preserve open comments and rejection reasons. A history rollback restores figures, groups and layouts, merges recoverable comments and leaves prepared files unchanged.

Layered SVG keeps scientific labels in editable text runs. Plate panels are translated groups in one viewport. Clipping remains where strokes can cross a plot boundary.

## Review the evidence on the page

- **Inspect the proof.** Request `return_preview=true` on a proposal or use `sciplot_proposal_preview` before acceptance. Check the returned scale. If peaks obscure a weak signal, retain the full trace and add a zoom. Start with a built-in palette. Color vision and grayscale checks give separate suggestions. Neither changes the marks on a curve.
- **Compare with published data.** Mark external points with `series_role="literature"`. Keep the reference column, supply any envelope as an externally computed polygon and use `point_labels` for leaders. An `iso_line` can show a constant ratio on log scales.
- **Align experiments.** Use `orientation="vertical"` to place a voltage profile alongside a map with a shared time axis. For compositions, `stack_bars` can link categories with ribbons. With `composition_100` enabled, each total must be 99.85–100.15%. SciPlot leaves the measured values unchanged.

## From measurements to reviewer response

- **Two physical scales.** Derive a top axis from measured X with `coupled_x`. Use stacked views with a shared X for independent quantities. Add reference cards with `reference_tracks` and label measured peaks with `peak_callout`. Reference sticks are excluded from experimental counts and Source Data.
- **Comparable panels.** Use `paper_config.scale_groups` for matching axes or `color_groups` for matching color scales. Review all linked panels when new measurements extend the range. A locked peer blocks conflicting updates.
- **Print and placement.** Calibrate the on-screen ruler once, then inspect the 1:1 print view. In Illustrator, place `figures/<panel>.svg` or its PDF as a link. Acceptance refreshes both files. Save manual edits separately before restoring a managed output.
- **Peer review.** Seal the accepted submission with `sciplot_study_milestone` and a unique ID. Query `sciplot_manuscript_ledger` with `since_milestone="R0"` and a control sample to compare numbering and values. Place response panels in a `rebuttal` group. The workbench exports them, their workbook and optional side-by-side comparisons to `exports/rebuttal/`. They stay out of the submission workbook.

## Bring meeting figures into one paper

Inspect instrument originals with `sciplot_raw_inspect` to locate table headers, units and data ranges before preparing plot tables. On first review, follow the workbench link or run `sciplot serve <directory>`. Open each candidate to inspect its data and request changes. When a prior version exists, compare the two. Accept to update PDF, layered SVG and white 300 dpi PNG copies in `figures/`.

Use `sciplot_study_discover` with absolute `roots` and `include_recent=false` to inventory only the meeting folders you select. In the target study, submit one [import proposal](skill/references/study-workflow.md) with a panel rename map and a sample ID map per source. Confirm ambiguous identities with the author. Choose an ordered paper palette, set `harmonize_style` and `retarget_widths`, and review the resulting journal widths. A batch can add grid and compose steps in the same review.

The accepted observations stay frozen. Inspect any `frozen_only` entries for missing original tables. Check specimen cards, the manuscript ledger and the exported workbook before submission. The color drawer previews a new paper palette and preserves explicit layer highlights.

## Check what each number means

All built-in palettes draw measured curves as solid lines by default. Continuous traces such as tensile curves and spectra omit markers. Frequency and temperature sweeps in rheology and DMA use sparse markers. Summary bars show the error bars by default. Ask for individual points explicitly or use a box plot with points to inspect the distribution.

Check `unresolved_units` before acceptance. A familiar heading such as Density may supply a default display unit when the source omits it. For an ambiguous heading such as Mass or Modulus, check the instrument record and select a unit from `unit_candidates`. General XY and categorical plots retain the original quantity in headings such as Intensity (mV) and Phase (%). Keep the status column so the reviewer can distinguish acquisition modes from measurement warnings. Short runs of warnings retain their hollow markers. Check the panel at print size. If the markers touch on a narrow plot, try a wider panel in a pending revision and verify that all original rows remain in the workbook.

New figures use v5 strokes of 1 pt for curves, 0.75 pt for frames and 0.5 pt for guides. Typical outer diameters are 2.4 pt for specimen points and 3.8 pt for curve markers. Dense groups can use smaller symbols. Reopened v4 projects retain their frozen styles. Proposals open the workbench for review by default.

SciPlot 15.4.0 includes 57 rules across seven domains. Use `sciplot_table_inspect` before plotting and `sciplot_rules_catalog` for the matching contract. Custom domains in `~/.sciplot/domains/` are frozen into the study. Journal profiles for Nature, Wiley, ACS and Elsevier set print constraints independently of the drawing style. The v5 style snapshots use the VisualTheme v4 file format. Check your target journal’s current instructions before submission.

- **Check long tables by sample.** Pass `x` and `y` to `sciplot_table_inspect` to try a column pair. Repeated Sample IDs are grouped automatically. Use `group_by` for a different identifier. A constant run can be a genuine plateau. Compare it with the raw trace before making any change in an [external script](skill/references/preprocessing-recipes.md).
- **Confirm acceptance before delivery.** If `has_accepted_figures` is false, review the pending proposal in the workbench. An accepted study can still have newer proposals waiting. Export uses the accepted figures and reports upstream changes and outstanding statistical reviews separately.
- **Reuse a reviewed panel.** Read `sciplot_panel_recipe` and supply new bindings with `clone_from`. The [23 supported preferences](skill/references/study-workflow.md) cover curves, markers, statistics, axes, legends, insets and publication defaults. Personal, paper, domain and rule settings apply in that order. Explicit panel settings win and saved panels retain their resolved values offline. A preference proposal takes effect after acceptance in the local workbench.
- **Trace a result.** Keep raw files and the external script that produced the summary. Register them with `sciplot_study_register`. A matching `prepared/<stem>.derivation.json` lets SciPlot verify hashes, specimen IDs, means and SD or SEM against the plotted values. Click a bar in the lightbox to see the underlying evidence. A stale chain blocks submission. The checks do not establish the scientific validity of the method.
- **Review a revision.** A Pin identifies the SVG target and position. Inspect the `adjust` invariance report and highlighted areas before accepting a change. Use the read-only `sciplot_manuscript_ledger` with a control sample or a previous generation to check renamed figures, sample labels, units, intervals and updated values. Your AI client can compare those facts with the manuscript. Finish complex layouts in Illustrator.

Use `sciplot_statistical_summary` or download the Markdown from the workbench. The submission and delivery packages pair the workbook with `Statistical_Reporting_Summary.md`. The report lists specimen counts, variability, registered tests and exclusions, then drafts Methods and legend text. Review pending items before publication. Counts marked “shown” describe the display only. In this example, panels 1a and 1d both use the same four groups of 29 specimens.

Try these read-only requests after accepting the atlas panels.

```sh
sciplot study . --request '{"op":"manuscript_ledger","baseline_sample":"A"}' --json
sciplot study . --request '{"op":"statistical_summary"}' --json
```

### Keep a sample identifiable across panels

Set sample IDs, order, colors and markers once in `paper.samples`. Keep specimen numbers, process stages and mixture components in their own columns. For consistent light-to-dark shades across bars, boxes, curves and points, set the condition order once in `paper.conditions`. Use `line_style` to distinguish overlapping traces. Check the actual preview after a reorder or a subset.

For an error bar or a box with observations, use [one replicate table](skill/references/figure-authoring.md). SciPlot computes the mean, sample SD, SEM, linear quartiles and whiskers inside 1.5 IQR. Inspect the source rows, confirm the experimental unit, then review the panel at print size. Positive sweep data may use a logarithmic scale when the linear view compresses multiple traces.

## Quick start

**New in 15.4.0.** Inspect a clean CSV or XLSX directly inside the study folder. You can inspect up to eight named files together and add panels while revising a pending proposal. If a name matches several versions, select the proposal ID or accepted generation. Keep studies that use direct file paths on 15.4.0 or later.

To plot replicates, bind a single table with Sample, optional Condition and Specimen, and Value. Use `projection.box=true` for boxes with observations. For an unreported measurement unit, set `x_unit_unreported=true` or `y_unit_unreported=true` (`unit_unreported` for Y) on the figure, view or binding. Check `unresolved_units` before publication. In the review tab, type a panel number and press Enter to jump to it. MPO photographs display the primary frame with its EXIF orientation.

**1 · Install** on an Apple silicon Mac. Save the trusted Mac build matching this source as `$HOME/Downloads/SciPlot-15.4.0-macos-arm64.zip`. If you have an independently verified SHA-256 digest, pass it as the second argument. From the unpacked source directory, run

```sh
bash scripts/install.sh "$HOME/Downloads/SciPlot-15.4.0-macos-arm64.zip"
```

**2 · Connect your AI client.** Replace `codex` with `claude-code`, `cursor`, `claude` (Claude Desktop) or `antigravity` as needed.

```sh
"$HOME/.local/bin/sciplot" connect --client codex
```

**3 · Copy this prompt.** Restart the client and open an empty writable folder with a file-enabled agent.

```text
Use SciPlot to create a study called FirstPlot here.
Make a synthetic table with Time (s) = [0, 1, 2, 3, 4, 5]
and Signal (mV) = [0, 2, 5, 6, 6.5, 7].
Propose Fig1a as a 60 × 55 mm line chart. Wait for my review.
```

Review the proposal in an MCP Apps client or open the latest study with `$HOME/.local/bin/sciplot serve`.

<details>
<summary>Build, verification, PATH and workbench language</summary>

- The Mac archive bundles Python, Qt and Veusz. For a local build, see [Mac build and checks](checks/README.md). The archive is not notarized by Apple. Pass an independently verified SHA-256 as the installer’s second argument.
- Add `export PATH="$HOME/.local/bin:$PATH"` to your shell profile. Check for `ready` with `sciplot doctor --json`. Preview client changes with `sciplot connect --print`.
- **Project compatibility.** You can reopen and edit v4 projects saved in 8.0.0, 8.1.0, 9.0.0, 10.0.0, 11.0.0, 12.0.0 and 12.1.0 and reproduce figures from their saved data and styles. Keep the original files and software for earlier formats and recreate those studies from source tables. The installer preserves earlier versions and local preprocessing scripts and stops on a different build of the same version.
- **Local styles.** This build tracks overrides by layer, so individual curves keep their custom widths when the paper default changes. Even if the original SciPlot 15.1.0 release opens a newer project, **do not reapply paper-wide style preferences there** because doing so can overwrite those widths.
- Download Source Data independently from the workbench menu.
- Choose **Export and more → Language** for English, Chinese or the system language. New studies export to `exports/submission/`. Existing studies retain their configured destinations.

</details>

## MCP & automation

Use `sciplot mcp` for stdio. For Streamable HTTP, append `/mcp` to the local URL printed by `sciplot serve`, usually `http://127.0.0.1:47120/mcp`.

<details>
<summary>Reproduce Composite Films from the source directory</summary>

Open `docs/index.html` locally to browse the figures. To rebuild them, start in the source directory with a fresh `Atlas` folder.

```sh
mkdir Atlas && cd Atlas
unzip ../docs/assets/atlas.zip
sciplot study . --request '{"op":"init","title":"Composite Films"}' --json
sciplot study . --request register.json --json
sciplot study . --request create.json --json
sciplot serve . --no-open
```

Open the printed address and review the seventeen panels. After acceptance, run the following commands **one at a time** from a second terminal in `Atlas`. Review and accept each proposal before continuing. They adjust the bar opacity, group the panels and assemble the three plates.

```sh
sciplot study . --request adjust.json --json
sciplot study . --request grid.json --json
sciplot study . --request compose.json --json
sciplot study . --request compose-2.json --json
sciplot study . --request compose-3.json --json
```

Choose **Export for Submission** with SVG and PDF. The workbook has 15,083 data rows across seventeen sheets, counting side-by-side blocks once per row. The inset and the violin sheet use the same 116 peel measurements. The simulated image and derived vertices are in the kit.

</details>

## Documentation

[Architecture](docs/ARCHITECTURE.md) · [Study workflow](skill/references/study-workflow.md) · [Figure authoring](skill/references/figure-authoring.md) · [Tests](checks/README.md) · [Benchmarks](benchmarks/sciplot_bench/README.md) · [License](LICENSE) · [Third-party notices](docs/THIRD_PARTY_NOTICES.md)
