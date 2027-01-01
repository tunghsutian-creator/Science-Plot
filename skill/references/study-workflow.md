# 课题工作流与投稿

CLI 示例改用 MCP 时去掉 op，paper 改为 paper_config。

## 从数据到候选图

raw/ 留原件，scripts/ 放脚本，prepared/ 放表，登记相对路径。先查表，另传 sheet，列从 0、行从 1 计。

```json
{"op":"table_inspect","source":"prepared/curves.xlsx","rule_id":"tensile_curve"}
```

```json
{"op":"register","raw":[{"id":"tensile","path":"raw/tensile.csv","kind":"tensile"}],"scripts":[{"id":"clean","path":"scripts/clean.py","inputs":["tensile"],"outputs":["prepared/curves.csv"]}]}
```

按[日常建图](figure-authoring.md)填 figures。先用 op=preflight、measure=true，省略 return_preview。查 layout_issues、单位和 soft_warnings，同组提一次。

```json
{"op":"propose","kind":"create","paper":{"samples":{"A":{"color":"#315b78","marker":"circle"}},"tables":{"curves":{"source":"prepared/curves.csv","layout":"records","samples":["A"]}}},"figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves","panel_size":"60x55"}]}
```

先看候选图。sciplot_proposal_preview 仅补看待审稿局部。workbench_opened 为假时用 sciplot_open_workbench 核实 workbench_url。见 first_review_guide 按首页三行中文介绍 1:1、Shift 量距、返修、采纳和投稿。

## 返修

首选语音或文字直说改轴、图例、色板或加插图，无需 Pin 或贴 ID。查 `sciplot_study_brief`，按图名或 context.selected_panel 定位。跳过 stale，用 pending_proposals[].panels 核对 selected_proposal 或取唯一匹配的 proposal_id。勿按新旧猜，歧义才问。检查、预检、提案均传该顶层 ID，审定稿省略。

精确定位用灯箱 Pin 标点或 Box-Pin 框选，点「保存并复制返修指令」发回，或从待改意见复制 AI 返修指令。用 scope=revision_queue 按提案查整图意见、驳回原因和 Pin。框选看 at_mm 和可用数据区间。

跳过 locked_panels。用 sciplot_panel_inspect 按 panel、target 查属性，核对 resolved_target。只改目标，查漂移。resolve_pins 仅列已处理 ID，[] 保留全部。沿用新 ID，锁或并发变更时重查。

**改显示**用 edits。增删用 panel 和 ops。新数据先 add_binding 再 add_layer 或 add_view。删视图用 remove_view。

```json
{"op":"propose","kind":"adjust","edits":{"Fig1a":{"panel.size":"90x55","axis:main:y.limits":[0,100],"panel.reference_lines":[{"axis":"x","value":1.5}]}}}
```

**同口径换表或改样品**先查 impact。具名表用 refresh，直接绑定用 panel 和 `prepared={source,x,y,label}`。关联统计待上游更新采纳后独立验算，用 `refresh=[{"table":"stats","review":true}]` 提审。重查 brief，用 `sciplot_study_rebuild` 确认 current。pending 交作者审。

```json
{"op":"propose","kind":"revise","refresh":[{"table":"curves","source":"prepared/curves.csv"}]}
```

```json
{"op":"propose","kind":"revise","profiles":[{"sample_id":"A","label":"Control","color":"#206d88","marker":"square"}]}
```

**共用量程**仅限量、单位、方向和变换相同。create 或 revise 传 `paper_config={"scale_groups":{"signal":{"targets":[{"panel":"Fig1a","view":"main","axis":"y"},{"panel":"Fig1b","view":"main","axis":"y"}],"limits":"auto"}}}`。组表整体替换。核对每张联动图。

**换图种、量名或结构**保留图名，给完整新声明。

```json
{"op":"propose","kind":"replace","figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves","panel_size":"120x55"}]}
```

**删除或改名**先查影响和锁。可同时对调图名。

```json
{"op":"propose","kind":"remove","panels":["Fig2c","FigS3"]}
```

```json
{"op":"propose","kind":"rename","renames":{"Fig1b":"Fig2a","Fig2a":"Fig1b"}}
```

## 外部计算证据

日常统计用 replicates。积分、换算或排除试样见[预处理范式](preprocessing-recipes.md)。需旁证时给汇总表附同名 .derivation.json，登记原件和所用脚本。

- 记录 schema_version=1、quantity、unit、script_id、script_sha256、raw_inputs、method、specimens、excluded 和 summaries。未报单位写 unit_unreported=true 和空字符串 unit。
- 每件给 sample_id、specimen_id、value、included。剔除给 reason。按纳入试样核对 n、mean、sd、sem。点柱或箱体查试样卡。
- 发现 derivation_stale 或 upstream_drift 时核源、重算和重新登记。statistics_pending 独立复核并留存方法。

## 整稿交付

查 `sciplot_manuscript_ledger` 的 has_accepted_figures、pending_proposal_count、图号与事实。baseline_sample 选基线，since_generation 选比较代次。用 `sciplot_statistical_summary` 核对样本数、误差、检验和剔除。遇 no_accepted_figures 请作者审稿。

确认无漂移、无待核统计后，从已采纳版执行 `{"op":"export","formats":["pdf","svg","tiff"]}`。核对 exports/submission/ 的矢量图、Source Data.xlsx 和统计声明。不得代为采纳或解锁，不从 .sciplot/proposals/ 交稿。修改回到提案，禁止直接编辑 PDF/SVG。

## 按需操作索引

仅按作者要求拼版或加角标。每格 30 × 55 mm，行距 2.5 mm，行列从零计。

| 用途 | 工具或提案 |
| --- | --- |
| 图组 | `"kind":"grid"` 列全组，每图一次。组内加图用 create 顶层 grid_target |
| 拼版 | `"kind":"compose"`，给 group、cells，每格指定 row、col、kind 和 panel |
| 混合返修 | `"kind":"batch"`，steps 放 2–12 个有序步骤，后续用新图名 |
| 跨课题 | 先用 sciplot_study_discover 查已采纳图，再用 `"kind":"import"`，imports 给 source_paper、panels 和 sample_map，核实映射与 frozen_only |
| 全稿换刊 | `"kind":"retarget"` 指定 target_journal，复核锁图和实际栏宽 |
| 色卡与偏好 | `"kind":"preference"` 选作用域，查继承和显式覆盖。全稿换色板走工作台，交作者采纳 |
| 投稿轮次 | sciplot_study_milestone 用 action=create、milestone_id 和 title 封存审定稿，list、inspect 查轮次，查账本传 since_milestone |
| 回复信 | 正文 replace 采纳后再用 create 和 grid_target 加入 section=rebuttal 的回复组，分开交审 |

复用先查 sciplot_panel_recipe。与 clone_from 一样给 panel，跨课题加 source_paper。单图克隆用 create，覆盖旧图用 replace。figures 中给 name、clone_from、按 binding_slots 换数据的 bindings。换刊和尺寸用 overrides 的 journal、panel_size。
