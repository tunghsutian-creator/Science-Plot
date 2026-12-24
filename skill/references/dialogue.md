# AI 从处理表出图

直接用 `sciplot ai - --request - --json`，从标准输入传一条请求。把第一个 `-` 换成已有工程或已核验的交付目录，就会读取其中匹配的绘图偏好。也可用 style_from 指定偏好来源。路径相对当前目录。draw、try、refine 和 view 需要新的 out 目录。普通工程的 adjust、commit 默认原地保存。

已确认物理量时直接 draw。按[建图说明](ordinary-create.md)传 figures，可带 paper、script。横纵轴有标准名称时省略 x_label、y_label。批量用同一条请求。

```json
{"op":"draw","figures":[{"name":"F","rule_id":"rheology_frequency_sweep","source":"sweep.csv","x":0,"y":3}],"out":"figure"}
```

已知表头可用 guide 查询图种、图元、标准轴与尺度。只有确定测量意图后才用 template。已有处理表时直接用 plan 核对列、轴和偏好。单表单系列可省略 rule_id，由程序核对表头和单位。恰有两列默认顺序为 x、y，宽表要显式指定。只在唯一匹配时返回 rule_from=headers 和计划编号。核对实验类型后再按编号 draw。多个实验都符合时补充 rule_id，禁止猜测。guide 只查询规则。plan 在隔离进程回读临时原生文档，返回原生文字与视图净距测量，不发布工程或图件。多视图的定位与测量字段见[独立绘图](standalone.md#核验布局)。

```jsonl
{"op":"guide","x":"Frequency / Hz","y":"G″ / kPa"}
{"op":"plan","figures":[{"source":"run.csv","x":0,"y":1}]}
{"op":"draw","plan":"P","out":"result"}
```

连续交互用 `sciplot ai - --stream --json`，每行一问一答。plan 返回 ready 为真时，P 换成原样返回的短编号。单次命令则随 draw 一起重发原 figures 等输入及 plan。更改列、表、脚本或偏好后要重新核对。短编号仅在本会话有效。

- 先查 ok。plan 还要查 ready，失败时集中处理 issues。panel、binding 从 1 起算，列号和数据点从 0 起算。select_column 要按实验意图选列，quantity_assumed 要补物理量。不可根据数值猜测，禁止静默换算。applied 列实际继承的偏好，explicit 列本次指定的偏好，ignored 说明未应用的字段。unit_default 表示采用图种默认单位，需核对来源。
- draw 同样先检查输入，每图只交付一张编号 PDF 和共享的 Paper.sciplot。仅当未指定 panel_size 且原生绘制器漏画横轴类别名，允许按同高度下一档画幅加宽一次，核验通过才保留并返回 repair。失败时整批不交付。成功也要看 warnings 与实际 PDF。单图用顶层 ref，多图用各自 figures 内的 ref。整篇论文交付仍用 manuscript 和 verify。

- 逐图查看 `plan` 与 `draw` 的 `figures[].soft_warnings`。`nonstandard_canvas` 表示指定宽度超过 180 mm 或高度超过 110 mm。`small_type_ratio` 表示契约标称字号换算成毫米后低于画布高度的 2%。优先考虑 `suggested_sizes_mm`，先调整布局，必要的定制尺寸可保留。
- `off_palette_color` 给出图层、通道、实际颜色、`source` 与当前色卡。优先沿用 `palette.colors`（默认 `control_first_bright`）。`polygon_fill_opacity` 提示偏离主题默认填充不透明度（默认 0.34，上限 0.45）。`low_print_dpi` 表示光栅有效印刷分辨率不足 300 dpi，优先换高分辨率原件。软提示不影响 `ready`，不能取代数据、净距或导出核验。

## 在首次出图时查看指定位置

在需要复核的 figure 内加 watch，按值或序号精确指定。observed.samples 返回选中行的 [序号,x,y]，另有上下界或 z 时返回 channels。observed.points 和 observed.marks 报告实际绘制。给 preview 传 {} 可查看全页，或用 box 指定 watch、s1.errorbar 等图元、x、y、legend 或毫米矩形，width 默认 480 像素。PNG 取自这次交付的 PDF。没有可见区域时查 preview_issue，保留已有裁切信息。省略两个字段即可只出 PDF 和工程。

```jsonl
{"op":"draw","figures":[{"name":"Loss","source":"sweep.csv","rule_id":"rheology_frequency_sweep","x":0,"y":3,"watch":{"s1":[{"i":2}]},"preview":{"box":"watch"}}],"out":"initial"}
{"op":"adjust","ref":"R","edits":{"s1.every":1},"watch":{"s1":[{"i":2}]},"preview":{"box":"watch"}}
```

第二行只在确认要逐点绘制时发送。把 R 换为第一行返回的 ref。adjust 的观察结果仍在回复顶层。失败时先处理同一次回复中 issues 的各项 field，有 expected 时可核对已绑定的标题。依赖组合结果的错误需在修正输入后复核。

## 已有工程的局部返修

论文工作台中的分图请按[课题协议](study.md)先读 brief，再用 propose 提交修改。

运行 `sciplot ai 工程 --request - --json` 或 `sciplot ai 工程 --stream --json`。连续交互省略 dir，直接用本会话的 ref、proof。从 `-` 启动的流会话在 draw 或 create 后自动打开生成的工程。create 可传 project_file 指定新工程路径。

已确认的显示调整合并用一条 adjust。先 open 获取 ref，或直接用 draw 返回的 ref。可用 get 查值。省略 out 时 adjust 和 commit 都在校验后原子替换 .sciplot 草稿和同级 figures 下对应图名的 PDF。返回 project、pdf 路径和新 ref。核对 warnings 和 PDF。显式传新 out 时保存完整副本，返回的文件名相对 out。已交付的目录请用新 out 保留原件。发生版本冲突先重开，不盲目重试。

`panel.size` 指定毫米宽高，如 90x55、89.375x54.75。`panel.container` 和 `panel.axis_layout` 支持容器与轴设置。用 `panel.reference_lines` 整组替换辅助线，`[]` 清除。s1.fill_color 控制点填充，s1.band 和 s1.band_opacity 控制已有阴影带的颜色与不透明度。

```json
{"op":"adjust","ref":"R","edits":{"panel.size":"60x110","panel.reference_lines":[{"axis":"y","value":1}],"s1.fill_color":"#ffffff"}}
```

```jsonl
{"op":"open","panel":"S7c"}
{"op":"get","ref":"R","fields":["s1.every","s1.size"],"watch":{"s1":[10,15.8]}}
{"op":"adjust","ref":"R","edits":{"*.every":1,"*.size":1.45},"watch":{"s1":[10,15.8]}}
```

如需单独查看局部再决定是否保存，仍可显式试画。

```jsonl
{"op":"try","ref":"R","out":"t1","watch":{"s1":[10,15.8]},"variants":{"A":{"*.size":1.45}}}
{"op":"view","dir":"t1","proof":"P","pick":["A"],"box":"watch","width":480,"out":"zoom"}
{"op":"commit","dir":"t1","proof":"P","pick":"A"}
```

## 仅按需查阅

- open 按唯一图名或 plot_id 定位。用 {"op":"open","ref":"R"} 查当前引用的图，同时给 panel 可在 R 所属的工程快照中定位另一张图。修改后沿用新 ref。同一流会话内，其他面板的引用同步前进到最新工程。单次命令的旧 ref 在工程更新后失效。axes 给出标签、尺度和当前范围，layers 给出系列名、点数和图元类型。s1 等短名只随该 ref 使用。
- get 查询同名属性。x、y 可用 min、max、ticks、label、padding，适用时用 y.phase_range_deg。legend 用 visible、columns、location。s1 或 * 指定一条或全部系列。size 和 width 分别为符号尺寸和线宽，单位 pt。every 为步长或 "auto"。marker、dash、line、point、bar、label 分别指定符号、线型、线色、点色、柱色和图例名。依图元支持范围为准。解除范围限制后再改端点，按请求顺序执行。
- watch 最多 24 点。按唯一 x 精确选择，重复 x 用 {"i":3} 选从 0 起的序号。get 返回 [序号,x,y]。try 每轮最多 6 个备选，{} 保持起点。错误只淘汰该项，全部失败时不会创建目录。refine 继承所选修改和关注点，可另给 watch。保留裁切警告并核对用户意图。
- points 与请求顺序一致。drawn 表示实际绘制了符号，shared 共用符号，thinned 被抽稀，clipped 中心越界，unknown 无可靠证据。symbols 为该面板可核实的符号总数。min_gap_bound_mm 是关注符号与其他符号的最小外接圆间距估计，负值提示可能重叠。
- marks 按系列和图元给结果。visible 表示在原生回放中去掉目标会改变局部像素，indistinct 表示单画有痕迹、合成后无差异，empty 表示局部未测到痕迹。partial 为部分越界，后缀标明其他测量结果。edge 为顶点越界但连线在边界仍有贡献。missing 表示缺少可画数据。普通点线结果会略去重复项。回放按区域判断，无法证明单独一行的贡献或人眼可辨程度。
- 当 watch 取 {"s7":[7]} 时，get 的 channels 附带误差上下界或 z。用 `"target":"s7.errorbar"` 在 detail 只查这一组，用 `"box":"s7.errorbar"` 在 view 放大。支持 line、point、bar、errorbar、band、boxplot、scalar_grid。箱体按类别，区间带按该行截面。样式字段 cap、error_width、error_color、bar_border、bar_opacity 分别控制误差帽宽、线宽、线色、柱边宽度和填充不透明度，宽度均为 pt。
- view 可省略 box 看全页，或用 [左,上,宽,高] 毫米。watch 取已测得中心附近，x、y、legend 取实际文字区域附近。用 {"op":"detail","dir":"t2","proof":"Q","pick":"C"} 查单项详情和布局。text_mm 是文字外框，不包含符号。
- 只采用本机生成且已核对的回执。工程、路径、构建或凭据变化时重开试画。短摘要用于防误用，不能认证外部文件。proof.json 含选中数据，留作内部核对。
