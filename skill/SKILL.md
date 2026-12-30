---
name: sciplot-materials-analysis
description: Prepare, revise and deliver scientific figures from local measurements with SciPlot Study.
---

# SciPlot 14.1.2
先读课题 AGENTS.md，用 `sciplot doctor --json` 确认 14.1.2 ready。全程用 Study。优先 MCP 的 sciplot_*，缺失时用 `sciplot study <目录> --request '<JSON>' --json`。
1. 已有课题先查 sciplot_study_brief 的批注、锁、漂移和候选。跨图用 scope="revision_queue"，待审图按 proposal_id 分组，查图、预检、提交均带同一顶层 ID。微调用 adjust，换图种或量名用 replace，同口径换表用 revise，删图用 remove，改名用 rename。混合返修用 batch。resolve_pins 只列已处理的 ID。新目录先 sciplot_study_init，合拢前 sciplot_study_discover。
2. sciplot_raw_inspect 扫原件，统一 paper.samples 身份、顺序和色形。保留原件，外部脚本产出 prepared/，按需附同名 .derivation.json。核对韧性、孔径与密度、DSC 窗口和放热方向。松弛可先画原图。询问是否归一化、平滑或选点、是否在首个有效非正读数处截止，确认应力或模量通道、参考规则和 Δt 原点后另制表。单表 replicates 自动计算统计，紧区间 mean ± SD 默认柱＋误差棒，明确要求才在柱上叠点。非负复本 mean − SD < 0 或 n ≥ 3 且 SD/mean > 0.5、已知双峰或长尾，优先建议箱线＋实测点，设 projection.box=true，尊重指定图种与轴域。编号散点按已有文本标签分系列并保留图例，未标单列。每组一条编号实测代表曲线同轴对比。连续轨迹用纯线，流变与 DMA 频扫、温扫用稀疏点线。优先内置色板，色觉与灰度提示仅供参考。制表保留逐行状态码供自动分段。已有表按要求保留全部观测，提案注明缺失元数据。禁止猜值、补点或改标签换算。
3. sciplot_table_inspect 查列、单位与折返。遇近零长尾或边界跳零，核对 suggested_x_limits，按需登记窗口表并披露范围，保留全程。按需查 sciplot_rules_catalog。默认单图 60 × 55 mm，多簇或全景确需才拓宽。双排可用 120 × 112.5 mm。用 sciplot_study_preflight 核对完整提案请求，预检去掉 return_preview。新图或布局有变动时设 measure=true，先修正单位、净距与碰撞，再用同一请求去掉 measure 交 sciplot_study_propose。查 layout_issues 和 soft_warnings，按需看局部校样，不逐图往聊天发高清 PNG。
4. 默认让工作台自动打开。仅 workbench_opened 为真才说已打开。否则用 sciplot_open_workbench 核实，附 workbench_url 或手动入口 `sciplot serve <目录>`。见 first_review_guide 时用三行中文介绍工作台。
   点击候选图放大核查，悬停读数，按住 Shift 量距。
   点 Pin 或框选 Box-Pin，保存后到「待改意见」点「复制 AI 返修指令」发给我。
   用 1:1 看印刷实尺，确认后可一键采纳、导出投稿图。
5. 明确要求才拼版或加角标。不得代为采纳、解锁或改工程。交稿只用已采纳版本，遇 no_accepted_figures 请用户审阅。禁止从 .sciplot/proposals/ 交稿或改写 PDF/SVG 图文流。交稿前用 sciplot_manuscript_ledger 和 sciplot_statistical_summary 核对图号、数值、检验和排除项。

[工作流与投稿](references/study-workflow.md) · [建图与图元](references/figure-authoring.md) · 外部计算见[预处理范式](references/preprocessing-recipes.md)
