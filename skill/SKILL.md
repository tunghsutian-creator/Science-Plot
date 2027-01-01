---
name: sciplot-materials-analysis
description: Draw, review and revise scientific plots in SciPlot.
---

# SciPlot 15.1.0

读课题 AGENTS.md，`sciplot doctor --json` 核实 15.1.0 ready。优先 Study MCP，或 `sciplot study <目录> --request '<JSON>' --json`。op 与参数同 MCP。

新课题 `sciplot_study_init`。查 `sciplot_study_brief` 的批注、锁、漂移和候选。简报 personal_style 缺项且用户未指定时，首次请选配色和风格，明确要图先画，回复附工作台样图入口。只提 preference 由用户确认。

`paper.samples` 统一名称、顺序和色形，只合并确认的别名。同配方复用 `sample_id`，试样号用 `specimen_id`。有序梯度用 `paper.palette`，勿覆盖色阶。工况 `condition` 按 `paper.conditions` 浅至深排列。保留阶段、组分和试样原义。

## 建图

`sciplot_raw_inspect` 查原件，保留原件和状态码。外部制表，`sciplot_table_inspect` 核列、单位和采集顺序。勿补点、猜单位或改名代替换算。

- 同图实测等宽，勿加粗浅线。连续轨迹用实线，流变与 DMA 扫描用稀疏点线。拟合标 `series_role="fit"`。保留作者指定线型。
- 紧分布用均值 ± 样本 SD 柱图，同样品两条件同色深浅配对。高离散或长尾用箱线叠实测点。共用 `replicates`。

见[日常建图](references/figure-authoring.md)。特例查 `sciplot_rules_catalog`。

## 交审

语音或文字返修按图名或简报焦点，待审稿用唯一匹配的 proposal_id，歧义才问。用 adjust/revise/replace。

默认省略 `panel_size`（60×55）。先登记同批原件脚本再提案。
`sciplot_study_preflight` 加 `measure=true`，省略 `return_preview`。核净距和单位。ready 后去掉 `measure`，用 `sciplot_study_propose` 原样提交一次。

查 `soft_warnings` 和实尺图的色板、顺序、轴向、压底曲线、扁箱和重叠标记。勿因色觉、灰度或色板提示改实测与拟合线型。pending 即交审，勿因软提示或预览过期重提。采纳后重查 brief。仅应要求拼版或加角标。

附 `workbench_url` 或 `sciplot serve <目录>`。按需用 `sciplot_open_workbench`。仅 workbench_opened 为真才报自动打开。见 first_review_guide 用三行中文介绍工作台。

放大候选图，1:1 看印刷实尺，悬停读数，Shift 拖动量距。
直接说怎么改。精确定位可用 Pin 或 Box-Pin，再点「保存并复制返修指令」发我。
待改意见也可复制 AI 返修指令。确认后采纳并导出投稿图。

不得代为采纳、解锁、直改工程或改写 PDF/SVG。仅交付已采纳版本。

[返修与交付](references/study-workflow.md) · [从原件计算指标](references/preprocessing-recipes.md)
