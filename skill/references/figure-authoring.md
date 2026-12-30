# 日常建图

`figures` 里每项是一张独立分图。提交和返修见[课题工作流](study-workflow.md)。

## 全套先用一张样品表

按实验记录确定 `paper.samples`，沿用既有顺序和色卡。可为每个 ID 给出 `color` 和 `marker`。默认点形依次为圆、方、上三角、菱形、下三角、六边形。

黑对照配递进蓝或红时，`paper.palette` 可选 `control_plus_cobalt` 或 `control_plus_crimson`。显式样品色优先。

批次前缀相似先核实。同名不同材料应保留不同 ID。图中缺组时保持剩余组的相对顺序和原色。条件用 `condition`，试样用 `specimen_id`。组分占比和工艺阶段只在本图分类。

## 比较连续曲线

优先用专用规则。`source` 是课题内相对路径，列用唯一表头或从零计数的列号，多页文件指定 `sheet`。每组选有依据的代表试样，在同一坐标系比较。图例保留编号。

```json
{"name":"Fig1a","rule_id":"tensile_curve","series":[
  {"source":"prepared/a.csv","x":0,"y":1,"sample_id":"A","specimen_id":"7","label":"A #7"},
  {"source":"prepared/b.csv","x":0,"y":1,"sample_id":"B","specimen_id":"3","label":"B #3"}
]}
```

- 拉伸、松弛、热分析和光谱保留连续实线与测序。近零长尾或边界跳零时核对 `suggested_x_limits` 和原表，确认后另制显示表，披露范围并保留全程。
- DSC 按程序选稳定升、降温段，保留峰区和方向依据。用 `exotherm` 标明已核实的放热方向。重叠峰可设 `waterfall={}` 做显示偏移，原始热流保持不动。
- FTIR 的波数默认降序。`ordinary_xy`、`waterfall`、专用规则和 `views` 都可用 `x_direction="descending"`。上、下限按数值递增填写。`x_scale`、`y_scale`、`limits`、`ticks` 和轴标题按需给出。
- 查 `unit_candidates`。未报时用 `x_unit_unreported` 或 `y_unit_unreported`，后者可简写 `unit_unreported`。表检也可传这些标志和 `x_quantity`、`y_quantity`。在 `unresolved_units` 核对待确认项。不要用无量纲 1 占位。

## 频扫与温扫

流变和 DMA 默认点线。完整测序参与连线，稀疏标记按实尺避让并优先显示显著峰谷。保留逐行 Status，非标准警告列用 `quality_flag` 绑定。按 `quality_notes` 解释空心点和浅虚线，核对 `display_gaps`，避免跨断点连线。

多支曲线压在底部时查看 `multi_series_linear_compression`。若响应均为正，可用 `{"y_scale":"log"}` 复核。含零或负值时保留原值，用线性轴或局部放大。

同一长表可在 `paper.tables` 命名一次。以下示例用 Sample、Angular frequency (rad/s)、G′ (Pa)、G″ (Pa) 四列。两图合用首图图例，单独交付时各开图例。

```json
{"op":"propose","kind":"create",
 "paper":{"tables":{"sweep":{"source":"prepared/sweep.csv","layout":"records"}}},
 "figures":[
   {"name":"Fig1a","rule_id":"rheology_frequency_sweep","table":"sweep","x":"omega","y":"g1","panel_size":"90x55","legend":{"columns":2}},
   {"name":"Fig1b","rule_id":"rheology_frequency_sweep","table":"sweep","x":1,"y":"G″ (Pa)","panel_size":"90x55","legend":false}
 ]}
```

## 一张明细表画统计图

每行一条观测。默认表头为 Sample、Value (MPa)，可加 Condition 和 Specimen。其他表头用 `sample_id`、`condition`、`specimen_id` 和 `value` 选列。没有编号时按组内行序编号，独立重复数仍须作者确认。

**均值与误差**。下表试样列名为 ID。每组至少两行，直接得到均值 ± 样本 SD。需要标准误时加 `error_definition="SEM"`。

```json
{"name":"Fig2b","quantity":"Strength","replicates":{"source":"prepared/raw.csv","specimen_id":"ID"}}
```

**分布与离群点**。同表加 `projection.box` 即画箱线叠点。非负量均值减 SD 穿零，或至少三次复测且 CV > 0.40 时，结合 `skewed_nonnegative_dispersion` 核对分布。保留小幅负漂原值。

```json
{"name":"Fig2c","quantity":"Strength","replicates":{"source":"prepared/raw.csv","specimen_id":"ID"},"projection":{"box":true}}
```

四分位数按 (n−1)p 线性插值，须端取 1.5 IQR 内最远观测，落入箱内时收在箱边。保留全部离群点。在工作台和 Source Data.xlsx 核对原值与统计。无需另制汇总、抄写五数或附旁证。仅有外部统计时映射 `summary` 或给外部 `boxes`，不反推试样。

**条件比较**。长表按样品和 Condition 分组，同一样品深浅区分条件，图例呈现两档。只有明确按条件着色时才设 `color_by="condition"`。

```json
{"name":"Fig2d","quantity":"Strength","replicates":{"source":"prepared/trials.csv"},"marks":"grouped_bars","panel_size":"90x55","legend_columns":2,"order":["A","B"]}
```

簇状箱图和点图分别用 `grouped_boxes` 和 `grouped_points`。单个工艺过程用 `categorical`，`x_label` 可直接写 Stage。按编号比较时用 `ordinary_xy` 与 `marks="point"`，按已有文本分系列并显示图例，空白组单列。

## 纸面复核

默认 60 × 55 mm。多簇或全景可拓至 85–120 mm。双排可用 120 × 112.5 mm。预览时逐一检查样品色、顺序、双条件图例、轴向和仪器警告点。留意 `collapsed_boxplot_iqr` 提示的小于 1.5 pt 的箱体。密集区可拓宽、局部放大或改用适合量程的标度。核对原观测数，不移动或删除测值。

## 按需找模板

`sciplot_rules_catalog` 用 query 搜索，rule_id 查契约，archetype 按概览 ID 取短模板。table_inspect 首次探表只传来源，选列时用测量规则查 x/y，网格规则才传 z。

| 任务 | 查询入口 |
| --- | --- |
| 三维曲面、垂幕、反应路径 | `surface_3d`、`waterfall_3d`、`energy_pathway` |
| 极坐标、桑基图、矩阵、分面 | `orientation_rose`、`alluvial_flow`、`matrix_plot`、`facet_grid` |
| 三元相图、等高线、多边形、图像、显著性 | 查询 `ternary`、`contour`、`polygon`、`media_view`、`bracket` |
| 放大、共轴、共享图例 | `step_area_zoom` 或 `multi_view` 契约中的 `share_scales`、`shared_legend` |

Ashby 图给实验绑定标明真实 sample_id，文献绑定用 series_role=literature，映射 reference 列，文献点不计入实验 n。包络 polygon 由外部计算，附 derived 上游。引线用 point_labels 的 mode=leader。

多视图把列选择写在具名 `bindings`，各视图引用 ID。自由图层只在 `mappings` 选列。多曲线主图显式开 legend。插图 `placement` 给父视图、尺寸和锚点，`margins_mm` 按左、上、右、下排列。

```json
{"name":"Fig3a","panel_size":"120x55","bindings":{"signal":{"source":"prepared/signal.csv","x":0,"y":1}},
 "views":[{"id":"main","rule_id":"ordinary_xy","bindings":["signal"],"marks":"line"},
 {"id":"detail","zoom":{"view":"main","x":[1,2],"y":[2,3]},
 "placement":{"parent_view":"main","anchor":"auto","size_mm":[32,18],"margins_mm":[9,2,3,6]},
 "axis_layout":{"x":{"label_visible":false},"y":{"label_visible":false}}}]}
```
