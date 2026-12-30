# 课题工作流与投稿

## 选择入口

已有课题先看 `sciplot_study_brief`。新目录用 `sciplot_study_init`。命令行用 `sciplot study <目录> --request '<JSON>' --json`。下例用 CLI。MCP 去掉 op，paper 改为 paper_config。

## 从数据到候选图

保留 raw/ 原件，脚本和表格分别放在 scripts/、prepared/。用相对路径登记真实输入输出。已有表可直接检查，诊断为空后再用列映射。工作表另传 sheet，列从 0 计，原始行号从 1 计。

```json
{"op":"table_inspect","source":"prepared/curves.xlsx","rule_id":"tensile_curve"}
```

```json
{"op":"register","raw":[{"id":"tensile","path":"raw/tensile.csv","kind":"tensile"}],"scripts":[{"id":"clean","path":"scripts/clean.py","inputs":["tensile"],"outputs":["prepared/curves.csv"]}]}
```

先统一样品和色形，再按[日常建图](figure-authoring.md)填 figures。同一组图一次提交。新建或改变布局先把 op 改成 preflight，增加 measure=true，省去 return_preview。核对 layout_issues、未报单位及 soft_warnings 后，用原提案提交。

```json
{"op":"propose","kind":"create","title":"加入拉伸曲线","paper":{"samples":{"A":{"color":"#315b78","marker":"circle"}},"tables":{"curves":{"source":"prepared/curves.csv","layout":"records","samples":["A"]}}},"figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves","panel_size":"60x55"}]}
```

查 workbench_opened。未打开时用 sciplot_open_workbench 核验 workbench_url。看到 first_review_guide 时按首页三行中文介绍候选图、Shift 量距、Pin 和 Box-Pin、保存后「复制 AI 返修指令」、1:1、采纳和投稿。用 sciplot_proposal_preview 自查，按需看局部，避免在聊天铺满高清图。

## 按批注返修

1. 查 `sciplot_study_brief(scope="revision_queue")`，按图组核对整图意见、驳回原因和 Pin。跳过 locked_panels。已有候选按 proposal_id 分组，查看、预检和提案都带同一顶层 proposal_id。
2. 用 `sciplot_panel_inspect` 查 panel 和 resolved_target，按 target 读取当前属性。框选看 at_mm 与可用的数据区间。优先只改命中对象，确认其余内容没有漂移。
3. 顶层 resolve_pins 只列处理过的 ID，空数组保留全部。新候选生成后沿用新的 ID，不必先采纳。已有待审提案时不要重复提交。遇锁或并发改动先重新查询。

**改显示**。多个目标合在 edits 里。增删图层或插图用 panel 和 ops，先 add_binding 再 add_layer 或 add_view。删除视图用 remove_view。

```json
{"op":"propose","kind":"adjust","edits":{"Fig1a":{"panel.size":"90x55","axis:main:y.limits":[0,100],"panel.reference_lines":[{"axis":"x","value":1.5}]}}}
```

**同口径换表或改样品**。先查 impact。具名表用 refresh，直接来源用 panel 和 `prepared={source,x,y,label}`。需复核的关联统计在上游更新采纳后，独立验算再以 `refresh=[{"table":"stats","review":true}]` 提审。重读 brief，再用 `sciplot_study_rebuild` 确认 current。若返回 pending，交作者审阅。

```json
{"op":"propose","kind":"revise","refresh":[{"table":"curves","source":"prepared/curves.csv"}]}
```

```json
{"op":"propose","kind":"revise","profiles":[{"sample_id":"A","label":"Control","color":"#206d88","marker":"square"}]}
```

**跨图共用量程**。仅合并同量同单位、同方向与变换的轴。在 create 或 revise 传 `paper_config={"scale_groups":{"signal":{"targets":[{"panel":"Fig1a","view":"main","axis":"y"},{"panel":"Fig1b","view":"main","axis":"y"}],"limits":"auto"}}}`。组表整体替换。核对每张联动图。

**换图种、量名或结构**。保留图名，给出该分图完整的新声明。

```json
{"op":"propose","kind":"replace","figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves","panel_size":"120x55"}]}
```

**删除或改名**。先查影响和锁定范围。对调图名可一次提交。

```json
{"op":"propose","kind":"remove","panels":["Fig2c","FigS3"]}
```

```json
{"op":"propose","kind":"rename","renames":{"Fig1b":"Fig2a","Fig2a":"Fig1b"}}
```

## 外部计算证据

日常统计用 replicates 即可。积分、换算或排除试样等外部计算见[预处理范式](preprocessing-recipes.md)。若需完整统计旁证，可给汇总表附同名 .derivation.json，登记原件和实际执行的脚本。

- 记录 schema_version=1、quantity、unit、script_id、script_sha256、raw_inputs、method、specimens、excluded 和 summaries。未报单位写 unit_unreported=true 和空字符串 unit。
- 每件给 sample_id、specimen_id、value、included。剔除给 reason。按纳入试样核对 n、mean、sd 和 sem。点击柱或箱体核查试样卡。
- 发现 derivation_stale 或 upstream_drift 时核源、重算和重新登记。statistics_pending 需独立复核，保留核验方法。

## 整稿交付

查 `sciplot_manuscript_ledger` 的 has_accepted_figures、pending_proposal_count、图号与事实。baseline_sample 选基线，since_generation 选比较代次。用 `sciplot_statistical_summary` 核对样本数、误差、检验和剔除。遇 no_accepted_figures 请作者审稿。

确认无漂移、无待核统计后，从已采纳版执行 `{"op":"export","formats":["pdf","svg","tiff"]}`。核对 exports/submission/ 的矢量图、Source Data.xlsx 和统计声明。不得代为采纳或解锁，不从 .sciplot/proposals/ 交稿。修改回到提案，禁止直接编辑 PDF/SVG。

## 按需操作索引

仅按作者要求拼版或加角标。默认网格每格 30 × 55 mm，行距 2.5 mm，行列从零计。

| 用途 | 工具或提案 |
| --- | --- |
| 图组 | `"kind":"grid"`，列全组和分图，各图一次。向现有组加图用 create 顶层 grid_target |
| 拼版 | `"kind":"compose"`，给 group、cells，每格指定 row、col、kind 和 panel |
| 混合返修 | `"kind":"batch"`，steps 放 2–12 个有序步骤，后续用新图名 |
| 跨课题 | 先用 sciplot_study_discover 查已采纳图，再用 `"kind":"import"`，imports 逐项给 source_paper、panels 和 sample_map，核实映射与 frozen_only |
| 全稿换刊 | `"kind":"retarget"` 指定 target_journal，复核锁图和实际栏宽 |
| 色卡与偏好 | `"kind":"preference"` 选择作用域，查继承和显式覆盖，交作者采纳 |
| 投稿轮次 | sciplot_study_milestone 用 action=create、milestone_id 和 title 封存审定稿，list、inspect 查轮次，查账本传 since_milestone |
| 回复信 | 图组 section=rebuttal，与正文分开审定，按轮次查 rebuttal 交付 |

复用时先用 sciplot_panel_recipe 查原图。它与 clone_from 均给 panel，跨课题再给 source_paper（最近课题名或绝对目录）。按 binding_slots 在 bindings 逐项换数据。
