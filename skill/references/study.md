# SciPlot 6.0.8 论文工作台

一篇论文对应一个目录。Codex、Antigravity、Claude Code 和 Cursor 都从同一份课题状态接手。先用 `sciplot doctor --json` 确认当前运行的是 6.0.8 版本。在课题目录内读取已有的 AGENTS.md，然后运行

```sh
sciplot study . --request '{"op":"brief"}' --json
```

先看 `context` 中的选中图、样品、`panel_notes`、`panel_pins` 和 `last_feedback`，再看置顶决策、`locked_panels`、`samples`、`grid`、`drift`、`untracked_files` 和待审方案。`status` 是 `brief` 的别名。请求可传行内 JSON、文件路径或 `-` 读取标准输入。请求内的数据路径相对课题根目录。

## 已有工程

直接打开 v1、v2 或 v3 工程。查看原图和单独导出数据无需迁移文件或重新绘图。在工作台的“导出与更多”中点“单独导出 Source Data.xlsx”。命令行可用 `sciplot study . --request '{"op":"source_data","output":"/absolute/output/Source Data.xlsx"}' --json`，输出需为课题目录外未占用的绝对路径。导出复用工程图例与分组，无法核对未偏移热流时会指出需要补充的观测列。

旧图的编辑沿用提案流程。对比历史原图和当前绘图结果后由用户决定。旧版调整提案可通过“按当前规则生成新提案”重新预览。首次保存修改会先在 `.sciplot/backups/` 校验带 UTC 时间戳的只读 ZIP，内含原 Paper.sciplot、study.json 与 SHA256SUMS，再原地提交。不要删除或覆盖这些备份。

## 开始新论文

仅新课题需要初始化。MCP 用 `sciplot_study_init` 指定 `paper` 绝对目录。已有课题用 `sciplot_study_switch`。也可通过终端初始化。在拟用的论文目录内执行

```sh
sciplot study . --request '{"op":"init","title":"力学性能研究"}' --json
sciplot serve . --no-open
```

`sciplot serve [目录]` 也可写为 `sciplot workbench [目录]`。不指定目录时打开最近的论文。默认监听 `127.0.0.1:47120`，端口已占用时自动换空闲端口，也可指定 `--port`。点标题选择最近十篇论文或输入本机绝对路径，同一服务上的其他标签页会一起切换。

把服务输出的本机地址交给用户在侧边栏或浏览器打开。省略 `--no-open` 可自动打开。服务运行时在其他终端继续操作。点图、锁定定稿、回车保存批注都会同步到课题。首次采纳建图方案时才生成唯一的 `Paper.sciplot`。

## 浏览与回退

在「分图」用方向键移动焦点，空格或回车打开灯箱，N 聚焦整图批注，L 切换定稿。按 / 搜索图号、样品、绘图规则或批注。窄屏点击右上角筛选按钮展开搜索和图组跳转。灯箱用左右键切图、Esc 关闭。触控板捏合以光标为中心缩放，也可拖底栏滑条。放大后双指滑动或拖动平移，点百分比回到 100%。捏合缩小到 105% 以内，松手会回到 100%。左右轻扫翻图，轻推后松手回弹。整图批注按回车或失焦保存，点 × 清除。锁定的分图不能移动或改动。

按 P 或点图钉进入批注模式，点图添加定点批注，回车保存，Shift + 回车换行。悬停编号可查看，点击可编辑或删除。`brief.context.panel_pins` 按分图名列出 `id`、`x`、`y`、`text` 和 `created_at`。点中矢量元素时，气泡顶部显示目标，`target` 标明 `series-…`、`axes`、`legend` 或 `inset`。横向向右、纵向向下，坐标相对于整个分图，左上角为 (0, 0)，右下角为 (1, 1)。筛选“待 AI 修改”可同时看到整图批注与定点批注。

`{"op":"context","selected_panel":"Fig1a","add_pin":{"x":0.7,"y":0.25,"text":"图例左移"}}` 添加一点。每次请求仅用一种操作。修改用 `"update_pin":{"id":"编号 ID","text":"新内容"}`，删除用 `"remove_pin":"编号 ID"`，清除该图所有点用 `"clear_pins":true`。用返回的 id 标识批注。采纳时只消解此次更新分图上的两类批注，回执中的 `resolved_annotations` 是消解总数。

待审对比可选「并排」或「卷帘」。窄屏双图上下排列。新增、移除或尺寸变化时仅支持双图。

已有工程每次采纳前，工作台在 `.sciplot/history/` 留下当时的压缩工程和图组信息，最多保留 15 条。首次建图前没有可恢复的工程。旧版本的采纳记录不会补建快照。在右上角菜单的“历史回退”中点分图名按需预览，核对历史快照与当前版的画面、参数差异。点“生成回退提案”，或先查询 `{"op":"history"}`，再用 `{"op":"rollback","history_id":"快照 ID","base_generation":"当前 generation"}`。提案以那次采纳前的整份工程为目标，包含之后所有修改的撤销，须经用户审核。

回退采纳时同样消解更新分图的批注，保留定稿锁、原件、脚本、标准表及交付文件。若表已变化，先处理漂移再交付。删除追加分图前工作台会核对现有 PDF 摘要。历史目录仅限本机使用，勿发给期刊。

在「拼版」双击已放入的图或点「放大批注」。翻页只遍历本页分图，关闭后回到原格。按 ⌘Z 或 Ctrl+Z 逐步撤销。点「导出本页」获得 SVG 和 PDF。单页文件是当次快照，后续修改后可再次导出。

更多 → 语言可选跟随系统、中文或 English。新工程投稿文件保存在 `exports/submission/`，单页优先复用当前投稿成品，缺失时输出到 `exports/plates/`，工程包为 `exports/Project.zip`。点「在访达中显示」直达成品。正式交付 `delivery/` 独立复验。


## 标准表增量更新

工作台检测到标准表变化会显示「一键增量重建」。如果已有对应提案，点「查看对比」。定稿锁和待复核统计需要研究者先处理。

在论文目录运行 `sciplot rebuild . --json` 或调用 `sciplot_study_rebuild`。仅数据变化的分图生成一次待审提案，未变化返回 `current`。遇到 `locked_conflict` 须请用户处理共享表的定稿锁。遇到 `statistics_pending` 须重新计算并显式复核派生结果。KDE、拟合或显著性层以 `derived` 声明方法、参数及从 1 开始的数据层序号。关联拟合表或其观测变化时，先复核拟合，再在同一次 revise 的 refresh 中提交观测表及带 `review:true` 的拟合表。投稿观测表排除拟合输出。采纳重建保留未处理的批注和 Pin，并同步刷新从该版本导出的未修改投稿文件。独立归档保留原版本。

## 登记与查影响

按以下五层维护来源。外部 AI 负责核对测量、单位和统计，SciPlot 仅登记脚本，不执行脚本。

1. `raw/` 存放仪器原件，保持只读。
2. `scripts/` 存放可复跑的清洗、换算和统计脚本，声明原件 ID 及输出路径。
3. `prepared/` 存放标准 CSV 或 XLSX 表，每张表使用稳定的 ID。
4. `Paper.sciplot` 保存受管分图，`figures/` 存放 Veusz 矢量 PDF。画廊与提案对比使用核验过的 PDF 光栅图，灯箱按 PDF 摘要复用内联矢量 SVG。
5. `delivery/source-data.xlsx` 用作投稿源数据表。内部追溯文件单独存放。

例如，放入原件和脚本后登记，再检查此次改动会影响哪些分图。

```sh
sciplot study . --request '{"op":"register","raw":[{"id":"test","path":"raw/tensile.csv","kind":"tensile"}],"scripts":[{"id":"clean","path":"scripts/clean.py","inputs":["test"],"outputs":["prepared/curves.csv"]}]}' --json
sciplot study . --request '{"op":"impact","raw_id":"test"}' --json
```

也可单选 `script_id`、`table`（表 ID 或 prepared 路径）、`panel` 或 `sample_id`。核对 `affected_scripts`、`affected_tables`、`direct_panels`、`review_panels` 和锁定范围。遇到 `raw_changed` 或 `script_changed` 先查明变化，核实并重算后才更新登记。`prepared_changed` 需要刷新。`statistics_pending` 需要复核外部统计及代表曲线对应关系。不得用重新登记或自动确认来消除未核实的提示。

独立分图可以引用 prepared 下不同子目录中的同名表。查询影响时给出完整相对路径，如 prepared/batch-1/curves.csv。具名表请继续使用稳定的 table ID。旧课题出现 ambiguous_prepared 时，逐图核实路径，将所有受影响的独立分图在同一份 revise 的 steps 中明确换表，等待采纳。不得根据文件名或摘要猜测归属。

首次调整和续期方案在采纳前都要复核当前分图的原件、脚本和标准表。遇到 project_conflict 时重新查看 brief 和 impact，解决漂移后再提交。

## 提交候选方案

所有建图、改图、换表和图组调整都用 `propose`。勿直接写工程、PDF 或 .sciplot/。建议把最新 `brief` 返回的 `generation` 作为 `base_generation`。第一张表含 Sample、Strain (%)、Tensile stress (MPa) 三列且样品为 A 时，可将下面的请求保存为 create.json。

```json
{
  "op":"propose","kind":"create","title":"加入拉伸曲线","agent":"AI","grid_target":"Fig1",
  "paper":{
    "samples":{"A":{"color":"#315B78","marker":"circle"}},
    "tables":{"curves":{"source":"prepared/curves.csv","samples":["A"],"layout":"records"}}
  },
  "figures":[{"name":"Fig1a","rule_id":"tensile_curve","table":"curves","panel_size":"60x55"}]
}
```

运行 `sciplot study . --request create.json --json`。追加分图也用 create，沿用已有样品定义。更多表结构见[一篇论文一个工程](linked-paper.md)。用户采纳后可按需选用下列独立请求。

```json
{"op":"propose","kind":"adjust","title":"加宽并加参考线","edits":{"Fig1a":{"panel.size":"120x55","panel.reference_lines":[{"axis":"x","value":1.5,"line_style":"dashed"}]}}}
```

```json
{"op":"propose","kind":"revise","title":"刷新拉伸数据","refresh":[{"table":"curves","source":"prepared/curves.csv"}]}
```

```json
{"op":"propose","kind":"revise","title":"统一样品配色","profiles":[{"sample_id":"A","color":"#206D88","marker":"square"}]}
```

```json
{"op":"propose","kind":"grid","title":"调整图组","grid":[{"id":"Fig1","title":"Figure 1","panels":["Fig1a"]},{"id":"Fig2","title":"Figure 2","panels":[]},{"id":"SI","title":"Supporting Information","panels":[]}]}
```

独立分图换数据用 revise 的 `panel` 加 `prepared` 对象。关联表整表刷新，统计表仅在实际复核后才可加 `"review":true`。多项返修可使用[批量步骤](transaction.md)。图组列表须完整，每张图出现一次。拼版按原尺寸占格，默认 90、150 mm 各占 3、5 格。期刊栏宽和行高可用毫米小数。

## 拼版

先用 `brief` 的 `scope=full` 核对图组 ID、分图与现有 `plate`。在「拼版」里点选空格，合并或对半拆分。把中间一格拆成两半，分别与左右两格合并可得 90 + 90 mm。分图可点击放入或拖入。外部图用占位。每次人工编辑即时保存，「撤销」恢复上一步。AI 通过 `compose` 提交待审提案。

行距 2.5 mm，三行整页 180 × 170 mm。跨行图顶对齐，保留 110 mm 原高。导出裁掉末尾全空行，其余每格依阅读顺序编号，包括空白与占位。默认网格仅放右下角时编号为 i。

AI 用 `sciplot_study_propose`，CLI 用以下完整图组布局示例，按实际图号替换。行列从零开始，默认每列 30 mm，每行 55 mm。可在 compose 中与 cells 同级指定 `"tracks":{"columns_mm":[33.125,89.375,48.75],"rows_mm":[54.75]}`，按连续列宽与行高之和精确放入分图，槽位不合则拒绝。省略 tracks 沿用本组设置，空对象恢复默认网格。保存后每张拼版都有完整的 columns_mm 和 rows_mm。省略行高时 auto_rows 标记允许在工作台加减行。缺省位置补空，每张图只能用一次。分图省略跨度，外部占位用 `col_span` 和 `row_span`。

```json
{"op":"propose","kind":"compose","group":"Fig1","cells":[
  {"row":0,"col":0,"kind":"placeholder","col_span":6,"note":"流程示意图"},
  {"row":1,"col":0,"kind":"panel","panel":"Fig1a"}
]}
```

采纳或驳回后删除候选目录。`{"op":"sync"}` 同步分图并清理未引用的预览缓存。手工改过的分图 PDF 会阻止打开或采纳覆盖。先将手工版本另存到工程外，再按需用 sync 恢复审定稿。`{"op":"gc"}` 清理历史已决候选、孤立 PNG 和 SVG 缓存。采纳时只移除有记录且校验一致的旧分图，保留未登记的外部素材。

## 审核与交付

- `{"op":"context"}` 读取焦点。可传 `selected_panel`、`note`、`selected_sample` 或 `decisions:[{"id":"d1","text":"保留原始单位","pinned":true}]`。用户可用 `lock` 或 `unlock` 指定图名。遇到 `panel_locked` 停止改动相关分图，勿自行解锁。
- `{"op":"proposals"}` 查询方案。多个候选可并存。请用户对照旧图、新图、差异和警告后自行采纳或驳回。相应操作为 `accept` 或 `reject` 加 `proposal_id`，驳回可带 `reason`。若报 `project_conflict`，重新读取 brief 后基于新版本提案。
- 用 `brief` 检查漂移和未登记文件，按需查 `impact`。右上角「导出投稿文件」或 `{"op":"export","formats":["svg","pdf","tiff"]}` 将审定稿写入 `exports/submission/`。在工作台导出后，点「在访达中显示」打开目录或定位工程包。至少选一种矢量格式，TIFF 为 300 dpi。`plates/` 中是已拼整页，外部占位在独立参考层。整页小写角标沿用论文的 `font.family`，字号为 `font.size_pt + 1`，加粗并避开长纵轴标题。`Source Data.xlsx` 直接汇总工程中已绑定的绘图数据，每个分图对应一个工作表，与 `figures/` 的编号一致。每组按实际观测列数展开，表头用图例名和带单位的物理量。重复值按样品和条件分列。独立视图横向并排，块间空一列，数据从同一行开始。放大同一数据只保留一份。`{"op":"export","archive":true}` 另存 `exports/Project.zip`，含工程、拼版、标准表、矢量图和源数据工作簿，仅供协作。
- 遇到 `submission_missing` 时先检查缺失清单。经用户确认，在原 `export` 或 `accept` 请求中加 `"restore_missing":true` 可补齐缺失项。恢复时保留原有投稿格式，打包工程不改投稿目录。已有文件被手工修改时仍会停止，请先保留改稿。
- 核实整稿后运行 `sciplot study . --request '{"op":"deliver","output_dir":"delivery","tiff":false}' --json`。核对返回的 `verified`、`generation` 和 `manifest_sha256`。交付会立即复验。默认规格也可用 `sciplot manuscript --request Paper.sciplot --verify delivery --manifest-sha256 DIGEST --json` 独立复查。保留包外摘要。原交付内容有人工修改时请换空目录。
- 投稿前在 Illustrator 中放入外部素材并隐藏占位层。仅外发审定图与纯数据表。勿外发 `internal/trace.xlsx`、脚本或整个课题目录。

## 标准 MCP

运行 `sciplot connect --print` 检查握手并预览配置。`sciplot connect --client codex` 合并本机设置，也支持 claude、cursor、antigravity 和 all。stdio 参数为 `["mcp"]`，默认使用最近活动论文。传 `paper` 可指定绝对路径、目录名或唯一标题。显式传目录启动 `sciplot mcp .` 可固定初始论文。工作台同时提供 `POST http://127.0.0.1:47120/mcp`。

支持 MCP Apps 的宿主可打开 `ui://sciplot/workbench.html`。先读 `content` 摘要，再按需解析 `structuredContent`，其中 app.thumbnail 是轻量预览。宿主决定哪些内容送入模型。`sciplot_app` 仅供嵌入页面回调。服务支持逐行 JSON-RPC 2.0 与 Content-Length 消息。工具参数省略 op。

| 工具 | 用途 |
| --- | --- |
| `sciplot_study_brief` | 默认 focus，网格与样品清单传 `scope=full` |
| `sciplot_study_list`、`sciplot_study_switch` | 查询最近论文、切换当前论文 |
| `sciplot_open_workbench` | 嵌入分图、批注、拼版和审定 |
| `sciplot_panel_crop` | 指定 panel 与归一化 box 数组 [左, 上, 右, 下]，按需看局部图 |
| `sciplot_study_impact` | 查询依赖和锁定范围 |
| `sciplot_study_register` | 登记原件和脚本 |
| `sciplot_study_propose` | 提交候选，等待用户审核 |
| `sciplot_panel_inspect` | 按 panel 读轴、图例与系列，可传 `"watch":{"s1":[{"i":0}]}` 抽查坐标 |
| `sciplot_rules_catalog` | 默认返回索引，category 筛选，query 或 rule_id 查询契约 |

## 出版风格

新论文用 `paper.theme` 指定风格。MCP 建图时将论文配置放在 `paper_config`。全稿换版提交 `{"op":"propose","kind":"revise","theme":"enclosed"}`。定稿锁仍有效。三套内置风格均保留 7 pt 轴标、6 pt 图例和原物理区域。

| 风格 | 轴框与刻度 | 轴线 / 主线 | 色板 |
|---|---|---|---|
| default，别名 sciplot | 开放，朝外 | 0.8 / 1.0 pt | 对照组优先 |
| enclosed | 全框，朝内，镜像 | 0.75 / 0.95 pt | Paul Tol Bright |
| minimal | 开放，朝外，无次刻度 | 0.75 / 0.9 pt | Okabe-Ito |

把以下示例保存为 `~/.sciplot/styles/lagoon.json` 后用 `theme="lagoon"` 选用。名称使用字母、数字、下划线或短横线。`extends` 指定一套内置风格，禁止递归继承。采用带点的扁平键。还可覆盖 `axis.frame_sides`（bottom、left、right、top 布尔值）、`axis.auto_mirror`、`axis.line_width_pt` 和 `font.family`。柱、箱填充及描边从主色派生。自定义契约按摘要随工程存储，外部文件的后续编辑不改变已存分图。

```json
{
  "extends": "enclosed",
  "palette.colors": ["#253048", "#008883", "#D65A32", "#8052AC", "#85992B", "#9C415A", "#4482AE"],
  "axis.outer_ticks": true,
  "axis.minor_ticks_visible": false,
  "line.width_pt": 1.15
}
```

## 多视图与二维原语

查 `sciplot_rules_catalog` 的 `multi_view`。在 `figures` 内给出一个分图，使用 `panel_size`、`bindings`、`views`。`views` 是可组合的主入口。每个视图声明 `id` 以及 `placement`。网格的 `row` 和 `column` 从 0 起算。内嵌给出 `parent_view`、`anchor`、`size_mm`。固定位置测一次，自动定位整图最多四次。需要复用父图数据时用 `zoom`。表放在 prepared，脚本放在 scripts。先核对 plan 输出的毫米净距、样本和图例，再带上 plan 回执执行 draw。工作台以提案方式审阅。

以下声明使用列名引用，标准表分别保存离散轮廓和有向线段。

```json
{"name":"Fig1a","panel_size":"120x85","bindings":{"area":{"source":"prepared/area.csv"},"link":{"source":"prepared/link.csv","x_quantity":"X","y_quantity":"Y"}},"views":[{"id":"map","layers":[{"binding_id":"area","mappings":{"x":"X","y":"Y","group_id":"Group","ring_id":"Ring","order":"Order"},"marks":["polygon"]},{"binding_id":"link","mappings":{"x0":"X0","y0":"Y0","x1":"X1","y1":"Y1"},"marks":[{"type":"segment","arrow":"end","head_length_mm":1.8,"head_width_mm":1.2}]}]}]}
```

- 普通 `polygon` 从当前色卡取同色轮廓与填充。默认主题为 `control_first_bright`，填充不透明度为 0.34，`style.fill_opacity` 允许 0 至 0.45。图内样本可省略 `color`，优先沿用论文已登记的样本色，其余按样本声明顺序取色。无样本时按可见图层顺序取色。连续场仍用数值色阶。
- 面的每组首环为外边界，其余为孔。单环可省 ring_id，单组可省 group_id，省 order 时沿用源行序。点、线、面和逐行 text 可分层。`overlay_of` 只引用同一视图中层序更低的可见绑定。计算所得顶点另列 `derived.inputs`、`method` 与 `params`，原始观测可在 `visible=false` 层保留。脚本归档后不会自动执行。布局坐标指定 `space=layout`，须无量纲。
- `coordinate.kind` 取 ternary、polar 或 radar，分别绑定 `a/b/c`、`theta/r`、`spoke/value`。分别给出三项 labels、角度 unit 与 radius、顺序 axes 和每轴的单位、方向、上下限。同一 `coordinate.scale_id` 绑定语义兼容的分量尺度。普通视图与 heatmap 的共享用 `share_scales`，如 `{"axis":"x","views":["map","top"],"align":true}`。色阶复用须声明相同 `color_scale_id`。共享样本色和图例用 `samples` 和 `shared_legend`，选择 `anchor_view` 与 `location` 或单独的 `cell` 行列。三元、极坐标和雷达图的内嵌位置相对于父视图单元，其余视图相对于净绘图区。在三角形角落、圆盘外和标量场空区放置内嵌仍要避开坐标轴、文字与图例。零值单元受保护。
- 第三方渲染结果作为 `assets` 登记，每项给出 source、provenance，可附 sha256。视图使用 `kind=media_view`、`asset_id` 和可选的 `width_mm` 或 `height_mm`。原图按纵横比放置，PNG、JPEG、单页 TIFF 需使用灰度或 RGB 显示稿，检查低于 300 dpi 的预警。静态 SVG 使用 viewBox 和内联几何，禁止外链、脚本、字体依赖和嵌套图像。单个文件上限 64 MiB，SVG 上限 8 MiB，光栅最多 4800 万像素，工程解压后上限 256 MiB。
- 标尺依赖资产的 `calibration`，如 `{"units_per_pixel":0.05,"unit":"µm","evidence":"标定记录编号"}`。视图可给 `"scale_bar":{"length":10,"unit":"µm","at":[675,690],"color":"#ffffff"}`。锚点以定向后图像左上角为原点，SVG 按 viewBox 单位。`annotations` 中 text 和 segment 各给 id、所属资产 target、color 及位置。印刷 DPI 只衡量分辨率。

## 组合绘图

按 `rule_id=composite_plot` 检索语法。每层可覆盖 source、x、y、label、sample_id，使用已经处理好的数值列。line、scatter、fit、bar、box 使用原始观测或外部准备的结果。fit 只显示外部拟合曲线，box 需额外提供每组外算摘要。band 和 errorbar 的 low、high 是绝对上下界。region 与 rule 的 axis 取 x 或 y，annotation 的 at、arrow_to 使用数据坐标。示例需要已经存在的标准表。

```json
{"op":"propose","kind":"create","figures":[{"name":"Fig1a","rule_id":"composite_plot","source":"prepared/run.csv","x":"Time","y_label":"Signal","layers":[{"type":"line","y":"A"},{"type":"scatter","y":"B"}],"inset":{"position":"top-right","x":[1,2],"y":[3,5],"highlight":true}}]}
```

下列 composite_plot 简写每次选择一种分框，需要组合时使用上面的 views。放大窗可改用 box [左, 上, 宽, 高] 的比例框。共享轴用 `"stack":{"share":"x","facets":[{"layers":[1],"weight":7},{"layers":[2],"weight":3}]}`，以 1 起算的数据图层序号划分 2 到 4 个分面。share 为 y 时左右排列。断轴用 `"axis_break":{"axis":"y","range":[20,60],"weights":[1,2]}`，比例按数值从低到高。原始观测保留在投稿表。

放大分图时优先读取校验通过的原 SVG，缺失时按当前缩放与屏幕像素密度查看原 PDF。浏览不重绘、不写回工程。仅在已有有效 SVG 时显示 SVG 下载链接。整稿交付同时核验 `figures/*.pdf`、`figures_svg/*.svg`、数据表和清单。Illustrator 中可按样品、坐标轴、图例和放大窗独立编辑，保留原文件作核验依据。

## 出版排版

优先采用 60 × 55、90 × 55 或 120 × 55 mm，两排可用 120 × 110 mm。期刊栏宽或科学布局确有需要时再指定其他尺寸。优先用当前契约的 `palette.colors` 和 `fill.opacity`。在 `sciplot_study_propose` 的结果与工作台「排版提示」中核对画幅、字号占比、颜色来源、填充和光栅 DPI。`soft_warnings` 按分图名列出有提示的分图，采纳后可用 `sciplot_study_brief` 查看。提示含义见[绘图协议](dialogue.md)。提示不改变 `layout_ok` 或交付校验。有意留白或期刊指定配色可以保留并说明原因。

新图先定区域。60 × 55 mm 单栏轴框从左 14、上 5.5 mm 起，宽 41.5、高 38.5 mm。120 × 55 mm 曲线框宽 101.5 mm，右栏对比图保留单栏框。雷达图优先选 120 × 55 mm，左右各 60 mm，右侧两列需使用短标签。四联剖面图选 180 × 55 mm。当前工程按所存契约和摘要回放，旧版本工程需重绘。

深色柱面的默认误差棒仅在柱内对比不足时反白，手动指定颜色会保留。出现 low_errorbar_contrast 时核对实际 PDF。sub_stroke_bar 表示柱段比描边更小，按数据原高显示。不要为了分辨测量值而移动、放大或删除它们。自动线图图例会避开参考线，边缘候选都放不下时最多再调整一次自动量程。仍有 legend_clearance 提示时先缩短图例或改用更宽面板。固定刻度使用非空递增列表，恢复默认请传 auto。

- 线宽和误差棒默认 1 pt，轴线 0.8 pt。数据点、试样、均值、雷达和图例按同一个 4 pt 外径圆等面积换算。显式 `marker_size_pt` 是描边中心的半径。标题与刻度 7 pt，图例、图内角标、雷达文字 6 pt。柱外宽最多 2.70 mm，同色系描边 0.70 pt 内收，只有自由端使用圆角。箱线图箱体外宽上限 6.5 mm。
- 自动量程按毫米留白，固定端点和显式留白优先。线性轴相邻主刻度间有一个次刻度，对数轴完整十倍区间内优先保留 2、4、6、8，主刻度不重复。刻度区间之外不补残段。
- 图例与轴、数据的墨迹净距下限分别为 1.8、1.5 mm。出现 `legend_clearance` 时复核文字和误差帽位置，可在建图时精简条件名、调整图例列数、加大画幅或预留纵轴空间。末刻度可以低于上限。对称宽图上方留空时可自动居中。重合的同级曲线优先把深色画在上面，保留图例顺序。
- 多样品双条件线图使用 `"legend_mode":"layered","condition_title":"Condition"`，条件值可通过 `condition_labels` 缩写。联合 `connect` 和 `show_values` 时，颜色表示条件，符号表示样品。均值点与试样点共用 4 pt 等面积基准，底层试样点横向偏移不超过 0.14 个分类槽。使用 `"mean_marker":false` 可保留均值线、误差棒与底层试样点，隐藏均值符号。
- 性能比较图可用 `"group_order":["This work","Comparison"]` 排序。概览时可传 `"group_styles":{"This work":{"color":"#3568C0","marker":"circle"}}` 指定大类符号。对照默认使用淡实填、深色描边。
- 多样品 records 剖面图可在 `slope_map` 或关联的 `heatmap` 面板指定 `"facet":"horizontal","panel_size":"180x55"`，保留实际采样间隔，各分面共享横坐标范围和同一色标。通过 `sciplot rules --json` 查询 `field_palettes`，默认 `viridis`，备选 `sciplot_cividis`、`grayscale`、`blue_white_red`。在面板声明 `"field_palette":"grayscale"`，或使用独立名称和有序实色节点，如 `"field_palette":{"id":"study_scale","colors":["#143166","#00B583","#FFE760"],"reverse":false}`。色域另用 `color_range` 指定。色阶和内容摘要随图保存。相邻同色色块合并绘制，保留原始测点。

- 分组柱、堆叠柱的条件图例自动使用所有样品的色带。用 `condition_labels` 把原始条件值映射到简明的图例文本。双条件 × 多样品的线图可加 `"legend_mode":"layered"`，用条件色带和样品色线分两层显示。
- `performance_comparison` 支持 `legend_mode` 为 `overview` 或 `detail`。概览按样品的 `group` 合并。详细模式按配方合并本工作，保留每种文献材料的独立符号。文献样品需声明 `"role":"reference"`。
- 跨配方趋势用 `"marks":"point","connect":true`。同一条件的线、点与误差棒共用颜色。加 `show_values:true` 展示底层单试样，`point_labels:true` 为每个配方标一次名称。绝对上下界用 `"marks":"point","bounds":["Low","High"]`，不能混入标准差列。
- records 曲线可用 `"segment_column":"Region"` 指定区段列。中间连续的 model 测点用实线，两端 extension 以虚线接到模型边界。用 `corner_label` 标注样品。组图需要同一高度时，在各面板指定相同的 `y_limits` 数组，须包含全部测量与不确定度。
- vGP 默认为点线图。每条曲线至多 25 个实测点时默认全部保留，完全重合的点可共用一个符号。更密的曲线按实际弧长和横向覆盖分段，轮流分配标记，显式 marker_every 仍优先。柱状图从零起，箱线图按实测范围自动留白。

## 关联分图

在 `paper.samples` 声明实验配方与对照。默认 `role="sample"`，文献对照使用独立 ID、`role="reference"`、`group`、短 `label`、全文献材料名 `material`、颜色和符号。不同材料请分开登记。`performance_comparison` 与雷达图共用分组图例。

- 雷达使用 `layout="records"`，一行一个 Sample，其余列按量名和单位命名。必须提供 3 至 8 个有序轴，外侧为较优端。本工作声明 `role="sample"` 用实心，对照声明 `role="reference"` 用白心。默认配方需要完整且闭合，对照允许缺测、只画点。可在样品下独立声明 `"radar":{"allow_missing":true,"connect":false}` 表示本工作稀疏数据。禁止缺测闭合、补零和超出量程。用 inspect 的 `performance_axes` 和 `physical_values` 核对原值。
- 分类表按 Sample 聚合横轴。用 Condition 列与 `conditions` 选择各条件，用 Component 列与 `components` 指定由下至上的组分顺序。例 `{"name":"Fig2a","rule_id":"crystal_mass_fraction","table":"fractions","components":["A","B"]}`。绝对区间额外指定 `"bounds":["Low","High"]`，上下界与主值的表头单位相同。补图可用 `"evidence_for":"Fig2a"` 将区间附在同规则正文图的数据块后。
- 在一配方一条件一个点的面板上，用 `"connect":true` 按条件跨配方连线。点图可选 `"point_labels":true`。分类汇总用 Statistic 列给出 value、mean 和样本 sd。选 marks 为 point 或 bar，配 `"show_values":true` 显示单试样。分类统计和箱线图可用 review_with 绑定上游代表曲线。
- 对数轴仅用于全正值。流变图可显式传 x_scale 或 y_scale。每组的 series_role 可用 masked 或 flagged 画孤立灰点，fit 画虚线，baseline 画灰色虚线。分组必须明确指定相应的测量子集。
- 采纳后检查 `renewed` 与 `renewal_conflicts`。无关的 adjust 在分图、表、样品、图组与锁定状态均未变化时保留原 ID，重绘后仍需人工采纳。冲突项请重新读 brief。

以下雷达示例要求 performance 表包含 Sample、Density (g cm⁻³)、Strength (MPa)、Strain (%)，并在表配置中列出样品 ID。

```json
{"name":"Fig3b","table":"performance","rule_id":"performance_radar","panel_size":"120x55","axes":[{"name":"Density","unit":"g cm⁻³","direction":"lower_is_better","scale_min":0.5,"scale_max":1.5},{"name":"Strength","unit":"MPa","direction":"higher_is_better","scale_min":0,"scale_max":100},{"name":"Strain","unit":"%","direction":"higher_is_better","scale_min":0,"scale_max":50}]}
```
