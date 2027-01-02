# 课题工作流与投稿

MCP 的 paper 是目录，paper_config 放稿件设置，kind 与主体同层。CLI 下例用短 op，预检与提案推荐 study_preflight、study_propose。转 MCP 去掉 op，旧 paper 对象改为 paper_config。

## 从数据到候选图

干净 CSV/XLSX 可在初始化前查表、预检。明确 paper 绝对目录，source 用相对路径，保留表检返回的 sha256 和 sheet。create 成功才建课题，原件留在原位。其他新课题先用 sciplot_study_init。

用 sciplot_raw_inspect 核原件，sciplot_study_register 登记脚本和输入。sciplot_table_inspect 核工作表、单位和折返。表检索引从 0 计，工作簿行号从 1 计。

```json
{"op":"table_inspect","source":"prepared/curves.xlsx","rule_id":"tensile_curve"}
```

```json
{"op":"register","raw":[{"id":"tensile","path":"raw/tensile.csv","kind":"tensile"}],"scripts":[{"id":"clean","path":"scripts/clean.py","inputs":["tensile"],"outputs":["prepared/curves.csv"]}]}
```

按[日常建图](figure-authoring.md)填 figures，明确时直接提案。只读探查加 measure=true，不带 return_preview。阻断按 issues 的 path、repair 修正。

```json
{"op":"propose","kind":"create","paper_config":{"samples":{"A":{"color":"#315b78","marker":"circle"}},"tables":{"curves":{"source":"prepared/curves.csv","layout":"records","samples":["A"]}}},"figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves"}]}
```

提案带 return_preview=true 看图。已有 proposal_id 时预览失败用 sciplot_proposal_preview 或原候选图。workbench_opened 为假时用 sciplot_open_workbench 核实 workbench_url。依 first_review_guide 用三行中文介绍 1:1、Shift 量距、返修、采纳和投稿。

## 返修

核实尺、轴向、重叠点和窄箱。色觉和灰度建议不改变实测与拟合线型。附图号与 workbench_url 交审。

语音或文字直说改动，无需 Pin 或 ID。查 `sciplot_study_brief`，按图名或 context.selected_panel 核对 pending_proposals[].panels、批注与 edit_targets。唯一待审图可直接提案。歧义按 selected_proposal 或询问，依 repair 传顶层 proposal_id 或审定 base_generation。勿按新旧猜。

精确定位用灯箱 Pin 标点或 Box-Pin 框选，点「保存并复制返修指令」发回，或从待改意见复制 AI 返修指令。用 scope=revision_queue 按提案查整图意见、驳回原因和 Pin。框选看 at_mm 和可用数据区间。

跳过 locked_panels。用 sciplot_panel_inspect 按 panel、target 查属性，核对 resolved_target 和漂移。resolve_pins 仅列已处理 ID，[] 保留全部。沿用新 ID，锁或并发变更时重查。

单图用 panel 和 patch 或 ops，多图用 edits。新数据先 add_binding 再 add_layer 或 add_view。删视图用 remove_view。

```json
{"op":"propose","kind":"adjust","edits":{"Fig1a":{"panel.size":"60x55","axis:main:y.limits":[0,100],"panel.reference_lines":[{"axis":"x","value":1.5}]}}}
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
{"op":"propose","kind":"replace","figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves"}]}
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

确认 unlinked_tables 的来源，check_inherited_note 提醒核对旧备注。科学选择由作者决定。

## 整稿交付

查 `sciplot_manuscript_ledger` 的 has_accepted_figures、pending_proposal_count、图号与事实。baseline_sample 选基线，since_generation 选比较代次。用 `sciplot_statistical_summary` 核对样本数、误差、检验和剔除。遇 no_accepted_figures 请作者审稿。

确认无漂移、无待核统计后，从已采纳版执行 `{"op":"export","formats":["pdf","svg","tiff"]}`。核对 exports/submission/ 的矢量图、Source Data.xlsx 和统计声明。不得代为采纳或解锁，不从 .sciplot/proposals/ 交稿。修改回到提案，禁止直接编辑 PDF/SVG。完整工程包含关联原件和脚本，仅供内部交接。

## 按需操作索引

仅按作者要求拼版或加角标。每格 30 × 55 mm，行距 2.5 mm，行列从零计。

| 用途 | 工具或提案 |
| --- | --- |
| 图组 | `"kind":"grid"` 列全组，每图一次。组内加图用 create 顶层 grid_target |
| 拼版 | `"kind":"compose"`，给 group、cells，每格指定 row、col、kind 和 panel |
| 混合返修 | `"kind":"batch"`，steps 放 2–12 个有序步骤。待审稿可先 adjust，再用最后一个 create 追加独立分图。失败保留父稿，成功核对 supersedes |
| 跨课题 | 先用 sciplot_study_discover 查已采纳图，再用 `"kind":"import"`，imports 给 source_paper、panels 和 sample_map，核实映射与 frozen_only |
| 全稿换刊 | `"kind":"retarget"` 指定 target_journal，复核锁图和实际栏宽 |
| 色卡与偏好 | `"kind":"preference"` 选作用域，查继承和显式覆盖。全稿换色板走工作台，交作者采纳 |
| 投稿轮次 | sciplot_study_milestone 用 action=create、milestone_id 和 title 封存审定稿，list、inspect 查轮次，查账本传 since_milestone |
| 回复信 | 正文 replace 采纳后再用 create 和 grid_target 加入 section=rebuttal 的回复组，分开交审 |

复用先查 sciplot_panel_recipe。与 clone_from 一样给 panel，跨课题加 source_paper。单图克隆用 create，覆盖旧图用 replace。figures 中给 name、clone_from、按 binding_slots 换数据的 bindings。换刊和尺寸用 overrides 的 journal、panel_size。
