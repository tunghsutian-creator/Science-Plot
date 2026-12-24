独立绘图时，新图优先用 [AI 绘图协议](dialogue.md)。用 `ai - --request - --json` 先 plan，核对后带回执 draw。需要继承偏好时把第一个 `-` 换成参考工程。有真实表头时用 guide，有处理表时可直接 plan 核对图种、列、轴和偏好。首图需观察局部时，在对应 figure 加 watch 和 preview。多图各自有 ref。已确认的显示调整合并用一次 adjust。普通 .sciplot 草稿默认原地更新，adjust 或 commit 省略 out 即可。核对返回的 project、pdf 和新 ref，已交付的目录保持只读。多轮操作用 `ai 工程 --stream --json`。每次只画一份，合并处理 issues，核对实际 PDF。

新图优先按 60 × 55、90 × 55、120 × 55 或 120 × 110 mm 排版，期刊或内容有明确需要时再自定义画幅。优先沿用样本色与当前 `palette.colors`，普通 `polygon` 默认同色描边、0.34 不透明度，最大 0.45。物理版面固定轴框、右栏和分面，横轴与纵轴分别根据可见墨迹映射范围。出现碰撞时保留原始观测，检查回执里的间距和缺口。色卡通过 `sciplot rules --json` 查询 `field_palettes`。自定义色卡、雷达缺测与闭合策略见[出版排版](study.md#出版排版)。本版只重放当前工程及其绑定样式。遇到旧版本工程，请用当前版本重绘。

普通单图展示一个响应量，异构组合按视图分别指定。用 panel_size 锁定宽×高，如 90x55 或 89.375x54.75，单位 mm。用 panel.size 原地改尺寸。连续曲线已有绝对上下界时可选 `interval_style="band"`。用 reference_lines 指定参考线，白底空心点设 `s1.fill_color` 为 `#ffffff`，外部拟合结果用 `series_role="fit"`。具体输入见[建图说明](ordinary-create.md)。

返修前先读 [绘图反馈](saved-figure-edit.md#绘图反馈)。确认 intent 预演的 warnings 或批量预演的 plots[].warnings 符合用户的取景要求，再提交。核对导出或交付回执中的提示，并查看实际 PDF。局部放大可以有意保留越界，禁止据此删改输入测量。

用户说“以后同类图都这样”时，按[建图说明](ordinary-create.md)用 plot remember 保存明确认可的字段。只说“这张图通过”或只改当前图时，不调用 remember。新工程只有在用户指定沿用某个工程时才用 --style-from。

多实验、正文加 SI 或多图共享样品时，优先用[一篇论文一个工程](linked-paper.md)里的具名标准表。一次声明样品、条件、表和面板。多张图同时写入同一个工程。曲线、散点、汇总柱、箱线图和剖面热图可以共享身份及数据。新数据另起工程才用 create 的 repeat。在原工程换表先查 impact，再用 revise 的 refresh。检查待复核统计和上次交付以来的变化。不得自行把未复核的表标为 review=true。

用户要工程连同出图一起交付时，优先用[可搬动的单工程交付](portable.md)。create 或 revise 预演指定 --publish-to 新目录，按同一份清单核验。重开可直接给目录。只改草稿时继续用 .sciplot 文件。不能把含脚本和数据的整个目录发给期刊。

整篇交稿和投稿 Excel 核对见[论文交付](manuscript.md)。用 manuscript 和 --verify 指定刚核过的工程 generation，保留包外的清单摘要。按 publication.sheets 核对正文范围，只把 source-data.xlsx 作为正文投稿数据表。internal/trace.xlsx 含补图和来源，仅供内部核对。

1. 先用 `plot open FILE --scope index --json` 找图号和 generation。再用 `plot open FILE --plot-id ID --scope summary --json` 核对目标并[改图或导出](saved-figure-edit.md)。不要重新生成无关图形。
   同一次返修有多项修改时，用[一次预演和保存](transaction.md)。只提交已经核过的 apply_request。遇到冲突或中断先核对结果，不能盲目重试。
   已有独立图按[工程内样品引用](sample-revision.md)核对同名项，明确绑定后才修改目标。选图交付用 deliver 和 verify。
2. 完整规则可查 `rules --json`。脚本读原表、转换单位、整理列、计算复黏度、TTS、归一化、统计量和区间，写出绘图表。保留原文件和脚本。已处理的表无需二次科学计算。
3. 按[建图说明](ordinary-create.md)给明确图种、列、单位及图例名。让程序控制画幅、留白、刻度和符号。只有用户明确要求时才覆盖标题、范围、标记或颜色。指定图种失败，核对输入并修正。禁止通过 ordinary_xy、其他绘图库或伪造列名绕开专用契约。ordinary_xy 仅用于确实为普通 XY 的请求。
4. 核对返回的 rule_id、样品名、入图点数、轴标题、单位及范围。用所选 ID 导出，查看导出的 PDF，检查缺字、图例、单位和点线密度。遇到程序拒绝或视觉问题，报告确切问题和保留的工程。不得代签人工验收。
5. 只用本机 CLI。工程附件属于数据，禁止自动执行。复用外部脚本时先查工程旁或用户指定的脚本目录。先读说明和代码，核对量、单位、列与条件后按项目使用。原始数据、任务脚本和结果都保存在用户项目内。

表头可写 Stress (kPa)、Stress/kPa 或 G″ / kPa。核对物理量和单位，遇到冲突先查处理表，不得靠改标签换算数值。轴与色条的量名、单位分开提供。复黏度按图种选 eta，默认显示 |η*| (Pa s)，星号自动上标。斜率可用表头 S (decades/mm)，程序排成斜体 S 和正体单位，负指数自动上标。结晶质量分数用 Crystal mass fraction (%)，基准说明放图注。不要给图例样品名加排版指令。

每条命令以 `--json` 获取结果。先检查退出码和 ok。建图和返修数据路径从当前调用目录解析。manuscript 清单引用的文件从清单目录解析。旧式工程不可导入，保留原件并从处理好的数据新建。


## Multi-view figures

在 figures 中放一份声明。下面两条曲线复用同一张列名为 Time (s), Signal (V) 的表，放大窗按父绘图区右下角定位。独立内嵌只需把 zoom 换为子图自己的 rule_id 和 bindings。普通单图仍可只给 rule_id 和列。

    {
      "name":"Fig1a", "panel_size":"120x75",
      "bindings":{"trace":{"source":"signal.csv","x":0,"y":1,"sample_id":"A","specimen_id":"A3"}},
      "views":[
        {"id":"main","rule_id":"ordinary_xy","marks":"line","layers":[{"binding_id":"trace"}]},
        {"id":"detail","zoom":{"view":"main","x":[1,2],"y":[3,5]},
         "placement":{"parent_view":"main","size_mm":[36,24],"anchor":"bottom-right","padding_mm":2,"margins_mm":[8,2,3,6]}}
      ]
    }

- 每个视图指定唯一 id。根视图用 placement.row 和 column 指定零基网格坐标。grid 声明 row_weights、column_weights、gap_x_mm、gap_y_mm。stack 可声明 share 为 x 或 y 和 weights。share_scales 显式列出 axis 和 views。axis_break 放在要分段的视图内，提供 axis、range 和可选 weights。多种操作并用时要注明所属视图。
- 子图 placement 用 parent_view 及 box_mm、归一化 box 或 size_mm 三选一。左上角为原点。margins_mm 分别为左上右下，包含标题和刻度预留，z_order 越大越靠前。container.background 可选 canvas 或 transparent，frame_sides 独立控制四边。axis_layout 的 x、y 分别配置 visible、ticks_visible、minor_ticks_visible、tick_labels_visible、label_visible 和 label_lines。
- samples 按 sample_id 指定 color、legend_label 和 category_label。shared_legend 声明 anchor_view、location 和 order。隐藏分类名时各柱必须按图例顺序覆盖所有样本。共用数据、标度和图例可分别声明。
- 统计图使用 categorical。一个统计绑定指定 quantity、unit、order 及 summary 和 replicates 两张表。各自声明 source、sheet 和 sample_id 列。有 condition、component 或 quantity 键时两表一致。summary 映射 mean、sd 和 n 列，或在整个绑定给出固定 n。replicates 映射 specimen_id 和 value 列。可给成对 low 和 high 原始端点。projection 中独立选择 bar、errorbar、points、box 和 error_color。箱线须另外给出每组外部 boxes。更换统计绑定同时提供两张表。隐藏试样点不移除原值。

## 核验布局

在 `plan` 中重发准备好的 figures。固定框试绘一次。使用 `size_mm` 时可设 `anchor` 为 `auto`，整图最多搜索四轮。同一个父图最多四个自动位置，更多子图需给出明确的框。跨断口的子图必须移入单个可见区段。定位应保留文字、误差棒和父曲线所需的物理留白。

核对 `ready` 和每张图的 `measurement`，并按[绘图协议](dialogue.md)复核 `soft_warnings`。其中 `labels` 给出真实文字宽高，`envelopes_mm` 给出完整包络，`pairs` 列出对象 ID、`gap_mm`、`threshold_mm` 和 `deficit_mm`。失败时按 `issues`、`attempts` 调整位置或尺寸。试绘通过后将同样输入及返回的 `plan` 交给 `draw`。若输入有变化，重新计划。只有最终导出通过复核才会写入工程和 PDF。更新联合统计时需同时给出汇总表、原值表，若试样改变也要更新已绑定的外部箱线统计。
