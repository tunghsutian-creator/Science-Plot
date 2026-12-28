---
name: sciplot-materials-analysis
description: Use SciPlot Study to prepare, revise, review and deliver scientific figures from local measurements.
---

# SciPlot 13.0.0

先读课题 AGENTS.md，用 `sciplot doctor --json` 确认 13.0.0 ready。每个任务都走 Study，优先使用 MCP 的 `sciplot_*` 工具。没有 MCP 时用 `sciplot study <目录> --request '<JSON>' --json`。

1. 已有课题先查 `sciplot_study_brief`，核对当前分图、批注、锁和漂移。跨图返修读 `scope="revision_queue"`，框选时用 data_box 定范围、view_relative_box.box 定位置，按已处理的 Pin ID 提交 `resolve_pins`。新目录先 `sciplot_study_init`，再 `sciplot_study_propose`。新图用 create，合拢已采纳图先 `sciplot_study_discover` 核对样品，再用 import。
2. 仪器原件先用 `sciplot_raw_inspect` 只读核对编码、区块与行号，再用 `sciplot_table_inspect` 预检 prepared/ 的工作表、列、单位和折返。按需用 `sciplot_rules_catalog` 查规则或用 archetype 查画法。保留原件和脚本，核对实测值。切勿猜测、补点或靠改标签换算。
3. 单排优先 60 × 55、90 × 55、120 × 55 mm，双排优先 120 × 112.5 mm。继承主题色板，多边形填充不透明度默认 0.34，上限 0.45。
4. 新建复杂多视图、绘制高密谱图或遇到感知类 `soft_warnings` 时，提案传 `return_preview=true`，已有待审提案用 `sciplot_proposal_preview` 按分图查看。核对 1:1 印刷校样与警告，若 `preview.scale` 小于 1 则分批复查。确认清晰无挤压后交给用户在 MCP App 或 `sciplot serve <目录>` 审定。不得代为采纳、解锁或直接改工程。关联表独立复核分两步，先刷新上游，采纳后核对待复核项再提交已复核结果，最后确认 rebuild 为 current。
   首提见 first_review_guide 时，有 workbench_url 就附上，用 3–4 行中文说明工作台状态（仅 workbench_opened 为真才说已自动打开）、并排或卷帘对比后采纳、点 Pin 或拖框 Box-Pin 后「复制 AI 返修指令」、灯箱悬停读数与 Shift 量尺、顶栏 1:1 印刷、色卡与投稿导出。无链接时给出手动入口。
5. 外部汇总附同名 `<stem>.derivation.json`，按试样核验 SD 或 SEM。交稿前用 `sciplot_manuscript_ledger` 对读图号和数值，用 `sciplot_statistical_summary` 核对图注、检验、剔除和待确认项。封存后按 `since_milestone` 核稿。
6. 交付只认已采纳工程。遇 no_accepted_figures 停下请用户审阅。严禁提取 `.sciplot/proposals/` 候选交稿，严禁用脚本或手工改写导出 PDF/SVG 的文字和图形流。四联图与角标用 compose。独立图按实际栏宽选尺寸。

[工作流、提案与投稿](references/study-workflow.md) · [建图语法与图元](references/figure-authoring.md) · 仅写外部脚本与 .derivation.json 时读[预处理范式](references/preprocessing-recipes.md)
