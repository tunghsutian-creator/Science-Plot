---
name: sciplot-materials-analysis
description: Draw, review and revise scientific plots in SciPlot.
---

# SciPlot 15.3.0

读课题 AGENTS.md、原话和相关段落。用 `sciplot doctor --json` 核实 15.3.0 ready。用 Study MCP 或 `sciplot study <目录> --request '<JSON>' --json`。

新课题用 `sciplot_study_init`。已有课题看 `sciplot_study_brief` 的焦点、批注、锁、漂移和待审稿。未设偏好直接用默认。

新数据先核原件，用可复跑脚本制表并登记。核原行、单位、轴向、测序、状态、工况和统计定义。勿补点、猜配对或改名代替换算。只问影响科学含义、对象或授权的歧义。

按比较目的选图。用 `paper_config.samples` 维护 paper.samples 的身份和色形，试件另记。复测用 `replicates`。常规图从 60×55 mm 起，尺寸与局部例外随图给。见[日常建图](references/figure-authoring.md)。

语音或文字返修按图名或唯一焦点定位。待审稿传顶层 proposal_id。只改指定处，纯版式复用冻结数据。陌生用法按需查表或 `sciplot_rules_catalog`。

图意明确用 `sciplot_study_propose` 带 `return_preview=true` 提一次，内含实测。探索、歧义或敏感改动可先用 `sciplot_study_preflight` 加 `measure=true` 只读核查。阻断按定位修正。

对照原话、实尺、方法和 soft_warnings。pending 或预览失败勿重提。结果不明先查简报、候选和代次。

附 workbench_url，按需用 `sciplot_open_workbench`。仅 workbench_opened 为真才报自动打开。见 first_review_guide 用三行中文介绍工作台。

放大候选图，1:1 看印刷实尺，悬停读数，Shift 拖动量距。
直接说怎么改。精确定位可用 Pin 或 Box-Pin，再点「保存并复制返修指令」发我。
待改意见也可复制 AI 返修指令。确认后采纳并导出投稿图。

不得代为采纳、解锁、直改工程或成品。仅应要求拼版或加角标。采纳后重查代次、图、源数据和统计摘要再交付。

[返修与交付](references/study-workflow.md) · [从原件计算指标](references/preprocessing-recipes.md)
