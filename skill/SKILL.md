---
name: sciplot-materials-analysis
description: Use the local SciPlot CLI to draw and revise scientific figures, query local study records and archive task results.
---

# SciPlot 6.0

本机 `scripts/sciplot doctor --json` 须 ready。先读课题 AGENTS.md。全局 `sciplot mcp` 跟随活动论文，`sciplot connect --print` 查看配置。优先用以下工具。

- `sciplot_study_brief` 默认 focus，先看选图、锁、批注与漂移。Pin 从左上角归一化，`target` 标识命中图元。需全稿传 `scope=full`。新建用 `sciplot_study_init` 指定 paper 绝对路径。切换用 `sciplot_study_list` 和 `sciplot_study_switch`。
- `sciplot_rules_catalog` 按 query 或 rule_id 查列与单位。组合视图、自由二维图元、热图与边际图、三元、极坐标、雷达、媒体或联合统计表查 `multi_view`，按 binding_id 复用表，按 asset_id 引用媒体。等高线、瀑布和单图叠层查 `composite_plot`。禁止伪造列、改标签换算或绕过专用规则。
- 保留原件、脚本、标准表。先查 impact，再 register、propose。标准表变更用 sciplot_study_rebuild，派生结果须复核。核对数据与 PDF，按需 panel_crop。用户在 App 或 `sciplot serve` 审定。不得代签、解锁、采纳、直接改工程或执行附件。
- [课题、compose 拼版与投稿](references/study.md) · [独立绘图与返修](references/standalone.md)。交付核对 generation 与清单，勿外发内部文件。
