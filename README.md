# SciPlot 2.4.0a29 · 课题交接与 AI 绘图

从 Codex 将已核准ExamplePlots表的曲线、散点、实测点及均值 ± 样本 SD [另存为单图工程](skill/references/study.md#实测点工程)。可在新目录重开，查坐标来源、改纵轴上限和图例，统计图还能修改误差棒，导出矢量 PDF 或 300 dpi TIFF。当每块都有已核准的ExamplePlots表时，可[另存整页](skill/references/study.md#整页工程)、移动分图、分行排长标题并逐块返修。改一块时，重新打开该块即可核对数据和其他分图是否保持原样。画布采纳仍由研究者决定。

ExamplePlots表中的摩尔质量分布可按原契约打开。横轴用摩尔质量对数刻度，纵轴 dW/dlog M 用线性刻度，保留零值。

[核对外部工作簿](skill/references/manuscript.md#复核后锁定外部工作簿)时可记录整本文件的摘要，下一次核表或整稿交付可锁定这个版本。按标签排除的辅助行数会显示在内审 PDF 上。

[整页交接](skill/references/study.md#整页交接)可把画布原样封成一页矢量 PDF，附上可继续修改的工程。正文图的可见数据和内部追溯表分别保存。通过 finish 归档时带上 manifest_sha256，另一个 Codex 窗口可从 resume 直接打开整页交接目录。先核对包外摘要，再对照课题查来源。

[提取单图投稿候选](skill/references/study.md#单图投稿候选)会从核过来源的原生正文整页中只取 PDF 和对应的绘图数据表。搬到别处后可用同一回执复核。作者仍须确认图稿、图注与期刊要求。

[搬迁课题和来源](skill/references/study.md#连同来源搬迁)可打包登记资料和课题内容，到新位置凭原回执恢复，并在核对通过后生成新入口。只供内部使用。

开发与交接请先看 [SciPlot 3.0 总计划](ROADMAP.md)，其中记录当前阶段、下一项验收和各轮完成条件。

换批后，旧绘图表仍标为待复核。如果来源已核实、旧文件完整且新任务已暂停交班，`resume` 会单列新任务和回执。请先核实更正范围，再按相同组名重制表格。

跨主题查证时，先核对现有主题是否覆盖全部来源。缺少共同主题时，用 `update` 单独登记本次使用的资料库来源和核对表，再交班。交接只检查已登记的依据，旧回执不会自动补齐其他主题的来源。

接手时，若当前登记绘图表损坏或分图关联的证据过期，`resume` 和 `handoff` 会提示核对来源，暂时收起旧摘要。显式指定绘图样式也会检查分图来源。绘图表变化后，旧的临时预览需要重新生成。

交稿前，给已登记的ExamplePlots工作簿做一次[分图区段核对](skill/references/study.md#分图数据与变更影响)，可以找出同一本表里可能漏登记的图。请另核数值、单位和分组归属。

预判换数据的影响时，`impact` 在唯一匹配一份来源并直接命中分图后，也会列出共用数据表需要复核的图表。同一图表关联多份变更依据时，清单会按来源分别列出，超出显示范围的会标明余数。交接时分开说明直接关联、待核及未能确认的范围。查询方式见[课题交接](skill/references/study.md)。

在 Codex 里打开课题文件夹，让 Codex 通过 @Browser 打开工作台。在画布的「圈选讨论」中单选一张分图，直接说「重画这张」，或点击「预览重绘」在本机查看。工作台会核验绘图表，自动选择曲线、散点或实测点与均值 ± 样本标准差。来源不明时请点「数据」核对。只有你采纳后才会更新画布草稿。详见 [Codex 画布](skill/references/study.md#codex-画布)。

选中一张拉伸、流变或热分析曲线，要求 Codex 重绘。可在「原图」「曲线」「曲线＋标记」之间即时切换。密集曲线按源表顺序连接全部坐标，仅在部分原始位置显示标记。多组散点独立显示，不连线。

工作台重绘沿用 SciPlot 绘图契约。同一主题的样品能明确对应时，少画一组也会保留其他样品的配色和点形。可让 Codex 用 `{"op":"trace","styles":true}` 核对跨图对应关系。

选中一张分图后点「数据」，查看分组、实测值或表格节选。点来源旁的「查影响」可区分直接关联与需要核对的整图。Codex 可用 [trace 和 impact](skill/references/study.md#分图数据与变更影响) 读取相同的登记信息。

[study 课题工程](skill/references/study.md) 支持一篇论文一个课题。直接拖入材料，AI 可按讨论整理图表提纲、分图内容和排布。拼图画布可以对照整图拖放、替换、缩放分图，通过独立预览窗实时检查排布。在画布圈选分图，留下问题，AI 可在本机读到问题和分图位置。建议回到画布，切换原排布和方案，采纳后才保存。同一分图发生冲突时可对照新版位置再选择。按图号和组别单独保存绘图表，供人和 AI 共用。支持从收件箱投放数据、识别常见表头、管理待办和目标期刊、用本机网页检索资料和预览已归档的单曲线。从命名的只读来源生成离线检索页与 AI 入口，按需查试样和图号。新窗口用 resume 接手，按主题追溯研究决策和待核事项。AI 收工时调用 finish 自动归档本次工作区，保留回执和附件。每次调用刷新索引，来源有变动时提示复核。绘图命令和 .sciplot 文件格式不变。

保留 2.2.0a5 的表头修复。`Stress/kPa` 与 `Stress / kPa` 读作同一组量和单位，保留 `ω/rad/s` 的复合单位和 `σ/σ₀` 的比值。用 `sciplot doctor --json` 查询实际日用版本。用 [AI 绘图协议](skill/references/dialogue.md)从处理表直接 draw，按需用 guide 确认图种、用 plan 核对列和继承偏好。单次指令可批量出图，失败时整批不写入交付目录。原有的[绘图反馈](skill/references/saved-figure-edit.md#绘图反馈)继续可用。

支持 `ai 工程 --stream --json` 连续交互。AI 可独立核对点、线、柱、误差线、区间带、箱体和热图单元格。可在 draw 和 adjust 同时检查指定图元、获取交付 PDF 的局部预览。多图通过各自的 ref 继续查询和调整。正式图仍按原途径导出。

用本机 CLI 读入处理好的表，按图种契约画图，保留可重开的单文件工程。此版支持自己新建的 `.sciplot`，旧目录工程、旧同名文件和独立 VSZ 均保留原件并从数据重建。工程没有长期版本历史。

本机日用命令为 `~/.local/bin/sciplot`。开发源码入口为 `./sciplot`。独立构建包的验证入口为 `dist/mac/skill/scripts/sciplot`。可读取 1.0 系列的单文件工程。返修后如有样品绑定或按系列保存的脚本引用，须继续用 2.0 打开。

## 独立的 Mac 软件包与可重开交付

本机 Apple Silicon 版本包含私有 Python、精简的 Qt、Veusz 后端和运行依赖。解压 `dist/SciPlot-*-macos-arm64.zip` 后直接运行 `SciPlot/skill/scripts/sciplot doctor --json`。检查 status、version、runtime、字体和包摘要。无需将旧工作区加入 PATH。此包供本机使用，未做开发者公证。仍使用 Mac 的系统字体。

从准备好的表开始创建时加 `--publish-to First`，可以直接得到可重开的工程及核验过的成品。用 `open First --scope index --json` 查看工程，用 `verify First --manifest-sha256 DIGEST --json` 复验，返修直接从该目录出发。工程只保留一份当前状态，输出到显式指定的新目录。操作和隐私边界见[单工程交付](skill/references/portable.md)。

## 多项改动一起保存

在同一工程里换表、调整样品和改个别面板时，先用 `open --scope index` 找目标，再按[批量返修说明](skill/references/transaction.md)一次预演、核对和保存。任一步校验失败都不会留下前几步的修改。交付时指定刚保存的 generation，防止另一个进程的改动混入输出。

## 先试一篇论文

[最小可跑的三面板示例](skill/references/linked-paper.md)用两张表建立正文和 SI。一次配置样品和条件，曲线、散点、汇总柱、箱线和样品剖面热图可在同一工程里续作。同一次建图中登记的同一本 Excel 可一次换入，逐页检查后只更新实际变化。按表返修前可以用上次交付的摘要预报会动哪些面板、工作表和输出。外部统计有依赖时要复核，更新后再出整篇校样和源数据。

请勿把 2.0 修改过的工程交还给 1.0.2 写入。首次用 2.0 的交付格式时，先另存新的整稿基准。

## 正文和补充图交稿

用[论文交付清单](skill/references/manuscript.md)从一个或多个独立工程生成整套图、按 Figure 分页并内嵌子图的正文投稿表、内部追踪表和返修对照 PDF。返修只重画有变化的图，也可以只读检查既有投稿 Excel 的指定区域。

## 按样品返修

多图共用样品时，见[关联论文工程](skill/references/linked-paper.md)。统一声明样品和条件，按表检查变化，选择性更新并交付变更对照表。

给每条曲线声明稳定的 `sample_id`。同一样品的多张图或不同物理量可共用一个 ID。用 `plot samples` 查身份，`plot bind` 补充或纠正绑定，`plot impact` 查工程内引用，`plot revise` 预览并一次性保存选中的曲线、柱图或箱线类别。用 `plot deliver` 成组导出，`plot verify` 核验交付文件与当前工程。见[完整示例和限制](skill/references/sample-revision.md)。

## 日常操作

先让 AI 明确图种、列、量和单位，用外部可复跑脚本完成单位换算、拟合、移位、归一化和统计。对于已经处理好的应变、应力表，命令如下。

```sh
sciplot doctor --json
sciplot rules --json
sciplot task create prepared.csv --rule tensile_curve --x strain --y stress --x-unit '%' --y-unit MPa --project-file Study.sciplot --json
sciplot plot open Study.sciplot --scope summary --json
sciplot plot export Study.sciplot --output-dir Selected --tiff --json
```

默认导出 PDF。加 `--tiff` 同时得到 300 dpi TIFF。导出目录必须尚不存在。多图工程通过 `--plot-id` 导出选定图。建套图、追加、重开和修改见 [AI 操作指引](skill/SKILL.md)。提交修改前先核对计划，确认后原样使用 `apply_request`。建图和返修输入路径从调用目录算起。整稿清单引用的文件从清单所在目录算起。

## 工程与验证

- [层次和写入边界](docs/ARCHITECTURE.md)及[精简计划和取舍](docs/SIMPLIFICATION.md)。
- `src/sciplot_core` 为日用源码。开发区的 `./sciplot` 用源码和同级 research-plots 中的 Python、Qt 与原生扩展。系统的 `sciplot` 使用独立部署的版本。
- [新验证说明](checks/README.md)涵盖独立打包、短测和全图种发布检查。执行验证不会切换 Mac 入口。原始第三方源码仅供开发，日用装配只带实际使用的后端子集。
- [第三方许可](docs/THIRD_PARTY_NOTICES.md)和[项目许可](LICENSE)。
