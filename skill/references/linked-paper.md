# 一篇论文用一个可重开的工程

先读 `sciplot rules --json`。外部脚本确定科学含义、清洗和换算，保留原始材料与可复跑脚本。SciPlot 按明确的量、单位、样品 ID 和条件取数。不要按文件名、相似图例或颜色猜样品。先看下面的最小例子，再看[交付与核表](manuscript.md)。

## 两张表，三个面板

将下列两个 CSV 分别存为 `trace.csv` 和 `stats.csv`。第一张表允许交错记录、不同长度和各自的 X 序列。第二张表的均值和样本标准差由外部脚本提供，程序用重复测量核算。代表曲线只用于标记何时应重新复核统计。

```csv
Sample,Condition,strain (%),tensile (MPa)
A,dry,0,0
B,dry,0,0
A,dry,1,8
B,dry,1,10
B,dry,2,9
```

```csv
Sample,Condition,Statistic,Tensile strength (MPa),Specific tensile toughness (J/g)
A,dry,mean,8,3
A,dry,sd,1,1
A,dry,value,7,2
A,dry,value,8,3
A,dry,value,9,4
B,dry,mean,10,4
B,dry,sd,1,1
B,dry,value,9,3
B,dry,value,10,4
B,dry,value,11,5
```

将请求存为 `study.json`，在三份文件所在目录运行 `sciplot create --request study.json --json`。示例中的颜色只用于演示。条件独立设色，点形按样品继承。面板名同时是文件名和 Excel 工作表名，请用唯一的安全代码。

```json
{
  "project_file":"Paper.sciplot",
  "paper":{
    "samples":{
      "A":{"color":"#202020","marker":"circle","conditions":{"dry":"#202020"}},
      "B":{"color":"#3568C0","marker":"square","conditions":{"dry":"#3568C0"}}
    },
    "units":{"tensile":"MPa","tensile_strength":"MPa"},
    "tables":{
      "test":{"source":"trace.csv","layout":"records","samples":["A","B"],"conditions":["dry"]},
      "stats":{"source":"stats.csv","layout":"records","samples":["A","B"],"conditions":["dry"]}
    }
  },
  "figures":[
    {"name":"Fig1a","table":"test","rule_id":"tensile_curve"},
    {"name":"Fig1b","table":"stats","rule_id":"tensile_strength","review_with":"Fig1a"},
    {"name":"S1a","table":"stats","rule_id":"specific_tensile_toughness","review_with":"Fig1a"}
  ]
}
```

```sh
sciplot open Paper.sciplot --json
sciplot samples Paper.sciplot --json
sciplot impact Paper.sciplot --sample-id B --json
sciplot manuscript --request Paper.sciplot --output-dir First --json
```

核对 `preflight` 的关联图、独立图和单位，逐项看 `unselected_records`。未知 ID 或条件会报错，已登记但未选中的组会列出。`impact.tables` 区分直接用表的面板和上游改变后需复核的面板。`statistics_pending` 有记录时不能交付受影响的图。

## 输入规则

- `layout=records` 用一行表头。`Sample` 必填。`Condition` 可省，文本必须与样品条件一致。量名后写单位，如 `omega (rad/s)` 和 `g1 (Pa)`，无量纲用 `(1)`。多工作表 Excel 在表声明中指定 `sheet`。可解析 CSV、TSV、XLS、XLSX。不要补零、裁尾或把重复测量塞进图例。
- 表内 `samples`、`conditions` 决定默认顺序。单图可指定子集或覆盖顺序。非笛卡尔组合可用 `"groups":[{"table":"test","samples":["A"],"condition":"dry"},{"table":"test","samples":["B"],"condition":"wet"}]`。有多个候选量的图种必须明确 `x` 或 `y`，如 `rheology_frequency_sweep` 用 `"x":"omega","y":"g1"`。
- 每样品单值可直接画柱或分类点。汇总柱另给 `Statistic` 的 `value`、`mean`、`sd` 行，误差线表示均值 ± 1 个样本标准差。箱线图用 `value` 及外部 `whisker_low`、`q1`、`median`、`q3`、`whisker_high`、`mean`。软件检查顺序、范围和均值，分位数算法由外部负责。
- 同一份粒径数据可以同时画 `cell_diameter` 和带 `"statistic":"mean"` 的 `cell_diameter_vs_modulus`。后者从相应均值行的 `G′ at 1 rad s⁻¹ (Pa)` 读横坐标。点图与柱图共用相同的测量依据。`cell_density` 是对数分类点图。
- `slope_map` 用具名行表，列为 `Sample,Thickness position (mm),S (decades/mm)`。选择同一条件下至少两个样品，每个样品至少两个不同位置。各行在原采样位置按相邻中点划色块，端点外延半格，保留非等距峰顶。空值、重复位置或需表达的间断应先处理。需要各样品横排时指定 `"facet":"horizontal"`。普通规则网格仍用 `heatmap`。
- 同一批点同时用于全图与局部图时，外部脚本可在 records 表里加一列 `Mask:detail`，每行明确填 1 或 0。完整图使用整表。局部 XY 图在面板上写 `"row_mask":"detail"`，只用标为 1 的实测行。可以是一张完整热图与一条局部剖面，也可以是正文与 SI 两个视图。换表时逐行重新选择，重复套图只继承列名。遮掉的行仍可由其他图使用。`unselected_records` 会报告本次所有选图都没使用的行数。坐标留白和轴范围独立处理。不要用这种方式筛掉重复测量。
- 长度不同的并排曲线也可声明 `"sweep":"sweep.csv"`。这种 `paired` 表前三行依次是物理量、单位和样品 ID，接着是测量行。多条件用 `A || dry` 标明每列的身份。关联通道按量和身份查找，换列序无需重选列。只允许各列组末尾整体留空。
- 流变、扭矩和溶胀的时间单位可用 s、min、h、d。同一规则内同一量保持一致。默认流变用 s、溶胀用 h，两者可共存。paper.units 中 `{"time":"s"}` 全局锁定时间，`{"swelling_curve.time":"h"}` 只约束溶胀。请在外部换算数据。
- ordinary_xy、performance_comparison、categorical 和 heatmap 可绑定样品。用表头写明量和单位，或在面板给 x_label、x_unit、y_label、y_unit。显式指定 x、y 列名，联动热图以 Sample 为行并指定 x 和 z。统计散点的 mean 行配合经过核对的 sd 与 value 行显示误差棒。
- 实测与外部拟合两张表可用 `"groups":[{"table":"measured","samples":["A"]},{"table":"model","samples":["A"],"series_role":"fit"}]`。拟合线沿用该样品及条件的主色。图种和物理量保持一致。panel_size、reference_lines 等选项放在面板层。
- 追加图用 `append_to` 和 `expected_generation`。新图可在 `paper.tables` 里只给已有表 ID 和文件路径，沿用其声明。文件内容改变必须先返修。独立图按[单图返修](sample-revision.md)处理。

## 同一本 Excel 中的不同实验

多个表第一次一起声明时，如果 `source` 解析到同一份 Excel，它们共享一个文件版本。分别明确指定 `sheet`。例如将上面两张 CSV 的内容放在同一本已整理的 Excel 中，表的声明可以写成下面这样。其他部分不变。

```jsonc
{"tables":{
  "test":{"source":"prepared.xlsx","sheet":"Stress","layout":"records","samples":["A","B"],"conditions":["dry"]},
  "stats":{"source":"prepared.xlsx","sheet":"Summary","layout":"records","samples":["A","B"],"conditions":["dry"]}
}}
```

`open` 返回 `paper.workbooks`，`impact` 也列出共享的表名。把 `refresh` 设为 `[{"table":"test","source":"new.xlsx"}]`，程序会从同一份新文件核对所有共同登记的表。`workbooks_checked` 给出核过的范围，`table_changes` 反映文件摘要变化，具体改数看 `changes` 和 `delivery`。漏页、多个版本冲突或数据不符会中止。统计复核只对明确填了 `review:true` 的那张表生效，其他工作表不自动通过。`repeat.tables` 同样只需为每本 Excel 指定一个所选表对应的新文件。

不要把同名的不同文件视为一本 Excel。独立登记的表没有共享关系。未登记的工作表不参与检查。要独立替换两张表，请在建图时给出两个独立文件。

## 返修与复用

1. 用 `open` 读最新 `generation`，`impact` 查引用。外部重算有依赖的量。把需要一起更新的标准表放在同一 `refresh`。若已有这份工程直接按面板名交付的整稿基准，可像下面这样给 `baseline`，否则省略它。
2. 用 `sciplot revise Paper.sciplot --request plan.json --json` 预览。核对 `table_changes`、`changes`、`delta`、`unchanged`、`statistics_pending`、`impact`、`plots` 及 `delivery`。同一份输入只有列序变化或只新增未用列时可以只更新表登记。新文件不会无条件重写未改图。
3. 将返回的 `apply_request` 原样保存为 `apply.json`，沿用原目录和输入，执行 `sciplot revise Paper.sciplot --request apply.json --json`。如果工程、输入或基准摘要已变，重新检查。`delivery` 比较的是自上次交付以来的累积变化，包括待复核的工作表和面板。实际交付再核对外部 Excel。
4. 对待复核表，先独立核对其样品、条件、重复测量和统计依据。确已完成才用新的 generation 以 `"refresh":[{"table":"stats","source":"stats.csv","review":true}]` 再走一次计划和提交。此声明适用于整张表中关联的复核项，不代表人工签名。`review_with` 只在实验关系明确时填写。程序不会从代表曲线反推统计。
5. 颜色、点形、显示名要全稿一起改时，以 `bind` 提交 `{"mode":"plan","expected_generation":"GEN","profiles":[{"sample_id":"B","marker":"diamond","conditions":{"dry":"#285F98"}}]}`，核对后再提交返回的请求。绘图偏好的范围见[明确认可后沿用画法](ordinary-create.md)。

```json
{"mode":"plan","expected_generation":"GEN","refresh":[{"table":"test","source":"corrected.csv"}],"baseline":{"directory":"First","manifest_sha256":"SAVED_DIGEST"}}
```

需要用新数据另起工程时，把下列请求交给 `create`。省略 `panels` 将按原面板名重建整套关联图。也可指定 `"panels":{"New1":"plot:ID1","New2":"plot:ID2"}`，必须包含统计所需的上游。逐表提供新文件，保留样品、条件、物理量、单位和记录格式。每个面板生成新 ID。`recipe_origin` 和 `style_origin` 区分面板来源与明确保存的画法。单图例外、手工范围和旧脚本不会变成默认值。改变上游或统计数值后，仍须复核。

```json
{"project_file":"Next.sciplot","repeat":{"file":"Paper.sciplot","expected_generation":"GEN","tables":{"test":"next-trace.csv","stats":"next-stats.csv"}}}
```

## 按图形用途指定样品配色

样品的 `color` 和 `marker` 保持为通用身份。可以在 `paper.samples` 的每个样品中增加可选的 `appearance`。以下示例让单条件柱、箱体和雷达分别取色。多条件柱、堆叠分量和曲线仍使用原有颜色。雷达图例和多边形共用解析后的颜色与符号。

```json
{"color":"#334455","marker":"circle","appearance":{
  "bar_fill":"#8094AB","box_fill":"#B7CCDF","box_border":"#6F879F",
  "box_point":"#304664","radar_color":"#B34848","radar_marker":"square"
}}
```
