---
name: sciplot-materials-analysis
description: Use the local SciPlot CLI to draw and revise scientific figures, query local study records and archive task results.
---

# SciPlot 本机绘图与课题交接

请使用本技能旁的 `scripts/sciplot`。先用 `doctor --json` 核对版本、加载路径和 ready 状态。外部 AI 负责理解数据、选择具体图种和编写可复跑的处理脚本。SciPlot 不调用模型。

已有课题目录时先看 AGENTS.md。用户刚放入文件时先查 inbox，核实 hint，按来源登记。用 board 查课题待办与期刊，实际完成后再勾选。续做用 resume，新任务按主题读 handoff。产出前 begin，只写返回的工作目录。答复前 finish 自动归档，带进展、下一步和决策变更。确认与撤销须有研究者明确依据，未决事项保留 open。建索引、查试样、按图追溯、归档本次成果见[课题交接](references/study.md)。一般绘图无需建索引。

一篇论文一个课题。整理图表先用 paper 按编号查提纲和分图排布，重画已有图先查 trace 核对分图来源、覆盖和单位，按需用 plot_data 找登记表。更换资料前用 impact 查影响，整图共用的资料需单独核对。已保存的调整会同步到打开的画布。在 [Codex 画布](references/study.md#codex-画布) 用 sciplot_propose_redraw 重绘单个分图，先查 trace 看 kind。curve 可切换曲线与标记，scatter 只画散点，分组统计用实测点或均值和样本 SD。用 sciplot_propose_layout 预览排布，整行列等距只传 gapPercent，居中缩放只传 scalePercent，其他调整先用 sciplot_context 查选区，用户自行采纳。手动留言用 discuss 查询并回复，仅提议选中分图的位置，等待用户采纳。直接受托移动分图用 compact 读取和 moves 局部更新。拼图查看和调整用 [canvas](references/study.md#拼图画布)。只用对应组别的当前有效表，查不到再核对来源。新增或更换绘图表，按[绘图数据](references/study.md#绘图数据)登记。

新图优先用 [AI 绘图协议](references/dialogue.md)。明确输入时用 `ai - --request - --json` 直接 draw。需要继承偏好时把第一个 `-` 换成参考工程。有真实表头时用 guide，有处理表时可直接 plan 核对图种、列、轴和偏好。首图需观察局部时，在对应 figure 加 watch 和 preview。多图各自有 ref。已确认的显示调整合并用一次 adjust。普通 .sciplot 草稿默认原地更新，adjust 或 commit 省略 out 即可。核对返回的 project、pdf 和新 ref，已交付的目录保持只读。多轮操作用 `ai 工程 --stream --json`。每次只画一份，合并处理 issues，核对实际 PDF。

每张图展示一个响应量。用 panel_size 锁定 60x55、120x55、180x55、60x110、120x110 或 180x110，单位 mm。用 panel.size 原地改尺寸。连续曲线已有绝对上下界时可选 `interval_style="band"`。用 reference_lines 指定参考线，白底空心点设 `s1.fill_color` 为 `#ffffff`，外部拟合结果用 `series_role="fit"`。具体输入见[建图说明](references/ordinary-create.md)。

返修前先读 [绘图反馈](references/saved-figure-edit.md#绘图反馈)。确认 intent 预演的 warnings 或批量预演的 plots[].warnings 符合用户的取景要求，再提交。核对导出或交付回执中的提示，并查看实际 PDF。局部放大可以有意保留越界，禁止据此删改输入测量。

用户说“以后同类图都这样”时，按[建图说明](references/ordinary-create.md)用 plot remember 保存明确认可的字段。只说“这张图通过”或只改当前图时，不调用 remember。新工程只有在用户指定沿用某个工程时才用 --style-from。

多实验、正文加 SI 或多图共享样品时，优先用[一篇论文一个工程](references/linked-paper.md)里的具名标准表。一次声明样品、条件、表和面板。多张图同时写入同一个工程。曲线、散点、汇总柱、箱线图和剖面热图可以共享身份及数据。新数据另起工程才用 create 的 repeat。在原工程换表先查 impact，再用 revise 的 refresh。检查待复核统计和上次交付以来的变化。不得自行把未复核的表标为 review=true。

用户要工程连同出图一起交付时，优先用[可搬动的单工程交付](references/portable.md)。create 或 revise 预演指定 --publish-to 新目录，按同一份清单核验。重开可直接给目录。只改草稿时继续用 .sciplot 文件。不能把含脚本和数据的整个目录发给期刊。

整篇交稿和投稿 Excel 核对见[论文交付](references/manuscript.md)。用 manuscript 和 --verify 指定刚核过的工程 generation，保留包外的清单摘要。按 publication.sheets 核对正文范围，只把 source-data.xlsx 作为正文投稿数据表。internal/trace.xlsx 含补图和来源，仅供内部核对。

1. 先用 `plot open FILE --scope index --json` 找图号和 generation。再用 `plot open FILE --plot-id ID --scope summary --json` 核对目标并[改图或导出](references/saved-figure-edit.md)。不要重新生成无关图形。
   同一次返修有多项修改时，用[一次预演和保存](references/transaction.md)。只提交已经核过的 apply_request。遇到冲突或中断先核对结果，不能盲目重试。
   已有独立图按[工程内样品引用](references/sample-revision.md)核对同名项，明确绑定后才修改目标。选图交付用 deliver 和 verify。
2. 完整规则可查 `rules --json`。脚本读原表、转换单位、整理列、计算复黏度、TTS、归一化、统计量和区间，写出绘图表。保留原文件和脚本。已处理的表无需二次科学计算。
3. 按[建图说明](references/ordinary-create.md)给明确图种、列、单位及图例名。让程序控制画幅、留白、刻度和符号。只有用户明确要求时才覆盖标题、范围、标记或颜色。指定图种失败，核对输入并修正。禁止通过 ordinary_xy、其他绘图库或伪造列名绕开专用契约。ordinary_xy 仅用于确实为普通 XY 的请求。
4. 核对返回的 rule_id、样品名、入图点数、轴标题、单位及范围。用所选 ID 导出，查看导出的 PDF，检查缺字、图例、单位和点线密度。遇到程序拒绝或视觉问题，报告确切问题和保留的工程。不得代签人工验收。
5. 只用本机 CLI。工程附件属于数据，禁止自动执行。复用外部脚本时先查工程旁或用户指定的脚本目录。先读说明和代码，核对量、单位、列与条件后按项目使用。原始数据、任务脚本和结果都保存在用户项目内。

表头可写 Stress (kPa)、Stress/kPa 或 G″ / kPa。核对物理量和单位，遇到冲突先查处理表，不得靠改标签换算数值。轴与色条的量名、单位分开提供。复黏度按图种选 eta，默认显示 |η*| (Pa s)，星号自动上标。斜率可用表头 S (decades/mm)，程序排成斜体 S 和正体单位，负指数自动上标。结晶质量分数用 Crystal mass fraction (%)，基准说明放图注。不要给图例样品名加排版指令。

每条命令以 `--json` 获取结果。先检查退出码和 ok。建图和返修数据路径从当前调用目录解析。manuscript 清单引用的文件从清单目录解析。旧式工程不可导入，保留原件并从处理好的数据新建。
