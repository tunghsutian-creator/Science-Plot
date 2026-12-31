---
name: sciplot-materials-analysis
description: Create, review and revise scientific figures with SciPlot Study.
---

# SciPlot 15.0.1

读课题 AGENTS.md。用 `sciplot doctor --json` 确认 15.0.1 ready。用 Study MCP，未接入时用 `sciplot study <目录> --request '<JSON>' --json`。

## 核对样品

先看 `sciplot_study_brief` 的批注、锁、漂移和候选。新课题按记录统一 `paper.samples` 的样品 ID、名称、顺序和色形，再用 `sciplot_study_init` 初始化。只合并有依据的别名。

同一配方复用 `sample_id`。有序梯度用 `paper.palette`，勿手填颜色覆盖色阶。工况用 `condition`，跨图用 `paper.conditions` 固定浅至深顺序。试样号用 `specimen_id`。工艺阶段、组分和未标组的试样各按原义保留。

## 按研究问题画图

用 `sciplot_raw_inspect` 看原件。保留原始文件和状态码，按需用外部脚本制表。用 `sciplot_table_inspect` 核对列、单位和采集顺序。勿补点、猜单位或改名代替换算。

- 比趋势。同图实测曲线统一线宽，勿单独加粗浅线。连续轨迹用实线，流变与 DMA 扫描用稀疏点线。
- 比均值。紧分布用均值 ± 样本 SD 柱图。同样品两条件用同色深浅配对。
- 看分布。离散大或长尾用箱线叠实测点。两者可共用 `replicates` 明细表。

遵循作者口径和图种。见[日常建图](references/figure-authoring.md)。特殊画法按需查 `sciplot_rules_catalog`。

## 看过图再交审

用 `sciplot_study_preflight` 加 `measure=true`，不带 `return_preview`。核实净距与单位后去掉 `measure`，原样提交 `sciplot_study_propose`。

查看 `soft_warnings` 和成套预览。按印刷尺寸逐图检查颜色、顺序、轴向、压底曲线、扁箱和重叠标记。pending 后交审，勿因软提示或预览过期重提。采纳后重查 brief。只在明确要求时拼版或加角标。

提交新候选、成套审图或返修时，简述工作台用法并推荐打开，附 `workbench_url` 或 `sciplot serve <目录>`。仅 `workbench_opened` 为真才说已自动打开。按需用 `sciplot_open_workbench`。见 `first_review_guide` 时用三行中文介绍工作台。

候选图可直接放大，1:1 看印刷实尺，悬停读数，按住 Shift 量距。
用 Pin 标点或 Box-Pin 框选，保存后在「待改意见」复制 AI 返修指令发给我。
确认后可一键采纳、导出投稿图。

不得代为采纳、解锁、直改工程或改写 PDF/SVG。仅交付已采纳的版本。

[返修与交付](references/study-workflow.md) · [从原件计算指标](references/preprocessing-recipes.md)
