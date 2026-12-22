# SciPlot 6.0

[English](README.md) · [交互图鉴](docs/index.html) · [合成示例](docs/assets/atlas.zip) · [分层 SVG](docs/assets/showcase_plate.svg) · [整页 PDF](docs/assets/showcase_plate.pdf) · [观测数据](docs/assets/Source%20Data.xlsx)

先锁定印刷尺寸，再把数据映射到画幅。研究者在本机查看分图、标注修改位置、审定 AI 提案，最后导出可编辑矢量图和投稿数据表。

| 五张合成示范图 · 180 × 170 mm | 本机论文工作台 |
|:---:|:---:|
| ![五图拼版](docs/assets/showcase_plate.svg) | ![工作台](docs/assets/workbench.png) |

## 快速开始

在 Apple Silicon Mac 上使用可信来源的安装包，将路径和独立核实的 SHA-256 分别填入环境变量。安装脚本会验证新运行包后切换当前版本，保留旧版本和本机预处理脚本。此版本供本地使用，尚未做 Apple 公证。

```sh
bash scripts/install.sh "$ARCHIVE" "$SHA256"
export PATH="$HOME/.local/bin:$PATH"
sciplot doctor --json
mkdir Atlas && cd Atlas
unzip ../docs/assets/atlas.zip
sciplot study . --request '{"op":"init","title":"Atlas"}' --json
sciplot study . --request create.json --json
sciplot serve . --no-open
```

打开终端给出的地址，默认是 [127.0.0.1:47120](http://127.0.0.1:47120/)。在「待审对比」核对并采纳五张合成图。在另一终端进入 Atlas，运行 `sciplot study . --request compose.json --json`，再审定拼版。下载源码后也可直接打开 `docs/index.html` 离线浏览。

## 从原始观测到投稿

- **绘图**　48 条规则含 `composite_plot`。在直角、三元或极坐标下组合数据层。支持半密度轮廓、等高色带、显著性桥和共用强度比例尺的瀑布光谱。统计检验和 KDE 由分析者完成，记录方法、参数和输入层。
- **审定**　方向键巡图，回车打开矢量灯箱。按 P 给曲线、图例或坐标轴留批注。捏合最高放大到 400%。支持并排和卷帘对比、锁定定稿、最近 15 条历史回退。
- **增量**　修改标准表后运行 `sciplot rebuild . --json`。仅观测值受影响的图进入提案，共享数据遇到定稿锁时整体阻止。派生结果过期需要人工复核。采纳重建保留批注，联动更新同版本且未被外部改动的投稿文件。完整交付另用清单摘要复验。
- **拼版**　用 30 mm 网格组合原尺寸分图，外部图留占位，标准行距 2.5 mm。手动拼版自动保存，可撤销。AI 提交的拼版需要审定。导出可选 SVG、PDF、TIFF 和分 Sheet 的 Source Data.xlsx。数据表保留真实观测，排除显示偏移、散点抖动与密度轮廓顶点。
- **复现**　内置 default、enclosed、minimal 三种风格，也可从中继承自定义风格。工程固化完整样式契约。原件、处理脚本和内部追溯文件与投稿产物分开保管。

## 多 Agent 接入

用 `sciplot connect --print` 查看配置。在 Codex、Claude Code、Cursor 等 MCP 宿主登记 `sciplot` 的绝对路径，参数为 `["mcp"]`，自动跟随当前论文。工作台还提供 `http://127.0.0.1:47120/mcp`，支持 MCP Apps 的宿主可内嵌审图。先用 `sciplot_study_brief` 查看焦点，按需查 `sciplot_rules_catalog`，用提案提交改图或调用 `sciplot_study_rebuild`。最终采纳交给研究者。

## 公开基准

[合成基准](benchmarks/sciplot_bench/README.md) 首次通过 12/12，分层 SVG 核验 9/9。三轮中位数显示，8 图冷建从单进程 3.015 秒降到四进程 2.759 秒，约 1.09 倍。含启动、导出与核验的全套用时从 6.144 秒增至 6.467 秒。

| 返回项 | 纯文本 Token，4.0 → 6.0 | 完整结果 Token，4.0 → 6.0 |
|---|---:|---:|
| SKILL.md | 1910 → 371 | 1910 → 371 |
| brief | 314 → 13 | 344 → 806 |
| rules_catalog | 3995 → 11 | 4342 → 878 |
| propose | 907 → 19 | 946 → 600 |

选中分图时完整 brief 包含应用缩略图。基准说明列出分词器、测量输入和统计口径。

[工作台](skill/references/study.md) · [独立绘图](skill/references/standalone.md) · [可重开交付](skill/references/portable.md) · [批量返修](skill/references/transaction.md) · [工程架构](docs/ARCHITECTURE.md) · [测试](checks/README.md) · [许可证](LICENSE) · [第三方声明](docs/THIRD_PARTY_NOTICES.md)
