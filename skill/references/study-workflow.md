# 课题工作流与投稿
## 找到课题
每篇论文用一个目录，单张图也可单独建课题。先核对根目录、AGENTS.md 和本机诊断。只读当前 v4 工程。旧版本请保留原件，在新目录用标准表重新建图。
- 有 MCP 时用 `sciplot_study_list` 找课题，`sciplot_study_switch` 切换，或在工具参数 `paper` 中传绝对目录。新目录才调用 `sciplot_study_init`。
- 无 MCP 时用同一套操作。下文 JSON 是 `sciplot study <目录> --request '<JSON>' --json` 的请求，可改用 JSON 文件路径或标准输入 `-`。新建请给 `{"op":"init","title":"拉伸实验"}`。
- MCP 调用 `sciplot_study_<op>` 时去掉 `op`，把请求里的论文配置 `paper` 改名为 `paper_config`。工具未提供的操作仍使用 Study 请求。结果有 `next_cursor` 时保留原查询，追加 `cursor` 继续。
- 调用 `sciplot_study_brief` 或发送 `{"op":"brief"}`。读取 `generation`、选中图、锁、批注、漂移和待审提案。需要全稿时传 `scope=full`，登记清单用 `scope=registry`。有同目标待审项时先核对它。同一事项不要重复提案，已有候选批注时沿用该提案返修。
- 跨图返修先看 focus 的 revision_queue_summary，再读 `sciplot_study_brief(scope="revision_queue")`。按图组顺序核对整图意见、驳回原因、Pin 的 resolved_target 和落点。跳过锁图，局部修改合并到 edits。待审图按 proposal_id 分组，panel_inspect、预检及提案均传同一顶层 proposal_id。候选范围内用 adjust 改显示、replace 重做结构或量名、revise 以 prepared 或 refresh 换同口径数据、rename 改名、remove 删图。混合操作用 batch 的 2–12 个有序步骤，后一步按新名称定位。成功后用新 ID 继续审图，已处理的候选意见随替换归档，未处理的保留，无需先采纳。已采纳图通过 adjust、replace、revise 返修，用户采纳时归档已审阅的整图意见和驳回原因。顶层 resolve_pins 只列本轮处理的 Pin ID，[] 保留全部，省略则归档所改内容上已审阅的 Pin。仅改名时默认随图迁移，删图时归档该图全部批注。保留新增或被修改的意见。回退已采纳版本可恢复相应批注。
- 合拢前用 `sciplot_study_discover`（CLI op=discover）盘点已采纳分图。roots 给 1–16 个绝对目录，限定范围时传 include_recent=false。按 study_path、generation、panels 和 samples 核对来源及异名，无法确认样品对应时先问作者。
- 提案成功后默认唤起工作台。查 workbench_opened，仅为真才说自动打开。否则调用 sciplot_open_workbench，提供 workbench_url 或 `sciplot serve <目录>`。见 first_review_guide 时按首页三行中文介绍点击候选图放大、Pin / Box-Pin 后到「待改意见」点「复制 AI 返修指令」、1:1、采纳及投稿导出。灯箱悬停读数、Shift 量尺和色卡按需介绍。需要细看时用局部校样，用户要求时才发高清 PNG。
## 看清返修目标
`context.panel_notes` 记录整图意见。`panel_pins` 按图名组织，每条包含 id、text、x、y。左上角为 (0, 0)，右下角为 (1, 1)，坐标按整张画布归一化。优先读取 `resolved_target`。其 target 与 SVG 的 data-target 一致，config 仅给出本节点属性，children 列出子地址。at_mm 是整图毫米坐标，笛卡尔绘图区内的 data_at 给出视图 ID 与真实数据坐标。
用 `sciplot_panel_inspect` 传 `panel` 默认读紧凑拓扑，传 `target` 精确地址或前缀（如 `layer:main:`）读配置，`detail=full` 追加属性与 Pin。可加 `"watch":{"layer:main:A":[{"i":0}]}` 核对测点。`sciplot_panel_crop` 的 box 顺序为左、上、右、下。查看原 PDF、SVG 和轴标签。真实测点相交不构成删点理由。
检查 `locked_panels`、置顶决策、`last_feedback` 与上一轮未处理意见。遇到 `panel_locked` 保留用户的锁。
## 准备和追溯数据
仪器原件先用 `sciplot_raw_inspect` 或 `{"op":"raw_inspect","source":"raw/export.csv"}` 只读检查课题相对路径，核对编码、分隔符、工作表、区块起止（含末行）、表头、单位行、状态列与原文。1based 为原始行号，0based 为零基索引。它不清洗或转换数值。制备完成再用 `sciplot_table_inspect`，只传课题内 prepared/ 相对路径。CLI 等价请求如下。
```json
{"op":"table_inspect","source":"prepared/curves.xlsx","rule_id":"tensile_curve"}
```
遇到 selection_required，从 sheets 选择工作表，再传 sheet。列索引和元数据行号从 0 开始，表头下一行是 unit_row=1，其后可有 sample_row=2。核对原始表头、单位、取值范围、空值和 turns。折返数据应保留采集顺序。只有 diagnostics 为空时才使用 mapping，并保留输入 sha256，不通过改标签换算单位。
多指标表传 rule_id、x、y（网格加 z），用表头或零基列号试绑，mapping 仅作输出。重复 Sample 自动分组，其他列用 group_by。看 groups 内的 turns 与 row_counts。clamped_constant_tail 仅提示核对原始记录、真实平台和处理限值，不得自动截断。
原件放在 raw/，清洗、换算和统计脚本放在 scripts/，核验后的 CSV、XLSX 或媒体放在 prepared/。请求中的数据路径相对课题根目录。保留原值、表头单位、样品和试样 ID。SciPlot 登记脚本，不执行附件。用户指定使用现成表时，核对采集顺序与行数，保留每个测点。若原始元数据未随表转入，应在提案备注中说明可核验范围。状态不明时可用实测散点避免跨缺口连线，不猜测标记，也不擅自改表。
```json
{"op":"register","raw":[{"id":"tensile","path":"raw/tensile.csv","kind":"tensile"}],"scripts":[{"id":"clean","path":"scripts/clean.py","inputs":["tensile"],"outputs":["prepared/curves.csv"]}]}
```
改动已有数据前，先用 `{"op":"impact","raw_id":"tensile"}`。也可单选 script_id、table、panel、sample_id。按 direct_panels、review_panels、affected_scripts 和锁定范围决定复核对象。先查清 raw_changed 和 script_changed 的来源，再重算、复核和更新登记。具名表用稳定 ID，同名独立表用完整相对路径。禁止凭文件名猜测来源。
## 选择提案
所有绘图改动都用 `sciplot_study_propose`。提交前以同一请求调用 `sciplot_study_preflight`，去掉 return_preview，需实测时加 measure=true。预检支持全部提案类型，含 revise 的 panel 与 prepared、refresh、profiles、theme、journal 或 steps。建议从最新 brief 带回 base_generation，修改拼版时同时传 base_grid_hash。用 title 讲清目的，note 标明涉及的数据、假设和例外。下面每个请求独立使用。
**create 添加新图**。下例要求标准表有 Sample、Strain (%) 和 Tensile stress (MPa) 列。首次采纳后才有 Paper.sciplot。更多输入见[建图手册](figure-authoring.md)。
```json
{"op":"propose","kind":"create","title":"加入拉伸曲线","paper":{"samples":{"A":{"color":"#315b78","marker":"circle"}},"tables":{"curves":{"source":"prepared/curves.csv","layout":"records","samples":["A"]}}},"figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves","panel_size":"60x55"}]}
```
**adjust 局部编辑**。从 inspect 的拓扑、筛选后的 targets 或 brief 的 resolved_target 原样取地址。可用 panel 加 ops 或 patch，也可按图名传 edits。属性操作为 `{"target":"axis:main:x","set":{"limits":[0,120]}}`，用户明确指定点外径时可用 `layer:main:*.marker_diameter_pt`，单位 pt，包含描边。新增绑定先用 add_binding 给 id、binding。插图接 add_view 和 view，叠线接同一 ops 中的 `{"op":"add_layer","target":"view:main","layer":{"id":"aux","binding_id":"aux"}}`。普通视图沿用线型或指定 `marks="line"`。换表或换测量列走 revise 或 replace。逐图核对 invariance_report 的未变项、联动告警和改动区域。无图例可用 patch `{"view:main.legend":true}` 或 `{"guide:legend.location":"inside-top-right"}` 启用定位，关闭用 `{"view:main.legend":false}`。保持原图号。
```json
{"op":"propose","kind":"adjust","edits":{"Fig1a":{"panel.size":"90x55","axis:main:y.limits":[0,100],"panel.reference_lines":[{"axis":"x","value":1.5}]}}}
```
跨独立分图共用标度可在 create 或 revise 传 `paper_config={"scale_groups":{"signal":{"targets":[{"panel":"Fig1a","view":"main","axis":"y"},{"panel":"Fig1b","view":"main","axis":"y"}],"limits":"auto"}}}`。同步标量场和等值线用 `color_groups`，目标省略 axis，改用 `color_range` 与 `field_palette`。只合并同量同单位的轴，方向与变换须一致。范围可指定递增数对。传入的组表整体替换，空表解除。核对所有 `linked_scale_sync` 对比图。遇 `locked_scale_group_conflict` 保留定稿并报告锁图名。 遇 cross_panel_scale_mismatch 先考虑合图，确需拆分且单位相同时共享量程。cross_panel_sample_color_drift 给出图号和原色值，核实明确覆盖及条件编码。
**revise 改数据或全稿样品**。刷新先查影响。直接绑定用 panel 加 prepared={source,x,y,label}。具名表用 refresh，同一工作簿有关的表一起提供。保留样品身份和单位。profiles 会更新继承论文样式的分图，图内显式指定的颜色保持不变。
```json
{"op":"propose","kind":"revise","refresh":[{"table":"curves","source":"prepared/curves.csv"}]}
```
```json
{"op":"propose","kind":"revise","profiles":[{"sample_id":"A","label":"Control","color":"#206d88","marker":"square"}]}
```
**replace 原位换图**。换图种、重组数据或整体重做时，提供同名的完整声明。保留 plot_id 和顺序，revision 增一。尺寸变化时检查 returned_to_tray 并重新安排空位。
```json
{"op":"propose","kind":"replace","figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves","panel_size":"120x55"}]}
```
**remove 移除分图**。同时核查 review_with 依赖。保留依赖图时先替换其引用。原拼版格恢复同跨度空格。清空后可以从原课题重新建图。
```json
{"op":"propose","kind":"remove","panels":["Fig2c","FigS3"]}
```
**rename 改号或交换图名**。新名称忽略大小写后须唯一。核对批注、焦点、图组、拼版和已核验图件随图移动。
```json
{"op":"propose","kind":"rename","renames":{"Fig1b":"Fig2a","Fig2a":"Fig1b"}}
```
**grid 排列图组**。每次提供全部组和全部分图，每图恰好一次。组 ID 稳定，格子另用 compose 提交。向已有组加图用 create 顶层 grid_target 指定组 ID。可指定 `section` 为 `main`、`si` 或 `rebuttal`。以 R、FigR、Rebuttal 或“回复”开头的组 ID 保留给回复信。回复图单独编号为 Fig. R1、Fig. R1a 等，见台账 `rebuttal_figures`。
```json
{"op":"propose","kind":"grid","grid":[{"id":"Fig1","title":"Figure 1","panels":["Fig1a","Fig1b","Fig1c"]}]}
```
正式交付前确认账本 has_accepted_figures，核对 pending_proposal_count 与目标代次。有待审修改时先请用户处置。no_accepted_figures 时停下请用户审稿，upstream_drift 先核源刷新，statistics_pending 需独立复核。严禁从 `.sciplot/proposals/` 提取候选交付，严禁用脚本或手工改写 PDF/SVG 文本或图形流。改动回到 Study 提案，采纳后重新导出。仅在用户明确要求拼版或角标时提交 compose。180 mm 通栏 2×2 可用四张 90×55 mm，格子起点按 (行,列) 为 (0,0)、(0,3)、(1,0)、(1,3)。独立单图另核目标期刊实际栏宽。
**compose 排整页**。从零计行列，默认六列，每列 30 mm、每行 55 mm、行距 2.5 mm。在下例中 Fig1a、Fig1b 各 60 × 55 mm，Fig1c 为 120 × 112.5 mm，顶底齐平。
```json
{"op":"propose","kind":"compose","group":"Fig1","cells":[{"row":0,"col":0,"kind":"panel","panel":"Fig1a"},{"row":1,"col":0,"kind":"panel","panel":"Fig1b"},{"row":0,"col":2,"kind":"panel","panel":"Fig1c"}]}
```
可给 tracks.columns_mm 和 tracks.rows_mm。宽度精确匹配连续列宽之和。跨 k 行的高度加 (k−1) × 2.5 mm，三行共 170 mm。110 mm 双排仍按原高顶对齐。
分图自动定跨度，外部素材用 placeholder 和 col_span、row_span、note。空位省略，cells 传空数组清除该组拼版。整页按阅读顺序编号，包括中间空位。末尾全空行会裁除。
**import 合拢组会图**。在目标课题一次提交 `{"op":"propose","kind":"import","imports":[{"source_paper":"/path/to/meeting","panels":{"A":"Fig1a"},"sample_map":{"S0":"Control"}}],"journal":"nature","paper_config":{"palette":"control_plus_cobalt","samples":{"Control":{"label":"Reference"}}},"harmonize_style":true,"retarget_widths":true}`。每个来源写一项，可带 generation。映射均从旧到新，同图样品不能合并。核对 import_summary、frozen_only 及试样卡。需一并拼版时 batch 首步用 import，其后限 grid 或 compose。
## 复合提案和换刊
正文改稿和审稿回复分组独立审阅。要求先后独立审阅的步骤按顺序分次提交，每次采纳后先刷新 brief，再提交下一步。只有需要合并审阅、同时回退的操作才用一个 batch，steps 含 2–12 个按顺序执行的子提案。每步用 kind 指明 create、adjust、revise、replace、remove、rename、grid 或 compose。后续步骤可直接使用前面建好或改过名的分图。一次审定，整批回退。
```json
{"op":"propose","kind":"batch","steps":[{"kind":"rename","renames":{"Fig1a":"Fig2a"}},{"kind":"compose","group":"Fig2","cells":[{"kind":"panel","panel":"Fig2a","row":0,"col":0}]}]}
```
在灯箱内悬停查看采纳版的行号和读数，按 C 复制含分图、视图和图层的地址及数值。按住 Shift 拖动或点量尺。长度和分量按纸面毫米显示，只有匹配的线性物理量显示差值。松手或 Esc 清场。读数仅在本地前端提供。
全稿改投用 `{"op":"propose","kind":"retarget","target_journal":"wiley"}`。选填 panels 限定已有分图。默认只换未锁定的分图，核对测量摘要和拼版。遇到 locked_retarget_conflict 向作者说明具体锁图。单栏与通栏的内置换刊档位分别为 nature 88／180、wiley 80／170、acs 82.5／178、elsevier 90／190、house 60／180 mm。另核对目标期刊的投稿要求。
保持响应轴范围自动，原生测量可在有硬碰撞时留白或收边。显式固定范围和插图边距不会被改写。
## 绘图偏好与审定图配方
用 `sciplot_study_brief(scope="preferences")` 查个人、课题、领域和图种的默认设置及单图来源。个人默认、课题默认、领域、图种依次覆盖，单图显式指定优先。跨课题的偏好用 personal，本稿用 paper。scope 可省略，也可给 domain 或 rule_id。仅在本机工作台点采纳后生效，不得代点。菜单中的重置、撤销也先预览。
```json
{"op":"propose","kind":"preference","preference":{"level":"paper","scope":{"rule_id":"categorical"},"set":{"projection.points":false,"errorbar.color":"#222222","bar_panel_fraction":0.055}}}
```
24 项词表含上述三项。另有 marks（line、point_line、point）、line_width_pt、line.opacity、marker_diameter_pt（含描边的外径，pt）、marker.size_pt（旧半径字段）、marker.thin_factor（auto 或正整数）、bar.fill_opacity（0–0.45）、box.cap_fraction、errorbar.width_pt、frame_closed、offset_fraction、y_axis.ticks_visible、y_axis.label_visible、axis.minor_ticks_visible、legend.frame_visible、legend.location（inside-best 或四角）、inset.frame_closed、inset.background（transparent、white）。仅 defaults 可设 journal（house、nature、wiley、acs、elsevier）、palette（内置色板 ID）和 theme（default、enclosed、minimal、composition）。bar_panel_fraction 上限 0.4。已有图保持原样，明确要求同步时用 apply_to 指定分图名，只改期刊风格或主题用 revise，同步换栏宽和拼版用 retarget。隐藏散点仍交付全部复测值。用 `sciplot_panel_recipe` 只读查看已采纳的 panel。source_paper 可省略或给其他课题的绝对目录、最近课题名。按 binding_slots 逐个供应新数据，统计槽联合提供 summary 和 replicates，样品颜色取自当前课题。create 与 replace 都支持 clone_from。改投期刊需在克隆图的 overrides 同时设置 journal 和 panel_size。其余布局默认继承，仅在必要时用 overrides.views 按视图 ID 覆盖。数据相关标注需重新提供 decorations 或 annotations，避免沿用旧测量结论。
```json
{"op":"propose","kind":"replace","figures":[{"name":"Fig1a","clone_from":{"panel":"Fig1a"},"bindings":{"source:0":{"source":"prepared/curves.csv","x":1,"y":2,"sample_id":"A"}},"overrides":{"panel_size":"90x55"}}]}
```
## 增量重建与审定
- 标准表变更后调用 `sciplot_study_rebuild` 或发送 `{"op":"rebuild"}`。current 表示本轮无需重画。pending 会生成提案。locked_conflict 或 blocked 时先处理相应的锁或文件。
- statistics_pending 要核对 issues 的 panel、binding_id、method、upstream_bindings。外部拟合、KDE、箱线摘要和显著性桥由研究者复算。多视图按[派生结果复核](figure-authoring.md#派生结果复核)提交。有 review_with 且结果表单独复核时，先刷新上游。采纳后查 brief 的 statistics_pending，再对已核验的关联表单独提交 `refresh=[{"table":"表名","review":true}]`。采纳后查 brief 无漂移并用 study_rebuild 确认 current。
- 检查数据、单位、版面、layout_issues 与 soft_warnings。交给用户在 `sciplot_open_workbench` 或 `sciplot serve <目录>` 点击候选图放大。已有当前版时可并排或同尺寸卷帘对比。用 `sciplot serve --status` 查看后台服务，用户要求时用 `sciplot serve --stop` 关闭。设置 SCIPLOT_NO_BROWSER=1 禁止自动打开浏览器，SCIPLOT_NO_DAEMON=1 禁用自动守护。保留原 PDF、VSZ 和已编辑输出。不要代用户解锁、采纳、驳回或覆盖改稿。
- 遇到 project_conflict 重新读取 brief 和 impact。历史用 `{"op":"history"}`，以 history_id 提交 rollback 生成整份工程回退提案。历史保留最近 15 个采纳前的快照，不回写原始表。
## 外部计算证据
峰值提取、积分、单位换算等交给课题外部脚本。.derivation.json 专用于有 specimens 和 summaries 的统计结果。连续曲线、单条轨迹与逐点质控明细列为普通 CSV 输出，不编造重复试样或统计旁证。为 prepared/summary.csv 同时写出 prepared/summary.derivation.json。先在 raw/ 保留原件，在 scripts/ 保存实际执行的脚本，再用 register 一并登记原件、脚本、inputs 和汇总表 outputs。脚本不由 SciPlot 运行。
- 证据给 schema_version=1、quantity、unit、script_id、script_sha256、raw_inputs（每项含 raw_id、path、sha256）、method（title、formula、parameters）、specimens、excluded、summaries。摘要取文件实际字节的 SHA-256，推荐再给 output_sha256。可参考公开复现包的 scripts/summarize.py。
- 每条试样含 sample_id、唯一 specimen_id、value、布尔 included。可附 window 的 x_min、x_max、x_unit 和 trace_ref 的 panel、source。剔除须给 reason。每组 summaries 提供 sample_id、n、mean、sd、sem。只计纳入试样，至少两条，SD 使用 n−1，SEM 使用 SD/√n。直接绑定上下界时默认 SD，其他口径显式给 error_definition 为 SEM 或 min_max。
- 在灯箱点击柱子查看试样、剔除和哈希，Pin 模式另作批注。CLI 可发 `{"op":"derivation","panel":"Fig1a","target":"layer:bar:bars-A"}`。见 derivation_stale 时检查文件、重跑外部脚本、重新登记并提案复核，数据不变而仅证据变化也要 replace。证据自洽不能证明方法正确。
## 整稿核对
投稿前确认无漂移，用工作台或 `sciplot_study_milestone` 的 `{"action":"create","milestone_id":"R0","title":"初投"}` 永久封存审定稿。list 列出轮次，inspect 按 ID 核对。不可覆盖。返修时给账本传 `since_milestone="R0"` 和 baseline_sample，按 milestone_diff 逐一核对图号、样品及定量前后值。
交稿前和补实验后调用只读 `sciplot_manuscript_ledger`。例如 `{"op":"manuscript_ledger","baseline_sample":"A"}`。since_generation 可给历史工程摘要，省略时改数对照上次主动投稿导出。比较基线不存在时看 comparison_available。按 figure_mapping 和 sample_dictionary 查正文、SI 的旧图号、名称和个别覆盖。按 quantitative_facts 查单位、n、error_definition、对照差值、pct_change 和 fold_change。不要把 point_count 当试样数。零基线不报比例。逐条复核 cross_panel_consistency、impacted_by_recent_updates 和 drift。正文、图注和表格由外部 AI 对读。
## 交付
在工作台分图卡或灯箱复制 Illustrator 链接路径，用“置入 → 链接”引用 `figures/<图名>.svg` 或同名 PDF。采纳后原地更新，改名后需重新链接。旧工程用 `{"op":"sync"}` 补齐缺件。外部手改触发冲突时请先另存，只有用户明确选择“恢复标准输出”才会覆盖。用实体尺校准菜单中 50 mm 标尺，在灯箱和提案中切换“1:1 印刷”。
确认已采纳版本、无漂移、无待复核统计。用 Study 的 `{"op":"export","formats":["pdf","svg","tiff"]}` 生成 exports/submission/。至少一种矢量格式，TIFF 为 300 dpi。核对 plates/、图号、单位、Source Data.xlsx 与 Statistical_Reporting_Summary.md。用只读 sciplot_statistical_summary 或 {"op":"statistical_summary"} 预查统计声明。逐组核对 n、SD、SEM、IQR、检验和剔除，shown 只计展示量。未登记项向作者核实后再粘贴 Methods 和图注。单独导出用 source_data 和课题外未占用的绝对 output 路径。
在工作台选择“导出回复信图件”或发送 `{"op":"export_rebuttal"}`。可附加 `"compare_milestone":"R0","compare_panels":["Fig2a"]`，用当前图名指定要对照的分图。核对 exports/rebuttal/ 的拼版、独立图、300 dpi PNG、对比图与 Rebuttal Source Data.xlsx。再次导出会整包更新，需保留的上轮文件请先另存。
用 `{"op":"deliver","output_dir":"delivery","tiff":false}` 生成并复验整稿，保存 generation、verified 和 manifest_sha256。若已交付文件被编辑，保留改稿并换空目录。投稿只交审定图与源数据。internal/trace.xlsx、脚本、工程归档和审阅记录留在内部。
