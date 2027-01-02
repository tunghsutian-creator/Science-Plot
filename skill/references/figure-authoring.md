# 日常建图

`figures` 每项一图，常规从 60×55 mm 起，明确的 panel_size 优先。[提交与返修](study-workflow.md)

## 全套先用一张样品表

`paper_config.samples` 按实验顺序设 color、marker。默认圆、方、上三角、菱形、下三角、六边形。

未设个人偏好时默认 `refined_bright_8`。黑对照配蓝或红梯度用 `control_plus_cobalt` 或 `control_plus_crimson`，省略 color。

同材同 sample_id，试样用 specimen_id。缺组保序保色，组分、阶段分列。雷达局部用 `samples.A` 设 legend_label、color、marker。改全稿用 revise。

## 比较连续曲线

`source` 用课题相对路径，按唯一表头或零起列号选列，多页选 `sheet`。代表试样须有依据，同轴比较并保留编号。

```json
{"name":"Fig1a","rule_id":"tensile_curve","series":[
  {"source":"prepared/a.csv","x":0,"y":1,"sample_id":"A","specimen_id":"7","label":"A #7"},
  {"source":"prepared/b.csv","x":0,"y":1,"sample_id":"B","specimen_id":"3","label":"B #3"}
]}
```

- 实测默认等宽，按采集顺序。拟合标 `series_role="fit"`，勿用改角色换线型。长尾、跳零查 `suggested_x_limits`。`limits` 加 `clip_to_limits=true` 只截显示窗。
- DSC 选稳定升降温段，保留峰区与依据，核实 `exotherm` 方向。重叠峰用 `waterfall={}` 偏移显示，保留原热流。
- FTIR 波数默认降序。其他图可用 `x_direction="descending"`，`limits` 仍递增。标题可用同量同单位的符号，不能改量或倍率。
- 查 `unit_candidates`，未报用 `x_unit_unreported`/`y_unit_unreported`（可简写 `unit_unreported`）。表检可传这些标志及 `x_quantity`/`y_quantity`。核对 `unresolved_units`，勿用 1 占位。

## 频扫与温扫

流变与 DMA 按原序连线，峰谷优先标记。保留 Status，其他警告列用 `quality_flag`。默认分段弱显。作者指定时在 `views[].layers[]` 用 `{"binding_id":"A","marks":"point_line","warning_display":"continuous"}` 沿原序连线，或 `"isolated"` 单独淡显警示点。真正缺测仍断线，画法不决定纳入。核对 `quality_notes`、`display_gaps` 和源数据。

遇 `multi_series_linear_compression` 且全正，用 `{"y_scale":"log"}` 复核。非正值保留，用线性轴或放大。

`paper_config.tables` 复用 Sample、Angular frequency (rad/s)、G′ (Pa)、G″ (Pa) 长表。只声明用到的表。并看两图可只显示一处图例。

```json
{"op":"propose","kind":"create",
 "paper_config":{"tables":{"sweep":{"source":"prepared/sweep.csv","layout":"records"}}},
 "figures":[
   {"name":"Fig1a","rule_id":"rheology_frequency_sweep","table":"sweep","x":"omega","y":"g1","legend":{"columns":2}},
   {"name":"Fig1b","rule_id":"rheology_frequency_sweep","table":"sweep","x":1,"y":"G″ (Pa)","legend":false}
 ]}
```

## 一张明细表画统计图

每行一测。默认 Sample、Value (MPa)，可加 Condition、Specimen。异名用 `sample_id`、`value`、`condition`、`specimen_id`。缺号按组内行序，作者确认独立重复数。

**均值与误差**。每组至少两行，默认均值 ± 样本 SD，标准误设 `error_definition="SEM"`。

```json
{"name":"Fig2b","quantity":"Strength","replicates":{"source":"prepared/raw.csv","specimen_id":"ID"}}
```

**分布与离群点**。同表加 `projection.box` 即画箱线叠点。非负量均值减 SD 穿零，或至少三次复测且 CV > 0.40 时，结合 `skewed_nonnegative_dispersion` 核对分布。保留小幅负漂原值。

```json
{"name":"Fig2c","quantity":"Strength","replicates":{"source":"prepared/raw.csv","specimen_id":"ID"},"projection":{"box":true}}
```

四分位按 (n−1)p 线性插值，原生须默认 1.5 IQR，极值须在图上给 `whisker_definition="minmax"`。外部 summary 或 boxes 不反推试样或算法。保留离群点。

**条件比较**。长表 Condition，曲线 condition。单值表确认 order 和 paper_config.conditions。连均值用 `marks="grouped_points",connect=true`，核对 color_by。

```json
{"name":"Fig2d","quantity":"Strength","replicates":{"source":"prepared/trials.csv"},"marks":"grouped_bars","legend_columns":2,"order":["A","B"]}
```

可查 single_values、connected_means、external_boxes、minmax、warning_display、color_scale_id。核对回执的图元、统计和配色。缺槽断开，不配对试件。`view:main.condition_labels` 映射原条件名。图层 where 筛 sample_id、condition、statistic_role。箱线连接须选 mean 或 median。

## 纸面复核

双排可用 120 × 112.5 mm。`collapsed_boxplot_iqr` 指箱体不足 1.5 pt。`crowded_markers` 提醒实尺复查空心点和雷达近邻，勿移点或补缺。

## 按需找模板

`sciplot_rules_catalog` 按 rule_id、query 或 archetype 查模板。雷达逐轴注明单位和优劣方向。文献在 `paper_config.samples.<id>` 设 `role="reference"` 和 `group`。`table_inspect` 的网格和三维图可传全套 x/y/z。`binding_ready=true` 才展开 `binding` 做提案或只读预检。mapping 只读。binding_example 须按 missing_roles 补全。

| 任务 | 查询入口 |
| --- | --- |
| 五轴缺值雷达、位置热图、阴影 | `performance_radar`、`slope_map`、`modulus_profile` |
| 三维曲面、垂幕、反应路径 | `surface_3d`、`waterfall_3d`、`energy_pathway` |
| 极坐标、桑基图、矩阵、分面 | `orientation_rose`、`alluvial_flow`、`matrix_plot`、`facet_grid` |
| 三元相图、等高线、多边形、图像、显著性 | 查询 `ternary`、`contour`、`polygon`、`media_view`、`bracket` |
| 放大、共轴、共享图例 | `step_area_zoom` 或 `multi_view` 契约中的 `share_scales`、`shared_legend` |

Ashby 图实验标真实 `sample_id`，文献设 `series_role=literature` 与 `reference` 列（不计入实验 n）。外部包络 `polygon` 附 derived 上游，引线用 `point_labels` 的 `mode=leader`。

具名 `records` 按 `sample_id`、`condition` 取行，唯一组可省。多组用顶层 `table`，整表用 `all_records=true` 且勿标单一样品。

绑定管列和身份，视图管轴和图例。多层例外用 layers 引用 binding_id。整图或视图笔画同时匹配多种角色时默认只改实测层。拟合、基线请指定系列或图层。局部线宽用 `marks=[{"type":"line","style":{"line_width_pt":1.25}},{"type":"point"}]`。marker_diameter_pt 是外径，旧 marker_size_pt 是半径。自由层用 mappings。插图 margins_mm 按左上右下排。

```json
{"name":"Fig3a","panel_size":"120x55","bindings":{"signal":{"source":"prepared/signal.csv","x":0,"y":1}},
 "views":[{"id":"main","rule_id":"ordinary_xy","bindings":["signal"],"marks":"line"},
 {"id":"detail","zoom":{"view":"main","x":[1,2],"y":[2,3]},
 "placement":{"parent_view":"main","anchor":"auto","size_mm":[32,18],"margins_mm":[9,2,3,6]},
 "axis_layout":{"x":{"label_visible":false},"y":{"label_visible":false}}}]}
```

独立统计插图查 `sciplot_rules_catalog(rule_id="multi_view")`，用独立的 replicates 绑定和 placement。zoom 仅复用父图数据。
