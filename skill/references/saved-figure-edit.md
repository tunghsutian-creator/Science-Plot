# 定向续改

```sh
sciplot plot open Study.sciplot --scope summary --json
sciplot plot open Study.sciplot --figure PLOT_ID --scope full --json
sciplot plot intent Study.sciplot --request plan.json --json
sciplot plot intent Study.sciplot --request apply.json --json
sciplot plot export Study.sciplot --plot-id PLOT_ID --revision REV --output-dir Selected --tiff --json
```

从 open 复制 plot_id、revision、generation 和 target_id。plan.json 例如

```json
{"mode":"plan","plot_id":"PLOT_ID","base_revision":0,"expected_generation":"GENERATION",
 "target_id":"layer:response:0","property":"style.line.width_pt","value":0.85}
```

核对 before、after 后，将返回的 apply_request 对象原样写入 apply.json。保存后用新修订号导出到不存在的目录。省略 --tiff 只导出 PDF。出现冲突时重新打开工程，从当前状态重做计划。

| 目标 | 可选属性 |
| --- | --- |
| axis:x、axis:y | label、ticks、minimum、maximum。刻度可给递增数组，自动设为 auto |
| guide:legend | visible、location、columns |
| layer:response:0 等 | legend.label、style.line.width_pt、style.line.color、style.line.style、style.point.color、style.point.marker、style.point.size_pt、style.point.every、style.bar.color |

同一张图多处修改可用 changes 数组代替单次 target_id、property、value。每个元素含这三个字段。

换处理表单独提交一份计划。给 mode、plot_id、expected_generation 和 prepared 对象。prepared 内写新的 source、列、同一组样品 label 及可选 script。若未附新脚本，旧引用随数据一起退出。只能替换相同量和单位的对应系列。核对数据摘要变化和自动范围后再提交。full 模式提供已保存测量数据及脚本文本。无历史回退。

轴名必须保留工程绑定的物理量和单位。若要把 MPa 换成 GPa，用外部脚本将数值及误差上下界同时除以 1000，提供标明 GPa 的处理表另建图。修改标题不会换算数据。Pa·s 和 Pa s 按同一单位处理，默认印成 Pa s。

图例可改显示名，保留原始样品身份。同组曲线用可区分的名称，例如 E0 G′ 和 E0 G″。不要借用另一系列的原始样品名。若旧工程因标签冲突无法导出，先用 open 核对 sources、列和轴，再一次提交所有冲突标签的修正。
