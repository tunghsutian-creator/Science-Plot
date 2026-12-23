# 定向续改

## 绘图反馈

- 单图 intent 预演和保存读顶层 `warnings`。一次多项操作读 `plots[].warnings`，同一图以后一次排版为准。只有重新排版的图才有此字段。按 `plot_id` 和警告的 `semantic_id` 对照单图 `series[].target_id`。检查 `after.axes` 的范围及单位。仅有 `ok=true` 仍可能有警告。
- `geometry_outside_current_domain` 的 `primitive_count` 是与当前视窗完全不相交的图元数。对纯折线，`line_vertices_outside_current_domain` 的 `vertex_count` 另计与视窗相交的连续路径上越界的顶点。两种计数不可相加当作遗漏测量数。没有涵盖所有装饰和局部遮挡。
- 若目标是展示全范围，检查取错的端点，可对相关轴的 minimum 或 maximum 预演 `"auto"`。若明确展示局部，保留范围并说明。不要自行扩轴、修改数据或替用户认可。
- 单图 export 看 `warnings`，整稿交付和复验按图名看 `panel_feedback`。新渲染的面板合并排版与原生输出提示，旧面板复用原回执，未提供的信息无法追补。复验仅核验存档。校验与目视检查都要做。
- 使用自动符号间距时，`marker_counts` 按视图汇总候选符号 eligible、选中符号 painted 及其代表的观测 represented。重合点可共用一个符号。连线与原始数据不受符号间距影响。仅在确实需要时，按下表用 `style.point.every` 设为 1，并查看符号密度。

## 操作

```sh
sciplot plot open Study.sciplot --scope index --json
sciplot plot open Study.sciplot --plot-id PLOT_ID --scope summary --json
sciplot plot open Study.sciplot --figure PLOT_ID --scope full --json
sciplot plot intent Study.sciplot --request plan.json --json
sciplot plot intent Study.sciplot --request apply.json --json
sciplot plot export Study.sciplot --plot-id PLOT_ID --revision REV --output-dir Selected --tiff --json
```

普通草稿可用 `sciplot ai Study.sciplot --stream --json` 原地改图。先 open 获取 ref，再发送下例。省略 out 时核验通过后将 PDF 和可选预览写入 `figures/<工程名>/`，仅更新本工程。工作台管理的 `Paper.sciplot` 必须通过课题提案修改。

```json
{"op":"adjust","ref":"R","edits":{"panel.size":"120x55","panel.reference_lines":[{"axis":"x","value":124.6}],"s1.fill_color":"#ffffff"}}
```

若还要同步换表、修改别的图或更新样品绑定，按[批量返修](transaction.md)一次预演整组改动。

从 open 复制 plot_id、revision、generation 和 target_id。plan.json 例如

```json
{"mode":"plan","plot_id":"PLOT_ID","base_revision":0,"expected_generation":"GENERATION",
 "target_id":"layer:response:0","property":"style.line.width_pt","value":0.85}
```

核对 before、after 后，将返回的 apply_request 对象原样写入 apply.json。保存后用新修订号导出到不存在的目录。省略 --tiff 只导出 PDF。出现冲突时重新打开工程，从当前状态重做计划。

| 目标 | 可选属性 |
| --- | --- |
| view:main | panel.size 可设毫米宽高（如 90x55、89.375x54.75）。container 和 axis_layout 控制边框、背景和轴。reference_lines 传整组，空数组清除 |
| axis:x、axis:y | label、ticks、minimum、maximum。刻度可给递增数组，自动设为 auto |
| guide:legend | visible、location、columns |
| layer:response:0 等 | legend.label、style.line.width_pt、style.line.color、style.line.style、style.point.color、style.point.fill_color、style.band.color、style.band.opacity、style.point.marker、style.point.size_pt、style.point.every、style.bar.color |

阴影带随主线颜色变化，单独设定 style.band.color 后保留指定色。style.band.opacity 范围为 0 到 1。参考线和画幅只影响显示。

同一张图多处修改可用 changes 数组代替单次 target_id、property、value。每个元素含这三个字段。

换处理表单独提交一份计划。给 mode、plot_id、expected_generation 和 prepared 对象。prepared 内写新的 source、列、同一组样品 label 及可选 script。若未附新脚本，旧引用随数据一起退出。只能替换相同量和单位的对应系列。核对数据摘要变化和自动范围后再提交。full 模式提供已保存测量数据及脚本文本。无历史回退。

轴名必须保留工程绑定的物理量和单位。若要把 MPa 换成 GPa，用外部脚本将数值及误差上下界同时除以 1000，提供标明 GPa 的处理表另建图。修改标题不会换算数据。Pa·s 和 Pa s 按同一单位处理，默认印成 Pa s。

图例可改显示名，保留原始样品身份。同组曲线用可区分的名称，例如 E0 G′ 和 E0 G″。不要借用另一系列的原始样品名。若当前工程因标签冲突无法导出，先用 open 核对 sources、列和轴，再一次提交所有冲突标签的修正。
