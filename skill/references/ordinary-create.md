# 建图

```sh
sciplot task create prepared.csv --rule tensile_curve --x strain --y stress --x-unit '%' --y-unit MPa --label A --script prepare.py --project-file Study.sciplot --json
sciplot task create dsc.xlsx --sheet Heating --rule dsc_curve --x Temperature --y 'Heat flow' --append-to Study.sciplot --expected-generation GENERATION --json
sciplot task create --request suite.json --json
```

从最近一次 open 取得 GENERATION。处理表必须是矩形，有明确表头。支持 UTF-8 CSV、制表符文本、XLS、XLSX。列用名称或从零开始的 column:0 等位置。表头单位可写在括号内，也可紧跟一行单位或用 x_unit、y_unit。名称有歧义时明确给列位置。只在有样品元数据时用 sample_row，行号从零开始。图种有多个候选量且列名不能确定量时，create 和 ai draw 都需要 x_quantity、y_quantity 或明确的物理量选择器。斜杠表头可用 `Time / min`、`Potential / V`。并排曲线只略过本系列所选列全部为空的尾行，中间空格或单边缺值会报错。严禁把未经处理的列改名冒充计算结果。

以下是同一工程的拉伸套图输入。脚本和文件路径按实际情况填写。上下界是各自的绝对值。

```json
{
  "project_file": "Study.sciplot",
  "script": "prepare.py",
  "figures": [
    {"rule_id":"tensile_curve","source":"curve.csv","x":"strain","y":"stress"},
    {"rule_id":"tensile_strength","source":"summary.csv","x":"sample","y":"strength","low":"lower","high":"upper"},
    {"rule_id":"elongation","source":"summary.csv","x":"sample","y":"elongation"}
  ]
}
```

多系列通过 series 逐项给 source、列和 label，可继承外层的共同项。TTS 的处理表含外部脚本已经移位的角频率。各响应量分别出图，共用已经移位的横坐标。

```json
{"project_file":"TTS.sciplot","figures":[
  {"name":"Fig1a","rule_id":"rheology_tts","source":"master.csv","x":"reduced_frequency","y":"G′"},
  {"name":"Fig1b","rule_id":"rheology_tts","source":"master.csv","x":"reduced_frequency","y":"G″"}
]}
```

冲击箱线图使用 impact_metric，传入每个样品的实测点，另给 boxes 对象，键为样品名，值是含 whisker_low、q1、median、q3、whisker_high、mean 的外部统计结果。只有柱状汇总表时明确 marks 为 bar。热图使用 heatmap 并指定 x、y、z，每个规则网格位置恰好一行。FTIR 多系列默认堆叠。叠谱在左右两侧选择行内标签位置，`legend=true` 改用图例。普通 DSC 和偏移 DSC 均可用 `endotherm` 指定 up 或 down。偏移 DSC 的公开导出须同时保留未平移、未变号的实测热流。独立曲线和多视图绑定用 `raw_y` 指定同表的 `Heat flow (W/g)` 列，`y` 仍指定显示列。关联长表用 `Offset heat flow (W/g)` 与 `Heat flow (W/g)` 两列。程序核对单位、行对应关系及恒定平移或反号关系。只有显示值时不能恢复零点与符号，须回到原扫描，切勿猜测偏移量。稳态剪切黏度选 `steady_shear_viscosity`，剪切速率和黏度均为对数轴。

## 画幅、区间和参考线

`panel_size` 或 `--panel-size` 固定宽高，单位 mm。允许正数和小数，每边最多 1000 mm，最终须通过物理布局和原生审查。可用 `90x55`、`150x55` 或 JSON 对象 `{"width_mm":89.375,"height_mm":54.75}`。省略时默认高 55，按图种及 min_width_mm 从 60 到 180 每 30 mm 选择足够宽的档位。两项不要同时给。固定画幅不会自动升宽。图例或类别名放不下时可用 panel.size 升宽。

```json
{"project_file":"Thermal.sciplot","rule_id":"dsc_curve","source":"dsc.csv","x":"Temperature","y":"Heat flow","low":"Lower","high":"Upper","panel_size":"120x55","interval_style":"band","reference_lines":[{"axis":"x","value":124.6}]}
```

- 先在外部计算均值及绝对上下界，如均值 ± 样本标准差，再绑定 low 和 high。interval_style 或 --interval-style 取 auto、band、errorbar。auto 按每条连续曲线的有效点数选择，达到 20 点用半透明带，少于 20 点用误差棒。柱图和纯散点使用误差棒。误差带默认与线同色，不透明度 0.20，无边框。
- reference_lines 是完整列表，命令行用 --reference-lines 传 JSON。axis 为 x 时竖直，为 y 时水平，value 使用对应轴的数据单位。默认 line_style 为 dashed、line_color 为 #666666、line_width_pt 为 0.6。
- 实测值和外部拟合值放在 series 的不同条目内，填写同一个 sample_id。拟合条目写 `"series_role":"fit"`，只画线。保存后用 `s1.fill_color` 设白底空心符号。

一组新图一次性写入。不要为每张图制造不同的任务目录。保存后核对报告。不确定的实验含义向用户澄清。

## 明确认可后沿用画法

先用 `sciplot plot open Study.sciplot --scope summary --json` 核对图、版本和实际样式。只在用户明确要以后沿用时操作。以下是点线图只记点径的示例。把当前 generation 和 plot_id 填入 plan.json。

```json
{"mode":"plan","expected_generation":"GENERATION","plot_id":"PLOT_ID","fields":["marker_size_pt"]}
```

执行 `sciplot plot remember Study.sciplot --request plan.json --json`。核对 previous、saved、scope，确认与用户授权一致后，把返回的 apply_request 原样保存为 apply.json，再执行 `sciplot plot remember Study.sciplot --request apply.json --json`。不要自行扩大字段或替用户确认。撤销时在 plan 里加 `"reset":true`，同样先核对再提交。

- 作用范围由具体图种、横轴物理量、纵轴物理量集合和绘制方式共同确定。曲线可记 line_width_pt，点线图还可记 marker_size_pt。多系列取值不一致时不能推广。柱图可记 bar_panel_fraction，按绘图区宽度占比和类别间距上限重新计算。分图保存请求比例 panel_fraction。检查时看 rendered_width_mm 和限宽原因 width_limit，勿把声明值 width_data 当作毫米数。保存偏好时只读取声明的比例，避免从已限宽的图元反推。
- 在同一工程追加图会自动沿用。单张图可以显式指定 line_width_pt、marker_size_pt 或 bar_panel_fraction 覆盖对应字段。min_width_mm 只给本图设置最小画幅，程序按自动宽度步长选择。普通手调端点、步长、颜色和标签不随偏好迁移。箱线、热图和普通 XY 不支持保存偏好。
- 新建工程时可给 create 加 `--style-from Study.sciplot` 或在请求顶层指定 style_from。只复制已保存的偏好，不复制原数据、图或脚本。两个工程随后独立。用 2.0 修改的工程继续在 2.0 中操作。
- open 的 preferences 是今后生效的默认值。style_origin 记录建图时实际沿用的字段、源工程、源图和修订号。之后的单图编辑以当前 series 的样式为准。重开和导出已有图不会重新套用偏好。

## 留白与明确的物理区间

只在用户明确给出比例时设置。普通曲线、点线图和散点图可用 x_padding 或 y_padding，例如 `"x_padding":[0.08,0.12]`。两个数分别按数据低端和高端计算，表示跨度的比例。线性轴用数据跨度，对数轴用 log10 跨度。未指定时保留原自动策略。无跨度时沿用退化数据的兜底规则。带零基线或固定端点的轴不能直接推广留白。禁止从单图显示的数值反推通用边界。

改已有图时用 plot intent，target_id 为 axis:x 或 axis:y，property 为 padding，value 给两个比例或 auto。用 plot remember 的 fields 指明 x_padding 或 y_padding 才能推广到同种变换的同类轴。单图在建图请求中显式给 auto，可跳过对应已保存的留白。

仅度数相位角的线性纵轴可以显式指定 phase_range_deg，值为用户给出的递增区间。也可用同名 intent 属性以及 remember 字段。数据或误差界越界会拒绝，不得静默裁切。用 auto 解除。此区间与 y_padding 二选一。所有数字仅用于说明输入方式。

### 容器和轴

`container.background` 可选 `canvas` 或 `transparent`。`frame_sides` 用 bottom、left、top、right 的布尔值指定画哪条边，其余沿用样式。普通图和组合图都可指定 `axis_layout`，单独控制 visible、ticks_visible、minor_ticks_visible、tick_labels_visible、label_visible。标题按空格分行，拼回时须与带单位的轴名完全一致。例如

```json
{"container":{"background":"transparent","frame_sides":{"right":true}},"axis_layout":{"y":{"label_lines":["Tensile strength","(MPa)"]},"x":{"ticks_visible":false,"tick_labels_visible":false}}}
```

查看 `preflight.color_review` 中的颜色来源、`low_errorbar_contrast` 与 `local_errorbar_reversal`。显式指定误差棒颜色后保留原色并报告低对比度。
