---
name: sciplot-materials-analysis
description: Create, review and revise scientific figures with SciPlot Study.
---

# SciPlot 15.0.1

读课题 AGENTS.md，用 `sciplot doctor --json` 确认 15.0.1 ready。用 Study MCP，未接入时用 `sciplot study <目录> --request '<JSON>' --json`。简报、预检、提案用同名 op 和 MCP 参数。

## 核对样品

先查 `sciplot_study_brief` 的批注、锁、漂移和候选。新课题用 `sciplot_study_init`。按记录统一 `paper.samples` 的 ID、名称、顺序和色形。只合并已确认别名。

同配方复用 `sample_id`，试样号用 `specimen_id`。有序梯度用 `paper.palette`，勿手填颜色覆盖色阶。工况用 `condition`，跨图用 `paper.conditions` 固定浅至深顺序。阶段、组分和未分组试样保留原义。

## 按研究问题画图

`sciplot_raw_inspect` 查原件，保留原文件和状态码。按需用外部脚本制表，`sciplot_table_inspect` 核对列、单位和采集顺序。勿补点、猜单位或改名代替换算。

- 同图实测曲线等宽，连续轨迹用实线，流变与 DMA 扫描用稀疏点线。拟合标 `series_role="fit"`。保留作者指定线型。
- 紧分布用均值 ± 样本 SD 柱图，同样品两条件用同色深浅配对。离散大或长尾用箱线叠实测点。可共用 `replicates` 明细表。

遵循作者口径和图种，见[日常建图](references/figure-authoring.md)。特殊画法查 `sciplot_rules_catalog`。

## 预检和交审

`sciplot_study_preflight` 加 `measure=true` 原生预检，省略 `return_preview`。核对净距和单位。ready 后去掉 `measure`，同组用 `sciplot_study_propose` 原样提交一次。

对照 `soft_warnings` 和实尺预览，逐图查色板、顺序、轴向、压底曲线、扁箱和重叠标记。勿因色觉或灰度提示改线型。pending 即交审，勿因软提示或预览过期重提。采纳后重查 brief。仅应要求拼版或加角标。

提审、审图或返修时推荐工作台，附 `workbench_url` 或 `sciplot serve <目录>`。按需用 `sciplot_open_workbench`。仅 `workbench_opened` 为真才说已自动打开。见 `first_review_guide` 时用三行中文介绍工作台。

放大候选图，1:1 看印刷实尺，悬停读数，按住 Shift 量距。
用 Pin 标点或 Box-Pin 框选，保存后在「待改意见」复制 AI 返修指令发给我。
确认后可采纳、导出投稿图。

不得代为采纳、解锁、直改工程或改写 PDF/SVG。仅交付已采纳版本。

[返修与交付](references/study-workflow.md) · [从原件计算指标](references/preprocessing-recipes.md)
