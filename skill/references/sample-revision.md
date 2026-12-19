# 独立图按样品返修

若 samples 或 impact 返回 link，此图由[关联表](linked-paper.md)管理。请使用 refresh，勿给单条曲线另换来源。以下 updates 和 bindings 适用于未关联的原有图。

创建时把样品 ID 和图例显示名分开。例如同图两条曲线可用以下系列声明。

```json
{"series":[{"sample_id":"E0","label":"Control","y":"Ref"},{"sample_id":"E2","label":"Blend","y":"Blend"}]}
```

分类图可在建图时给出完整的 `"category_ids":{"A":"E0","B":"E2"}`，同表的不同类别需不同 ID。同一样品的多个物理量可共享 ID，图例仍需能区分。修改图例不改变 ID。先运行下列查询。

```sh
sciplot plot samples Paper.sciplot --json
sciplot plot impact Paper.sciplot --sample-id E2 --json
```

逐项核对 matches。sample_id 为显式身份，original_name 是缺少 ID 时按创建时名称得到的候选，category 是分类表里的类别名。匹配区分大小写，只在此文件内进行。不要按显示名、文件名、相似拼写推断关联。核对源表和实验记录，程序不能证明一列没有样品标识的数字来自 E2。热图可以查身份和交付，更新仍按整张表处理。also_named 是同名异 ID 的提醒。needs_binding 表示存在重名且缺少明确身份，先核实再绑定。

已有工程可用下列 bind.json 补 ID，曲线省略 category。绑定保留图例、列名和测量值。替换占位符后运行 `sciplot plot bind Paper.sciplot --request bind.json --json`，核对 changes 后将返回的 apply_request 原样写入另一个请求文件，再以同一命令提交该文件。随后重新查 impact。

```json
{"mode":"plan","expected_generation":"GENERATION","bindings":[
  {"plot_id":"CURVE_ID","dataset_id":"source:1","sample_id":"E2"},
  {"plot_id":"BOX_ID","dataset_id":"source:0","category":"B","sample_id":"E2"}
]}
```

从查询结果抄取 generation、plot_id、dataset_id。以下请求对曲线只提供一条处理好的系列，对柱图给出完整处理表，保留顺序、非目标样品和所有误差上下界。箱线图给完整重复测量表，只在 prepared.box 提供目标类别的外部统计量，例如 `{"whisker_low":5,"q1":6.25,"median":7,"q3":7.75,"whisker_high":9,"mean":7}`。程序检查结构与范围，统计方法和计算结果由外部确认。每个目标独立指明数据列、单位和必要的 sheet。外部脚本用 prepared.script 随表附入，不会执行。省略时新数据不再引用旧脚本。

```json
{
  "mode":"plan","sample_id":"E2","expected_generation":"GENERATION",
  "updates":[
    {"plot_id":"CURVE_ID","dataset_id":"source:1",
     "prepared":{"source":"E2.csv","x":"Strain","y":"Blend","x_unit":"%","y_unit":"MPa"}},
    {"plot_id":"BAR_ID","dataset_id":"source:0",
     "prepared":{"source":"summary.csv","x":"Sample","y":"Strength","low":"Low","high":"High"}}
  ]
}
```

```sh
sciplot plot revise Paper.sciplot --request plan.json --json
sciplot plot revise Paper.sciplot --request apply.json --json
sciplot plot export Paper.sciplot --plot-id CURVE_ID --expected-generation NEW_GENERATION --output-dir Curve --with-data --tiff --json
```

核对 changes 的来源、样本数、范围、柱值，plots 的坐标范围与警告，以及 not_selected 中未选的关联图。把响应中的 apply_request 原样保存为 apply.json，再执行第二条命令。保持目录与文件不变。任一输入或工程变化就重新查询和计划。一次提交只写一个工程，不保留撤销历史。

每张目标图使用新 generation 和各自的新目录。figure.data.json 包含本次绘图所用的数列、单位、类别、来源、图例和输出文件摘要。分类编码按 categories 从 1 起对应。随图数据含样品名和源文件名，分享前审查。原始仪器文件和脚本正文不会随图导出。

## 成组交付

以下命令用返回的最新 generation 和独立保存的 manifest_sha256 替换占位符。按工程固定顺序编号，局部交付保留编号，PDF 和 TIFF 带编号与图名，也可把全部 --plot-id 参数换成 --all。核对 related_not_selected 中未交付的相关图。

```sh
sciplot plot deliver Paper.sciplot --expected-generation NEW_GENERATION --plot-id CURVE_ID --plot-id BAR_ID --output-dir Round2 --tiff --json
sciplot plot verify Paper.sciplot --delivery Round2 --manifest-sha256 DIGEST --json
```

目标目录须不存在。每个子目录含 PDF、可选 TIFF、figure.data.json 和 values.csv。CSV 保留分类编码和显示值，为避免表格软件执行公式，部分文字前加单引号。精确文字与箱线摘要以 JSON 为准。核对导出预览和文件名中的隐私信息后再分享。

verify 从当前工程重建入图数据并检查文件摘要、图修订和清单。仅未交付图变化时，project_generation_changed 可为 true 且验证仍通过。清单摘要要存放在交付目录外。未提供独立摘要时只能检查内部一致性。此检查不提供数字签名，也不复算外部科学结果。
