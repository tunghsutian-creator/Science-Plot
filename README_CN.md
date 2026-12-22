# SciPlot 6.0.3

[English](README.md) · [交互图鉴](docs/index.html) · [合成示例](docs/assets/atlas.zip) · [分层 SVG](docs/assets/showcase_plate.svg) · [整页 PDF](docs/assets/showcase_plate.pdf) · [观测数据](docs/assets/Source%20Data.xlsx)

先锁定印刷尺寸，再把数据映射到画幅。研究者在本机查看分图、标注修改位置、审定 AI 提案，最后导出可编辑矢量图和投稿数据表。

| 五张合成示范图 · 180 × 170 mm | 本机论文工作台 |
|:---:|:---:|
| ![五图拼版](docs/assets/showcase_plate.svg) | ![工作台](docs/assets/workbench.png) |

## 让 AI 画第一张图

**1 · 安装**　在 Apple Silicon Mac 上下载同一版本的源码和可信安装包。从解压的源码目录运行，以下示例假设安装包在下载文件夹。

```sh
bash scripts/install.sh "$HOME/Downloads/SciPlot-6.0.3-macos-arm64.zip"
export PATH="$HOME/.local/bin:$PATH"
```

安装完成后会显示 `ready`。旧版本和本地预处理脚本会保留。同一构建再次安装时直接复用。可把独立核实的 SHA-256 作为第二个参数，校验失败时安装停止。此包尚未做 Apple 公证。新终端找不到命令时，将上面的 PATH 设置加入 shell 配置。

**2 · 接入 AI**　选择你使用的客户端。例如，接入 Codex 只需运行一条命令。

```sh
sciplot connect --client codex
```

将 `codex` 换成 `claude-code`、`antigravity`、`cursor` 或 `claude`（Claude Desktop）即可切换目标客户端。`sciplot connect --print` 仅预览配置。重启客户端，在可读写的项目目录打开新会话。

**3 · 交给 AI**　把一个两列 CSV 放进目录，列名为 `Time` 和 `Signal`。向有文件访问权限的 AI 发送下面这句话。

> 用 SciPlot 在当前目录下新建课题 FirstPlot，保留原 CSV。用 Time（秒）作横轴，Signal 作纵轴，画一张 60 × 55 mm 折线图 Fig1a。把提案打开给我看，等我采纳。

AI 用 `sciplot_study_init` 指定新目录的绝对路径，在 `prepared/` 准备绘图表，提交建图提案。支持 MCP Apps 的客户端可以直接审图。也可运行 `sciplot serve` 打开最近的课题，审定后才写入正式分图。没有自己的数据时可使用[合成图集](#进阶自动化)。

## 从原始观测到投稿

- **绘图**　48 条规则含 `composite_plot`。在直角、三元或极坐标下组合数据层。支持半密度轮廓、等高色带、显著性桥和共用强度比例尺的瀑布光谱。统计检验和 KDE 由分析者完成，记录方法、参数和输入层。
- **审定**　方向键巡图，回车打开矢量灯箱。按 P 给曲线、图例或坐标轴留批注。捏合最高放大到 400%。支持并排和卷帘对比、锁定定稿、最近 15 条历史回退。
- **增量**　修改标准表后，点击「一键增量重建」或运行 `sciplot rebuild . --json`。仅观测值受影响的图进入提案，共享数据遇到定稿锁时整体阻止。派生结果过期需要人工复核。采纳重建保留批注，联动更新同版本且未被外部改动的投稿文件。完整交付另用清单摘要复验。
- **拼版**　用 30 mm 网格组合原尺寸分图，外部图留占位，标准行距 2.5 mm。手动拼版自动保存，⌘Z 或 Ctrl+Z 连续撤销。双击分图可直接批注。「导出本页」提供 SVG 和 PDF。AI 提交的拼版需要审定。导出可选 SVG、PDF、TIFF 和分 Sheet 的 Source Data.xlsx。数据表保留真实观测，排除显示偏移、散点抖动与密度轮廓顶点。

更多 → 语言可选跟随系统、中文或 English。新工程投稿文件保存在 `exports/submission/`，单页优先复用当前投稿成品，缺失时输出到 `exports/plates/`，工程包为 `exports/Project.zip`。旧工程沿用 `投稿文件/`、`拼版导出/` 和 `完整工程.zip`。点「在访达中显示」直达成品。正式交付 `delivery/` 独立复验。

- **复现**　内置 default、enclosed、minimal 三种风格，也可从中继承自定义风格。工程固化完整样式契约。原件、处理脚本和内部追溯文件与投稿产物分开保管。

## 进阶自动化

可用 `sciplot mcp` 接入 stdio，或连接运行中工作台的 `http://127.0.0.1:47120/mcp`。命令行可复现图集里的五张图和整页拼版。从源码根目录执行以下步骤。

```sh
mkdir Atlas && cd Atlas
unzip ../docs/assets/atlas.zip
sciplot study . --request '{"op":"init","title":"Atlas"}' --json
sciplot study . --request create.json --json
sciplot serve . --no-open
```

打开终端给出的地址，默认是 [127.0.0.1:47120](http://127.0.0.1:47120/)。在「待审对比」核对并采纳五张合成图。在另一终端进入 Atlas，运行 `sciplot study . --request compose.json --json`，再审定拼版。下载源码后也可直接打开 `docs/index.html` 离线浏览。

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
