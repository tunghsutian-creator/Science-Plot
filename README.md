# SciPlot 5.1.3 · 论文工作台与 AI 绘图

[论文工作台](skill/references/study.md)按原始文件、处理脚本、标准表、受管分图和投稿源数据五层追踪一篇论文。原生工程为 `Paper.sciplot`。用 `sciplot serve .` 在本机预览 Veusz 分图、锁定定稿、留下批注并对比方案。在「拼版」中按原尺寸组合 180 mm 宽的整页图。外部图可留占位，在 Illustrator 中替换。

```sh
sciplot study . --request '{"op":"init","title":"论文课题"}' --json
sciplot study . --request '{"op":"brief"}' --json
sciplot serve . --no-open
```

默认入口为 [127.0.0.1:47120](http://127.0.0.1:47120/)。若端口已占用，以命令输出的地址为准。下次运行 `sciplot serve` 即可返回上次的论文，点标题可切换目录。

在「分图」用方向键巡图，空格打开灯箱。按 P 或点图钉后，在曲线、坐标轴或图例上点选并回车保存。点编号编辑或删除。整图批注在回车或失焦时保存。捏合或拖滑条放大到 400%，双指滑动平移，点百分比复位。100% 时左右轻扫切图。待审方案可并排查看，等尺寸时可切换卷帘。每次采纳已有工程的修改前保留快照，最多 15 条。用「待 AI 修改」筛选批注，在右上角菜单中生成回退提案。

`sciplot mcp` 自动跟随最近的活动论文。`sciplot connect --print` 检查连接并打印客户端配置。运行工作台后也可使用 `http://127.0.0.1:47120/mcp`。支持 MCP Apps 的客户端可在对话内校样、批注、卷帘审定。

用 `composite_plot` 组合曲线、误差、放大窗、共享轴与断轴。工作台的「更多 → 出版风格」可切换默认、经典全框、极简高对比或[自定义风格](skill/references/study.md)。灯箱可下载可编辑 SVG。整稿交付中的 `figures_svg/` 与 `figures/` 共用清单核验。

改动用 propose 提交，用户采纳后更新工程与分图。用 deliver 生成并核验整稿，投稿数据表和内部追溯表分开保存。

## 独立绘图

`Stress/kPa` 与 `Stress / kPa` 读作同一组量和单位，保留 `ω/rad/s` 的复合单位和 `σ/σ₀` 的比值。用 `sciplot doctor --json` 查询实际日用版本。用 [AI 绘图协议](skill/references/dialogue.md)从处理表直接 draw，按需用 guide 确认图种、用 plan 核对列和继承偏好。单次指令可批量出图，失败时整批不写入交付目录。原有的[绘图反馈](skill/references/saved-figure-edit.md#绘图反馈)继续可用。

支持 `ai 工程 --stream --json` 连续交互。AI 可独立核对点、线、柱、误差线、区间带、箱体和热图单元格。可在 draw 和 adjust 同时检查指定图元、获取交付 PDF 的局部预览。多图通过各自的 ref 继续查询和调整。正式图仍按原途径导出。

用本机 CLI 读入处理好的表，按图种契约画图，保留可重开的单文件工程。此版支持自己新建的 `.sciplot`，旧目录工程、旧同名文件和独立 VSZ 均保留原件并从数据重建。工程没有长期版本历史。

本机日用命令为 `~/.local/bin/sciplot`。开发源码入口为 `./sciplot`。独立构建包的验证入口为 `dist/mac/skill/scripts/sciplot`。旧单文件工程重开时保留原样式契约。涉及样品绑定和脚本的返修，请继续使用当前版本。

## 拼版与投稿

默认画板为三行三列，每格 60 × 55 mm。点击空格后可拆分、合并或设为外部占位。点选或拖入分图，工作台按物理尺寸自动占格。行距 2.5 mm，三行共 180 × 170 mm。末尾全空行在导出时裁掉，其余格子包括空格依次编号。每次编辑自动保存，点「撤销」可退回上一步。AI 的 `compose` 提案进入「待审对比」。右上角「导出投稿文件」按已保存的拼版输出分图、分层整页和每张分图一页的 `Source Data.xlsx`。整页角标沿用论文的字体，比轴字大 1 pt 并加粗。只有含实验条件的 Sheet 才有 `Condition` 列。另可选「导出完整工程包」供协作。导出后点「在访达中显示」即可打开投稿目录或定位工程包。

新建图的箱须与帽线宽为 1.0 pt，帽宽为箱宽的三分之一。既有工程按原契约复现。采纳和同步会清理失去引用的预览及分图，历史遗留可用 `sciplot study . --request '{"op":"gc"}' --json` 清理。

## 独立的 Mac 软件包与可重开交付

本机 Apple Silicon 版本包含私有 Python、精简的 Qt、Veusz 后端和运行依赖。解压 `dist/SciPlot-*-macos-arm64.zip` 后直接运行 `SciPlot/skill/scripts/sciplot doctor --json`。检查 status、version、runtime、字体和包摘要。无需将旧工作区加入 PATH。此包供本机使用，未做开发者公证。仍使用 Mac 的系统字体。

从准备好的表开始创建时加 `--publish-to First`，可以直接得到可重开的工程及核验过的成品。用 `open First --scope index --json` 查看工程，用 `verify First --manifest-sha256 DIGEST --json` 复验，返修直接从该目录出发。工程只保留一份当前状态，输出到显式指定的新目录。操作和隐私边界见[单工程交付](skill/references/portable.md)。

## 多项改动一起保存

在同一工程里换表、调整样品和改个别面板时，先用 `open --scope index` 找目标，再按[批量返修说明](skill/references/transaction.md)一次预演、核对和保存。任一步校验失败都不会留下前几步的修改。交付时指定刚保存的 generation，防止另一个进程的改动混入输出。

## 先试一篇论文

[最小可跑的三面板示例](skill/references/linked-paper.md)用两张表建立正文和 SI。一次配置样品和条件，曲线、散点、汇总柱、箱线和样品剖面热图可在同一工程里续作。同一次建图中登记的同一本 Excel 可一次换入，逐页检查后只更新实际变化。按表返修前可以用上次交付的摘要预报会动哪些面板、工作表和输出。外部统计有依赖时要复核，更新后再出整篇校样和源数据。

请勿让旧版本覆盖返修后的工程。首次切换交付格式时，先另存新的整稿基准。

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

- [层次和写入边界](docs/ARCHITECTURE.md)。
- `src/sciplot_core` 为日用源码。开发区的 `./sciplot` 使用当前仓库的 .venv、Qt 和原生扩展。系统的 `sciplot` 使用独立部署的版本。
- [构建与验收](checks/README.md)涵盖独立打包、短测和全图种发布检查。执行验证不会切换 Mac 入口。原始第三方源码仅供开发，日用装配只带实际使用的后端子集。
- [第三方许可](docs/THIRD_PARTY_NOTICES.md)和[项目许可](LICENSE)。
