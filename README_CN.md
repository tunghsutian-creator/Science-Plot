<h1 align="center">SciPlot 15.4.0</h1>

<p align="center">SciPlot 是面向 AI 智能体的发表级科研绘图引擎与本地工作台，按毫米锁定印刷尺寸，原生核验数据与净距，交互审图后一键导出可编辑的分层 SVG、PDF、可追溯的 Source Data 与统计声明。</p>

<p align="center"><a href="README.md">English</a> · <a href="#快速上手">快速上手</a> · <a href="#能力图鉴">能力图鉴</a> · <a href="docs/assets/atlas.zip">复现包</a> · <a href="docs/assets/showcase_plate.svg">分层 SVG</a> · <a href="docs/assets/showcase_plate.pdf">整页 PDF</a> · <a href="docs/assets/Source%20Data.xlsx">Source Data</a> · <a href="docs/assets/Statistical_Reporting_Summary.md">统计声明</a></p>

<p align="center">
  <img src="docs/assets/badge-macos.svg" alt="macOS · Apple silicon">
  <img src="docs/assets/badge-mcp.svg" alt="MCP · MCP Apps">
  <img src="docs/assets/badge-vectors.svg" alt="Layered SVG · PDF">
  <a href="LICENSE"><img src="docs/assets/badge-license.svg" alt="GPL-2.0-or-later"></a>
</p>

<p align="center">
  <a href="docs/assets/showcase_plate.png"><img width="61%" src="docs/assets/showcase_plate.png" alt="七张合成数据分图，按原始印刷尺寸拼版"></a>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/workbench-zh-dark.png">
    <img width="37%" src="docs/assets/workbench-zh-light.png" alt="本地工作台中的十二张分图、两条待改意见和已锁定的谱图">
  </picture>
</p>

<p align="center"><sub>Composite Films · 全部使用合成数据 · 四种填料含量 · 整页 180 × 170 mm</sub></p>

## 为什么选择 SciPlot？

| 任务 | 常见的 AI 绘图脚本 | SciPlot |
| :--- | :--- | :--- |
| 印刷尺寸 | 缩放成图，再核对字号。 | 先定毫米尺寸，拼版时字号和线宽保持原值。 |
| 科学核验 | 对照输入表目测成图。 | 逐点回读、检查文字碰撞，用冻结数据复现图面。风格偏离单独提示。 |
| 视图组合 | 手动调整各图坐标与位置。 | 数据、标度和图例分别绑定，点、线、线段与多边形可自由组合。 |
| 审图交付 | 来回发截图、核对文件版本。 | 定点批注、对比提案、锁定定稿，图件与观测数据一并导出。 |

## 能力图鉴

点击分图查看分层 SVG。在本地打开[图鉴](docs/index.html)，可逐图查看绘图请求。

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/tension.svg"><img width="100%" src="docs/assets/tension.png" alt="四条拉伸曲线与透明底剥离力内嵌图"></a><br>
      <strong>两项测量，共用图例</strong> · <sub>90 × 55 mm</sub><br>
      内嵌柱图用相同颜色标出各组 29 次剥离测试的均值 ± SD。
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/spectra.svg"><img width="100%" src="docs/assets/spectra.png" alt="四条等比例纵向错位的光谱"></a><br>
      <strong>错位叠谱</strong> · <sub>90 × 55 mm</sub><br>
      四条谱线沿用同一强度尺度，浅色带标出峰位移动的区间。
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/rheology.svg"><img width="77%" src="docs/assets/rheology.png" alt="复黏度与角频率"></a><br>
      <strong>频率扫描</strong> · <sub>60 × 55 mm</sub><br>
      角频率跨四个数量级，双对数坐标呈现复黏度变化。
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/violin.svg"><img width="77%" src="docs/assets/violin.png" alt="小提琴轮廓、箱线、中位点和原始散点"></a><br>
      <strong>从原始点到分布</strong> · <sub>60 × 55 mm</sub><br>
      每组的 29 个原始值排在密度轮廓旁，内部箱线标出四分位数和中位数。
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/ternary.svg"><img width="100%" src="docs/assets/ternary.png" alt="三元图与角落的雾度子图"></a><br>
      <strong>三元坐标</strong> · <sub>90 × 55 mm</sub><br>
      雾度统计图放在三角域右上方，避开三条组成路径及轴标。
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/assets/scan.svg"><img width="100%" src="docs/assets/scan.png" alt="合成球晶形貌与线扫强度"></a><br>
      <strong>标定媒体</strong> · <sub>90 × 55 mm</sub><br>
      模拟偏光显微图叠加原生 25 µm 比例尺，右侧保留线扫的全部 800 个点。
    </td>
  </tr>
</table>

<details>
<summary>展开第二页 · 热图与双边际分布、流向图</summary>

<p align="center">
  <a href="docs/assets/marginals.svg"><img width="65%" src="docs/assets/marginals.png" alt="双边际求和曲线与热图对齐，色条独立排布"></a>
  <a href="docs/assets/ribbons.svg"><img width="32.5%" src="docs/assets/ribbons.png" alt="三个分组间的五条流带"></a>
</p>

120 × 55 mm 热图与两条求和曲线分别共享横纵标度，色条独立排布。60 × 55 mm 流向图用五条流带表示三个分组之间共 16 个单位的转移。

</details>

[损耗因子曲线](docs/assets/damping.svg) · [第二页 PDF](docs/assets/coordinate_plate.pdf) · [分层 SVG](docs/assets/coordinate_plate.svg)

### 从逐件测量到性能图谱

[![强韧权衡图、阶梯倍率与变温光谱](docs/assets/response_plate.png)](docs/assets/response_plate.pdf)

- [图 3a](docs/assets/tradeoff.svg) 的两轴取自每组同一批 5 个拉伸试样，横纵误差线均表示样本标准差。颜色表示填料含量，气泡面积表示比吸收能（SEA）。可在工作表中逐一比对两组观测列的试样编号。
- [图 3b](docs/assets/steps.svg) 将每次记录的倍率保持到下一次测量，源表保留全部 10 条记录。
- [图 3c](docs/assets/temperature.svg) 用一根连续色条表示 12 个温度，虚线框与引线标出弱峰的放大区间。

[第三页 PDF](docs/assets/response_plate.pdf) · [分层 SVG](docs/assets/response_plate.svg)

让 AI 读参考图，用 `sciplot_rules_catalog(archetype=...)` 查画法，把十六进制色值数组交给 `paper_config.palette`。比较多条件或区间时可选 `grouped_bars`、`span_bar` 或 `dumbbell`。使用 `raincloud` 时附上实测试样、箱线汇总和外部计算的密度表。矢量场可用 `quiver_field` 加物理比例尺。

每页末行都能对照原表核实测量值。[垂幕叠谱](docs/assets/waterfall.svg)和[响应曲面](docs/assets/surface.svg)保留三维坐标。[反应路径](docs/assets/pathway.svg)比较两种催化剂的能垒，[机械能流向](docs/assets/alluvial.svg)核对中间节点守恒。[六张分面](docs/assets/facets.svg)中的灰色参照线不计入观测数。

## 工作流程

1. **从课题开始。** 即使只画一张图，也让 AI 新建课题或读取已有课题摘要。审阅提案时核对尺寸、色板、填充和分辨率提示。局部增删视图、图层或改样式用 `adjust`，更新数据用 `revise`。
2. **在工作台审图。** 点击候选图可放大到 400%，用 Pin 点选或框选批注。已有当前版时可并排或卷帘对比。换图种或重做整图用 `replace`，删除分图用 `remove`，改名或交换图号用 `rename`。逐项采纳或拒绝，定稿后锁定。
3. **拼版与投稿。** 按 30 mm 列网格或期刊指定栏宽排版。120 × 112.5 mm 跨行图与两行 55 mm 分图及 2.5 mm 行距齐平。导出分层 SVG、PDF 和 `Source Data.xlsx`。小提琴图工作表保留 116 个观测值，排除密度轮廓顶点。

灯箱内悬停查看冻结读数和原始行号，按 **C** 复制测点与地址。按住 **Shift** 拖动可测量纸面毫米距离。同量纲、同物理量的线性轴另显示数据差值。

将 2–12 步建图、修改和拼版合入单个 `batch`，一次采纳，整批回退。用 `retarget` 改投期刊并核对冻结表摘要。发生实测碰撞时，渲染器可微调自动端点和边距。显式轴限和分图锁始终生效。

## 在图面上核对证据

- **检查校样。** 提案传 `return_preview=true`，或在审定前调用 `sciplot_proposal_preview`。核对返回比例。强峰压扁弱信号时，保留全谱并添加局部放大图。优先使用内置色板。色觉与灰度提示分列，供作者审图，均不会改变曲线图元。
- **比较文献。** 用 `series_role="literature"` 标记文献点并保留出处列。包络多边形由外部脚本提供，用 `point_labels` 安排引线，用 `iso_line` 在双对数轴上标注等比线。
- **对齐实验。** 用 `orientation="vertical"` 让电压曲线与热图共用时间纵轴。组分演变可用 `stack_bars` 配连接带。开启 `composition_100` 后逐柱核对总和是否在 99.85–100.15% 内，保持各组分实测值。

## 从测量到审稿回复

- **物理坐标与谱图。** 用 `coupled_x` 从实测横轴换算顶轴。两个独立物理量采用上下共享横轴的分面。用 `reference_tracks` 放标准卡，用 `peak_callout` 标实测峰。参考条码不计入实验样本和源数据表。
- **并排比较。** 用 `paper_config.scale_groups` 同步独立分图的量程与刻度，用 `color_groups` 同步色阶。重测扩大范围时一起审阅联动图。已锁定的定稿图会阻止冲突更新。
- **印刷与置入。** 校准屏幕标尺后切到 1:1 印刷视图。在 Illustrator 选择链接置入 `figures/<分图>.svg` 或同名 PDF。每次采纳同步刷新两份文件。外部手改稿需另存，再恢复标准输出。
- **同行评审。** 用 `sciplot_study_milestone` 封存定稿，每次投稿使用新标识。用 `sciplot_manuscript_ledger` 传入 `since_milestone="R0"` 与对照样品，核对图号与数值变化。回复图放入 `rebuttal` 组，工作台单独导出至 `exports/rebuttal/`，可附左右对照校样及独立工作簿。正式投稿工作簿不含回复图。

## 核对图上每个数字

SciPlot 15.4.0 的七个领域包提供 57 条规则。建图前用 `sciplot_table_inspect` 预检表格，通过 `sciplot_rules_catalog` 查契约。自定义包放在 `~/.sciplot/domains/`，用过的定义随工程冻结。Nature、Wiley、ACS、Elsevier 的版面规格与绘图样式分开设置。v5 样式快照沿用 VisualTheme v4 文件格式。投稿前请另行核对目标期刊的最新要求。

- **选图。** 所有内置色板默认用实线绘制实测曲线。拉伸曲线、光谱等连续轨迹默认不加点标。流变与 DMA 频扫、温扫使用稀疏点线。汇总柱图默认只带误差棒，明确要求才叠散点。查看分布时优先用箱线图叠散点。
- **核对原始记录。** 查看 `unresolved_units`。表头为密度等已知物理量且原表缺少单位时，须对照仪器记录核实默认单位和量级。Mass、Modulus 等泛称缺少单位时，请对照仪器记录从 `unit_candidates` 确认单位。通用 XY 图与分类图保留 Intensity (mV)、Phase (%) 等量名与合法单位。保留状态列，区分采集模式与测量告警。短告警段会保留空心点。按印刷实尺查看，若空心点相接，可在待审时加宽该图，再核对工作簿中的原始行。
- **默认绘图样式。** 新图使用 v5 契约，曲线、坐标框与辅助线分别为 1、0.75、0.5 pt。统计图试样点常用外径 2.4 pt，密集组可缩小点径。曲线标记常用外径 3.8 pt。v4 工程沿用各自的冻结样式。
- **组会交付。** 用 `sciplot_raw_inspect` 先读仪器原件的编码、表头、单位与数据行范围。提案默认打开工作台。也可通过链接或 `sciplot serve <目录>` 打开工作台。首次提案可直接查看候选和批注返修，有旧版时可对比。采纳后 `figures/` 同步更新 PDF、分层 SVG 和白底 300 dpi PNG。
- **多批次合稿。** 用 `sciplot_study_discover` 指定绝对目录和 `include_recent=false`，只盘点选定组会。在新课题按来源列出旧图名到新图名、旧样品 ID 到论文 ID 的映射，身份不明时请作者确认。提交一次 [import 提案](skill/references/study-workflow.md)，用 `harmonize_style`、`retarget_widths` 统一色板和期刊栏宽。需要拼版时在 batch 里接 grid 和 compose。检查缺表标志 `frozen_only`、试样卡、整稿账本和导出工作簿。色卡抽屉可预览全稿换色，保留图层显式高亮。
- **按样品预检长表。** 给 `sciplot_table_inspect` 传 `x` 和 `y` 试绑列。重复的 Sample 自动分组，也可用 `group_by` 指定其他样品列。连续常值可能是真实平台，先回看原件。确需处理时，在[外部脚本](skill/references/preprocessing-recipes.md)里保留原始轨迹和判断依据。
- **确认交稿版本。** 账本里的 `has_accepted_figures` 为假时，请先在工作台审阅提案。已有定稿也可能有更新的提案待审。导出只取已采纳分图，并分别提示上游变更与待复核统计。
- **点选与框选。** 在工作台或 MCP App 中选择「批注」，轻点添加 Pin，拖动至少 5 个屏幕像素框选区域。悬停仍可核数，按住 Shift 拖动可临时量距。需要插图时，先框住弱峰，再框出插图位置。每个框记录毫米尺寸和最多 16 个图元地址。可反算的笛卡尔绘图区还会返回数据范围，完整落在视图内的框会记录相对位置。框选只产生批注，图稿保持原样。
- **集中返修。** 在灯箱点「保存并复制返修指令」，批注保存成功后将课题路径和 `sciplot_study_brief(scope="revision_queue")` 请求粘贴给 AI。顶栏「待改意见」汇总整图意见、点选与框选批注、驳回原因。点 Pin 可定位，返修跳过锁定分图。初稿可直接返修，驳回会终止该候选的审定。
- **返修待审图。** AI 在查图、预检和提交时沿用同一顶层 `proposal_id`，可以调样式、换图种或量名、换表、改名、删图，也可一次提交多步操作。新提案仍待审。只处理部分 Pin 时用 `resolve_pins` 列出 ID。候选图更新时归档已处理的意见，其余随图保留。改名保留未结 Pin，删图归档该图全部意见。采纳修订时归档已处理的意见。
- **调整样式。** 在工作台切换主题、色卡或偏好时，先核对预览中的影响范围和锁图，再选「应用」或「取消」。这些操作会保留未结批注和驳回原因。历史回退会恢复图件、图组和拼版，合并可恢复的批注，保留现有标准表文件。
- **衔接 Illustrator。** 分层 SVG 用连续文字保留科学标签的字体和上下标。拼版的分图在同一视口按组平移，越界笔触保留裁剪。
- **复用审定图。** 用 `sciplot_panel_recipe` 读取结构，在 `clone_from` 中提供新绑定。[23 项偏好](skill/references/study-workflow.md)涵盖曲线、标记、统计图、坐标轴、图例、插图及投稿默认值。个人、课题、领域、图种逐级覆盖，单图显式设置优先，保存后离线重开保持原样。偏好提案经本机工作台采纳后生效。
- **查试样来源。** 保留原件与实际生成汇总表的外部脚本，用 `sciplot_study_register` 登记。配套的 `prepared/<stem>.derivation.json` 让 SciPlot 核对文件摘要、试样身份、均值及 SD 或 SEM。点击灯箱里的柱子可查计算证据。证据过期时阻止交稿。核验通过仍需研究者判断方法是否合理。
- **核对返修。** Pin 标记 SVG 图元和位置，采纳前检查 `adjust` 的不变性核验表和高亮区域。只读工具 `sciplot_manuscript_ledger` 可按对照样品或历史代次核对改号、样品名、单位、误差口径和改动数值。外部 AI 据此对读论文。复杂终版拼图在 Illustrator 完成。

用 `sciplot_statistical_summary` 读取统计声明，或从工作台下载 Markdown。投稿和交付时，工作簿与 `Statistical_Reporting_Summary.md` 同步写出。声明列明试样数、离散程度、已登记检验与剔除，生成中英文方法段和英文图注。发表前逐项核实待确认内容。标明 shown 的数字只表示展示量。图鉴的 1a 与 1d 使用同一批试样，四组各 29 个。

采纳图鉴分图后，可在课题目录运行只读请求。

```sh
sciplot study . --request '{"op":"manuscript_ledger","baseline_sample":"A"}' --json
sciplot study . --request '{"op":"statistical_summary"}' --json
```

原件未报单位时，在分图、视图或绑定上标记 `x_unit_unreported=true` 或 `y_unit_unreported=true`（纵轴也可用 `unit_unreported`），在 `unresolved_units` 中核对待补项。待审页可按图号搜索并按回车定位，手机 MPO 照片按原始方向信息显示主帧。

### 跨图认准同一样品

用 `paper.samples` 统一配方 ID、顺序、颜色和点形。试样号、工艺阶段和混合物组分各自列出。可用 `paper.conditions` 指定工况从浅到深的顺序，柱、箱、线、点沿用同一色相。相交曲线可设 `line_style` 区分。调整次序或删组后，查看整套预览复核身份。

用[一张明细表](skill/references/figure-authoring.md)绑定 `replicates`，即可画均值与误差棒。加 `projection.box=true` 可画箱线叠点。引擎计算均值、样本 SD、SEM、线性插值四分位数及 1.5 IQR 范围内的最远实测须线。核对试样和观测的区别，再按实尺查图。正值频扫或温扫中，多支低值曲线受线性轴压缩时可自动切换对数纵轴。

## 快速上手

**15.4.0 新增。** 课题目录内的干净 CSV 或 XLSX 可直接查表建图，一次最多核对八个指定文件。返修待审稿时可以追加分图。同名图有多个版本时，请指定提案 ID 或审定代次。使用直接来源的课题请用 15.4.0 或更新版本继续审阅和交付。

**1 · 安装**　在 Apple 芯片 Mac 上，将与源码匹配、来源可信的安装包保存为 `$HOME/Downloads/SciPlot-15.4.0-macos-arm64.zip`。如有独立核实的 SHA-256，可作为第二个参数传入。在解压后的源码目录运行

```sh
bash scripts/install.sh "$HOME/Downloads/SciPlot-15.4.0-macos-arm64.zip"
```

**2 · 接入 AI 客户端**　按需将 `codex` 换成 `claude-code`、`cursor`、`claude`（Claude Desktop）或 `antigravity`。

```sh
"$HOME/.local/bin/sciplot" connect --client codex
```

**3 · 复制首条提示词**　重启客户端，在可读写的空目录打开能操作文件的 AI 会话。

```text
用 SciPlot 在当前目录新建 FirstPlot 课题。
生成合成表，Time (s) = [0, 1, 2, 3, 4, 5]，
Signal (mV) = [0, 2, 5, 6, 6.5, 7]。
将 Fig1a 画成 60 × 55 mm 折线图，提交提案后等我审图。
```

在支持 MCP Apps 的客户端审图，或运行 `$HOME/.local/bin/sciplot serve` 打开最近的课题。

<details>
<summary>本地构建、校验、PATH 与工作台语言</summary>

- Mac 安装包内置 Python、Qt 和 Veusz，构建步骤见 [Mac 构建与验收](checks/README.md)。安装包未经 Apple 公证，可将独立核实的 SHA-256 作为安装脚本的第二个参数。
- 在 shell 配置中加入 `export PATH="$HOME/.local/bin:$PATH"`。运行 `sciplot doctor --json` 确认 `ready`，用 `sciplot connect --print` 预览客户端配置。
- **工程兼容性。** 新版可直接打开并编辑 8.0.0、8.1.0、9.0.0、10.0.0、11.0.0、12.0.0 和 12.1.0 保存的 v4 工程，按工程中保存的数据和样式复现原图。更早格式请保留旧文件与原版本，从原始表格重新建图。安装程序会保留旧版本目录和自行添加的数据处理脚本。如果版本号相同但构建内容不同，安装会停止。
- **局部样式。** 新版按图层记录局部设置，调整全稿默认线宽时，单独设过线宽的曲线保持原样。即使正式版 15.1.0 能打开新工程，**也不要回到该版本重新应用全稿样式偏好**，否则会覆盖这些局部线宽。
- 可在工作台菜单单独下载源数据表。
- 在**导出与更多 → 语言**选择中文、英文或跟随系统。新课题投稿文件写入 `exports/submission/`，已有课题沿用原有导出位置。

</details>

## MCP 与自动化

通过 stdio 接入时运行 `sciplot mcp`。使用 Streamable HTTP 时，在 `sciplot serve` 输出的本机地址后加 `/mcp`，通常为 `http://127.0.0.1:47120/mcp`。

<details>
<summary>从源码目录复现 Composite Films</summary>

在本地打开 `docs/index.html` 浏览图鉴。要重新生成图件，在源码目录新建 `Atlas` 文件夹。

```sh
mkdir Atlas && cd Atlas
unzip ../docs/assets/atlas.zip
sciplot study . --request '{"op":"init","title":"Composite Films"}' --json
sciplot study . --request register.json --json
sciplot study . --request create.json --json
sciplot serve . --no-open
```

打开终端打印的地址，审阅并采纳十七张分图。在另一终端进入 `Atlas`，**逐条执行**下面的命令，依次调整柱填充不透明度、分组并拼出三页。每次都先在工作台审阅并采纳，再运行下一条。

```sh
sciplot study . --request adjust.json --json
sciplot study . --request grid.json --json
sciplot study . --request compose.json --json
sciplot study . --request compose-2.json --json
sciplot study . --request compose-3.json --json
```

在**导出投稿文件**中选择 SVG 和 PDF。十七张工作表共 15,083 行数据（不计表头，横向并列数据块按同一行计），内嵌柱图与小提琴图的工作表共用同一批 116 条剥离力数据。复现包另含模拟图像和派生顶点。

</details>

## 文档索引

[架构](docs/ARCHITECTURE.md) · [课题工作流](skill/references/study-workflow.md) · [建图语法](skill/references/figure-authoring.md) · [测试](checks/README.md) · [基准测试](benchmarks/sciplot_bench/README.md) · [许可证](LICENSE) · [第三方声明](docs/THIRD_PARTY_NOTICES.md)
