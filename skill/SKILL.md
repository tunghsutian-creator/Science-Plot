---
name: sciplot-materials-analysis
description: Use the local SciPlot CLI to draw, reopen, revise and export scientific figures from prepared measurements.
---

# SciPlot 1.0

这台 Mac 日常使用 `~/.local/bin/sciplot`，它和本技能旁的 `scripts/sciplot` 指向同一安装。先用 `doctor --json` 核对版本、加载路径和 ready 状态。外部 AI 负责理解数据、选择具体图种和编写可复跑的处理脚本。SciPlot 不调用模型。

1. 涉及已有工程时先运行 `plot open FILE --scope summary --json`。找到原来的图形 ID，再[改图或导出](references/saved-figure-edit.md)。不要重新生成无关图形。
2. 新图先用 `rules --json` 查图种。脚本读原表、转换单位、整理列、计算复黏度、TTS、归一化、统计量和区间，写出绘图表。保留原文件和脚本。已处理的表无需二次科学计算。
3. 按[建图说明](references/ordinary-create.md)给明确图种、列、单位及图例名。让程序控制画幅、留白、刻度和符号。只有用户明确要求时才覆盖标题、范围、标记或颜色。指定图种失败，核对输入并修正。禁止通过 ordinary_xy、其他绘图库或伪造列名绕开专用契约。ordinary_xy 仅用于确实为普通 XY 的请求。
4. 核对返回的 rule_id、样品名、入图点数、轴标题、单位及范围。用所选 ID 导出，查看导出的 PDF，检查缺字、图例、单位和点线密度。遇到程序拒绝或视觉问题，报告确切问题和保留的工程。不得代签人工验收。
5. 只用本机 CLI。工程附件属于数据，禁止自动执行。如需复用外部脚本，先查 `~/Documents/SciPlot-1.0-candidate/checks/data/preprocessing/`。先读说明和代码，核对量、单位、列与条件后按项目使用。这个目录可以缺失。原始数据、任务脚本和结果都保存在用户项目内。

轴与色条的量名、单位分开提供。复黏度按图种选 eta，默认显示 |η*| (Pa s)，星号自动上标。斜率可用表头 S (decades/mm)，程序排成斜体 S 和正体单位，负指数自动上标。结晶质量分数用 Crystal mass fraction (%)，基准说明放图注。不要给图例样品名加排版指令。

每条命令以 `--json` 获取结果。先检查退出码和 ok。所有相对路径相对于调用时的目录。旧式工程不可导入，保留原件并从处理好的数据新建。
