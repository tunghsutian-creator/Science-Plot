# 日常建图

`figures` 每项一图，默认省略尺寸（原生 60×55 mm）；指定尺寸照用，拥挤时再加宽至 90/120 mm。[提交与返修](study-workflow.md)

## 全套先用一张样品表

`paper.samples` 沿用实验顺序和色卡，可指定 `color`、`marker`。默认圆、方、上三角、菱形、下三角、六边形。

未设个人偏好时默认 `refined_bright_8`。黑对照配蓝或红梯度用 `control_plus_cobalt` 或 `control_plus_crimson`，省略 color。

核实相似前缀。异材异 ID，缺组保序保色。组分和工艺阶段仅本图分类。

## 比较连续曲线

`source` 用课题相对路径，按唯一表头或零起列号选列，多页选 `sheet`。代表试样须有依据，同轴比较并保留编号。

```json
{"name":"Fig1a","rule_id":"tensile_curve","series":[
  {"source":"prepared/a.csv","x":0,"y":1,"sample_id":"A","specimen_id":"7","label":"A #7"},
  {"source":"prepared/b.csv","x":0,"y":1,"sample_id":"B","specimen_id":"3","label":"B #3"}
]}
```

- 实测按采集顺序用实线，等宽，勿加粗浅线。拟合标 `series_role="fit"`。仅按作者要求设 `line_style`（`solid`/`dashed`/`dotted`/`dashdot`）。长尾、跳零核 `suggested_x_limits`，可设 `limits` + `clip_to_limits:true` 非破坏截窗，保留全程冻结数据。
- DSC 选稳定升降温段，保留峰区与依据，核实 `exotherm` 方向。重叠峰用 `waterfall={}` 偏移显示，保留原热流。
- FTIR 波数默认降序。其他图可用 `x_direction="descending"`，`limits` 仍递增。按需设 `x_scale`、`y_scale`、`ticks` 和轴标题。
- 查 `unit_candidates`，未报用 `x_unit_unreported`/`y_unit_unreported`（可简写 `unit_unreported`）。表检可传这些标志及 `x_quantity`/`y_quantity`。核对 `unresolved_units`，勿用 1 占位。

## 频扫与温扫

流变与 DMA 全程连线，稀疏标记优先峰谷。保留逐行 Status，其他警告列用 `quality_flag`。按 `quality_notes` 解释空心点和浅虚线，核对 `display_gaps` 防止跨断点连线。

出现 `multi_series_linear_compression` 且响应全正，可用 `{"y_scale":"log"}` 复核。非正值保留，用线性轴或放大。

`paper.tables` 复用 Sample、Angular frequency (rad/s)、G′ (Pa)、G″ (Pa) 长表。两图共享图例，单独交付时各开图例。

```json
{"op":"propose","kind":"create",
 "paper":{"tables":{"sweep":{"source":"prepared/sweep.csv","layout":"records"}}},
 "figures":[
   {"name":"Fig1a","rule_id":"rheology_frequency_sweep","table":"sweep","x":"omega","y":"g1","legend":{"columns":2}},
   {"name":"Fig1b","rule_id":"rheology_frequency_sweep","table":"sweep","x":1,"y":"G″ (Pa)","legend":false}
 ]}
```

## 一张明细表画统计图

每行一条观测。默认 Sample、Value (MPa)，可加 Condition、Specimen。异名用 `sample_id`、`value`、`condition`、`specimen_id` 选列。缺号按组内行序编号，作者确认独立重复数。

**均值与误差**。每组至少两行，默认均值 ± 样本 SD，标准误设 `error_definition="SEM"`。

```json
{"name":"Fig2b","quantity":"Strength","replicates":{"source":"prepared/raw.csv","specimen_id":"ID"}}
```

**分布与离群点**。同表加 `projection.box` 即画箱线叠点。非负量均值减 SD 穿零，或至少三次复测且 CV > 0.40 时，结合 `skewed_nonnegative_dispersion` 核对分布。保留小幅负漂原值。

```json
{"name":"Fig2c","quantity":"Strength","replicates":{"source":"prepared/raw.csv","specimen_id":"ID"},"projection":{"box":true}}
```

四分位数按 (n−1)p 线性插值，须取 1.5 IQR 内最远观测，保留离群点，用工作台和 Source Data.xlsx 核对。仅有外部统计用 `summary` 或 `boxes`，勿反推试样。

**条件比较**。按样品着色，条件由浅至深。长表用 Condition 列，曲线/散点设 `condition`。可用 `paper.conditions` 固定跨图顺序（MCP 用 `paper_config.conditions`）。分类图按条件换色用 `color_by="condition"`。

```json
{"name":"Fig2d","quantity":"Strength","replicates":{"source":"prepared/trials.csv"},"marks":"grouped_bars","legend_columns":2,"order":["A","B"]}
```

簇状箱/点/均值连线用 `categorical` 的 `grouped_boxes`、`grouped_points` 或 `grouped_point_lines`（同 `replicates` 可配 `projection.connect_means:true`）。按编号比较用 `ordinary_xy` 的 point。

## 纸面复核

双排可用 120 × 112.5 mm。`collapsed_boxplot_iqr` 指箱体不足 1.5 pt。`crowded_markers` 提醒实尺复查空心点和雷达近邻，勿移点或补缺。

## 按需找模板

`sciplot_rules_catalog` 按 rule_id、query 或 archetype 查模板。雷达逐轴注明单位和优劣方向。文献在 `paper.samples.<id>` 设 `role="reference"` 和 `group`。`table_inspect` 仅网格传 z。`binding_ready=true` 才展开 `binding` 预检。

| 任务 | 查询入口 |
| --- | --- |
| 五轴缺值雷达、位置热图、阴影 | `performance_radar`、`slope_map`、`modulus_profile` |
| 三维曲面、垂幕、反应路径 | `surface_3d`、`waterfall_3d`、`energy_pathway` |
| 极坐标、桑基图、矩阵、分面 | `orientation_rose`、`alluvial_flow`、`matrix_plot`、`facet_grid` |
| 三元相图、等高线、多边形、图像、显著性 | 查询 `ternary`、`contour`、`polygon`、`media_view`、`bracket` |
| 放大、共轴、共享图例 | `step_area_zoom` 或 `multi_view` 契约中的 `share_scales`、`shared_legend` |

Ashby 图实验标真实 `sample_id`，文献设 `series_role=literature` 与 `reference` 列（不计入实验 n）。外部包络 `polygon` 附 derived 上游，引线用 `point_labels` 的 `mode=leader`。

多视图在具名 `bindings` 选列，单条 `records` 曲线用 `sample_id` 和 `condition` 定位，唯一组可省。多组用顶层 `table` 展开，明确合画整表用 `all_records=true`，不挂单一样品。自由图层在 `mappings` 选列。多曲线主图显式开 legend。插图 `placement` 含父视图、尺寸与锚点，`margins_mm` 按左上右下排。

```json
{"name":"Fig3a","panel_size":"120x55","bindings":{"signal":{"source":"prepared/signal.csv","x":0,"y":1}},
 "views":[{"id":"main","rule_id":"ordinary_xy","bindings":["signal"],"marks":"line"},
 {"id":"detail","zoom":{"view":"main","x":[1,2],"y":[2,3]},
 "placement":{"parent_view":"main","anchor":"auto","size_mm":[32,18],"margins_mm":[9,2,3,6]},
 "axis_layout":{"x":{"label_visible":false},"y":{"label_visible":false}}}]}
```
