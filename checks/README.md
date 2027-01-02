# Mac 构建与日用验收

在唯一开发仓库根目录中运行。15.4.0 全量验收应使用同一个候选包，失败、报错、跳过或警告均需处理后重验。当前发行基线为 Apple Silicon、Apple Clang、Python 3.14、SIP 6 和 Qt 6.11.2。开发入口由本仓库 .venv 提供。development/requirements-mac.txt 固定实测的构建、运行和测试依赖，可在新虚拟环境中用 pip install -r development/requirements-mac.txt 安装。Qt 开发头文件默认位于 .local/runtime/qt/lib，也可用 SCIPLOT_QT_HEADERS 指定。系统命令使用独立安装。

构建前核对 git status。准备隔离 HOME、可用的 Playwright 与本地隐私策略 .tmp_verify/policy.json。先将属于发行物的新源码和技能文件纳入 Git 索引。打包器从索引核对成员，从工作树读取字节，缺失文件、额外文件和链接均会拒绝。用独立解释器编译标准库和依赖，避免本机缓存改变包内容。

```sh
export TMPDIR="$PWD/.tmp_verify"
mkdir -p "$TMPDIR/home"
# 预先设置 NODE_PATH 和 PLAYWRIGHT_BROWSERS_PATH，指向现有 Playwright 与 Chromium。
# 如需真机盲测，在隔离 HOME 前指定已认证的 CODEX_HOME。
export CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
export HOME="$TMPDIR/home"
export SCIPLOT_NO_DAEMON=1 SCIPLOT_NO_BROWSER=1
export DYLD_FRAMEWORK_PATH="$(dirname "$(realpath .venv/bin/python)" | sed 's|/Python.framework/.*||'):$PWD/.local/runtime/qt/lib"
.venv/bin/python -B -m pip check
.venv/bin/ruff check --no-cache .
.venv/bin/ruff format --check --no-cache src checks development benchmarks
for js in benchmarks/sciplot_bench/raw_browser.cjs checks/workbench_browser.cjs src/sciplot_core/study/ui/*.js docs/assets/specs.js; do node --check "$js"; done
git diff --check
git diff --cached --check
skill/scripts/sciplot doctor --json
.venv/bin/python -B development/package_mac.py
export PYTHONPATH="$PWD/dist/mac/src"
export SCIPLOT_VEUSZ_ROOT="$PWD/dist/mac/third_party/veusz"
export SCIPLOT_TEST_COMMAND="$PWD/dist/mac/skill/scripts/sciplot"
"$SCIPLOT_TEST_COMMAND" doctor --json
.venv/bin/python -B -m pytest -q -p no:cacheprovider checks
.venv/bin/python -B -m pytest -q -p no:cacheprovider checks/test_process_boundaries.py
.venv/bin/python -B checks/release_check.py
node checks/workbench_browser.cjs
.venv/bin/python -B checks/verify_svg_text.py
mkdir -p "$TMPDIR/bench1" "$TMPDIR/bench4" "$TMPDIR/agent_bench"
.venv/bin/python -B -m benchmarks.sciplot_bench.run "$TMPDIR/bench1" 1
.venv/bin/python -B -m benchmarks.sciplot_bench.run "$TMPDIR/bench4" 4
.venv/bin/python -B -m benchmarks.sciplot_bench.agent_bench "$TMPDIR/agent_bench" --benchmark-version 7 > "$TMPDIR/agent_bench/reference-v7.json"
.venv/bin/python -B scripts/public_release.py --policy "$TMPDIR/policy.json" --package dist/SciPlot-15.4.0-macos-arm64.zip
```

- 浏览器回归使用已有的 Playwright 与 Chromium。需让 Node 能找到 Playwright。覆盖 1280 与 420 px、中英文、明暗主题、宿主模拟、400% PDF 视口、拼版和分图审定。进程测试在新解释器内分别验证服务和 MCP 处理并发请求后没有载入 PyQt6。基准每次应有 12 项任务和 9 份无位图的分层 SVG。
- `test_illustrator_svg.py` 审计 20 份公开图鉴 SVG、浮柱、哑铃、蜜蜂群、云雨图、矢量场和实际基准的 9 份 SVG，并用损坏的图层、引用、文字和几何反例验证失败路径。`verify_svg_text.py` 复用浏览器测试的 Node Playwright 与 Chromium，在 720 dpi 下逐字比较 6 个科学轴标题和原生 PDF 的墨迹边界，偏差必须小于 0.35 pt。
- `test_atlas.py` 解压公开合成示例，在空目录登记计算证据、重做六项提案、查询账本和试样卡，逐字节对比 20 份 PDF、20 份 SVG、工作簿和统计声明，核对每页单元格和预览像素。另用候选 ZIP 在隔离 HOME 安装，按包内 README 逐步复现。用本机私有策略扫描工作树及候选 ZIP，二者 hits 均须为 0。
- 短测做契约、数值、工程损坏、写入中断、换表和选图续改检查。多工作表 XLSX 套图追加 DSC 后移走外部文件，只改一张并核对其他图。
- 长测通过独立 CLI 进程逐张建图、撤走数据、重开核对数列、轴名和图元、输出 PDF 和 TIFF。核对原生回读摘要、像素、字体、物理尺寸和文件摘要，同时检查并发冲突、修改过期、输入错误、重复导出和破损文件。逐份读 PDF，检查嵌入字体和缺失字形，并核对代表性轴和色条的斜体、正体、字号和基线偏移。用例清单必须覆盖 rules 列表，任何失败或图面检查警告均不通过。三路并发，实际耗时依赖机器。
- 数据为合成验证表，期望值单独记录在 data/cases.json，测试只读取 data/prepared。图种变化时独立复核这些预期。检查结果和图面概览位于 .tmp_verify/release，发布前复核图面和包摘要。自动检测不提供人工签名。

## 15.0.1 本机候选

[候选验证记录](VALIDATION_15_0_1.md)包括同包复现、历史回放和逐轮基准。发布前另由独立绘图和审图人员核对 16 张指定图及 3 张配套图。真实数据、原始操作和实尺图件只留本机。旧版记录中的基准 JSON 可从相应版本的 Git 标签读取。

## 15.0 指定图复核

[本轮结果和边界](VALIDATION_15_0.md)与[合成基准](../benchmarks/sciplot_bench/README.md)分开列示。真机模型测试只使用合成资料。真实目录按明确的研究问题在本机用候选包的 Study 命令验证，不让模型猜测应画哪些图。

1. 对照清单固定 16 幅图及原料、计算定义、单位、方向和处理窗口。核对来源摘要。保留每次真实请求、原始响应、错误、修订、预检和原生预览。未授权采纳时保留待审状态。
2. 逐图按投稿尺寸检查轴、样品顺序、符号、颜色、图例、箱体高度、点间距与曲线压缩。核对原始点数、实际显示标记数和仪器提示。数据一致性与视觉审查分别记录。导出的 PDF 或 SVG 不作手工修补。
3. 单表统计用独立计算核对试样号、均值、样本 SD、SEM、四分位、实测须端和工作簿列序。用临时副本改变显示顺序、删组、再打开和重复导出，分别核对样品主色、工况深浅和组分角色。工艺阶段单独保留。待审图与已采纳图的工程戳分开核对。
4. 真实项目与图册留在用户交付目录。只提交去标识结果和合成基准报告。真机原始轨迹另在本机保留。清理临时目录前复核交付摘要和原数据完整性。

## 14.1 开发分支合成回归

- `test_controlled_units.py` 覆盖伪单位、默认单位、原始单位行缺失、统计绑定、领域包及 CLI 待核回执。`test_instrument_status.py` 在已提交的完整状态列上区分控制模式和告警，核验 PDF 与 SVG 中的空心点间距、工作簿与旧版回放。
- `test_scale_and_ink.py` 验证非负柱图跨零下帽、真实负值、显式限值、跨图范围建议、分类样品身份与换表。核对原生图例净距和 PDF、SVG 画布左边缘的实际墨迹。开发检查用本仓库入口及独立 HOME、TMPDIR，正式发行另按上节流程复验。

- `test_candidate_review.py` 从 CLI 和 stdio MCP 复核未采纳候选的检视、测量预检、局部返修、同名隔离、选择性归档、并发批注和中断回滚。`test_preflight_schema.py` 在 stdio 的 tools/list 中比对预检与提交契约，用 12 种提案与各类 revise 参数测量预检并核对文件未变。`test_candidate_lifecycle.py` 在零采纳下验证柱图换箱线图、量名修订、换表、改名、删除和组合提交，核对未改图的硬链接、归档和输入摘要。`workbench_browser.cjs` 用真实 Chromium 验证手动冷启、自动唤醒、跨课题定位、窄屏及桌面单图、卷帘点击与拖动、候选 SVG、测点、量尺、印刷实尺、派生卡、Pin 与框选。复制指令后从回环 MCP 读取意见并更新候选。确认模拟用户点击采纳前工程与正式图件均未写入，未自动拼版。

## 开发分支工作台隔离

开发与测试前同时设置 `SCIPLOT_NO_DAEMON=1` 和 `SCIPLOT_NO_BROWSER=1`，并使 HOME、TMPDIR 同属本轮 .tmp_verify。pytest 和离线基准自动静默。仅 test_workbench_daemon.py 和 workbench_browser.cjs 在独立 HOME 内为专用合成用例临时允许守护进程。前者用模拟浏览器核对打开次数，后者只用无界面 Chromium 测试同页热切换。均在结束时用 `serve --stop` 释放本轮服务。检查 `serve --status --json` 返回 running=false，避免在日用 HOME 操作。

## 证据与整稿核对

- `test_preprocessing_recipes.py` 直接取出公开范式页的公共段和各实验段，逐项在临时课题的外部 Python 进程执行。用 stdio MCP 登记、预检、提案，独立 CLI 模拟采纳后再核对试样卡和整稿账本。五组异常输入必须在写入旁证前报错。
- `test_derivation.py` 使用禁止执行的脚本和合成数据，逐项修改原件、脚本、表格与旁证。核验错误样本数、均值、SD、SEM 和剔除记录，覆盖提案至采纳之间的变动和拒绝交稿。浏览器实测点击显著性括号和柱子、查看两组及单组试样与跳转。
- `test_manuscript_ledger.py` 从 stdio MCP 与 CLI 读取同一工程，比较调用前后课题和 HOME。核对跨代改名、手工拼版、SD 和 SEM、零基线、跨图单位、投稿后返修。图鉴的剥离力柱图与小提琴图各有四组 29 个试样，量程差异应在账本中提示。
- 本地策略应含私人路径、课题标识、保护文件 SHA-256。第三方构建路径仅按核实过的二进制摘要和精确前缀识别。策略与备份仅存于忽略目录。核对 ZIP 文件 SHA-256 和包内 doctor 摘要，两者计算范围不同。

## Agent-Bench

开发端准备 tiktoken 及 o200k_base 编码缓存。参考模式要求 50/50 一次通过，局部修改与跨课题合拢意外改动率均为零，v7 前四十二及四十三题分别限 88,000 和 94,000 tokens，前三十题限 75,000，前二十五题限 68,000，前二十题限 52,000，前十五题限 40,000。原十题仍须不超过 22,000，Pin 与韧性各不超过 3,800。外部模式可指定独立 MCP 客户端或命令行模型适配器，每题最多三轮。自动测试用独立进程模拟漏改、驳回、纠正、超时和账本答复。载荷计数和自然语言任务说明见 [Agent-Bench](../benchmarks/sciplot_bench/README.md#agent-bench)。

默认 v6 保留原始断言，要求两道指定单层线宽的任务写入视图来源。使用层来源的候选在这里仍被拒绝。仅对离线参考客户端另选 `--benchmark-version 7`，使用全新目录，并将两版成绩分列。v7 用审定快照和题目指定的层地址构造完整预期分图，只允许该层线宽、该属性的显式来源和一次修订号递增。批次新增图和改投仍单独核验。题序、参考请求、首过与漂移要求保持原样。v7 仅为新增的列范围、顺序、绑定提示及图上地址调整上述四项累计预算。v6 仍按原 65,000、70,000、86,000、86,000 核验。`test_agent_bench_public_workflows` 选择 v7。日常 pytest 的长度计数不能代替离线发行核验的 o200k_base 计数。

真机验证要求本地 `codex` 在 PATH 中。仅对合成课题运行。使用全新的空目录，各题最多三轮。请保留调优前后的各次完整报告，原始轨迹仅供本机复核。工具回执与宿主用量分别统计。完成 50/50、首轮至少 48/50（第 49、50 题都须首轮通过）、局部修改及合拢漂移 0。第 43 题须在一个回合中一次合法提交，工具零报错。核对[真机报告](../benchmarks/sciplot_bench/live_codex_report.json)与[离线报告](../benchmarks/sciplot_bench/agent_bench_report.json)。

```sh
.venv/bin/python -B -m benchmarks.sciplot_bench.agent_bench "$TMPDIR/live_bench" --mode codex --jobs 4 --timeout 900
.venv/bin/python -B -m pytest -q -p no:cacheprovider checks/test_atlas.py checks/test_illustrator_svg.py
```

独立复核 `test_codex_proxy.py` 的审阅权限与越界改动反例。第 16–20 题核对原生顶轴误差、条码与峰标、跨图联动、双矢量热链接和回复包隔离。按 `test_coupled_axes.py`、`test_reference_sticks.py`、`test_scale_groups.py`、`test_live_links.py`、`test_milestones.py`、`test_rebuttal.py` 检查异常路径。工作台回归还覆盖 1:1 印刷校准、链接路径复制和跨轮次回复导出。

第 49、50 题对照图层与 PDF、SVG 实测墨迹，核对拉伸等连续曲线纯线、统计柱只带误差棒、箱线叠观测点及工作簿保留全部复测。色觉和灰度建议分别报告，均不作为这两题的失败条件。第 43 题核查两份松弛表、原件中的状态标记、频扫四联图共享图例、独立单栏数学轴标和每份工作簿的源行。另跑 test_session_replay.py 覆盖原 19 个请求，错误字段与缺失单位须明确拒绝。

第 31–42 题覆盖三维垂幕、曲面底投影、墙面投影、反应路径、取向扇形、分半矩阵、联合分布、幽灵分面、镜像谱与多段断轴、守恒流量、八轴平行坐标以及复合提案换刊。错误能垒和中间节点流量差必须先得到匹配诊断且未生成提案。核对每张导出 SVG 的图层和矢量结构、PDF 图像资源、工作表行和解释性统计。第 42 题要求先审定整批操作，再重读工程核对换刊前后两张分图的冻结数据。
工作台和应用前端都要复核真实指针在 10 px 内外的吸附、冻结读数、复制、双点量尺、纸面自由距离及退出清场。万点谱按代次分块，每次回执小于 120 KB。独立测量本机 HTTP 响应时间，避免把运行全量并发测试时的调度等待计作单独基准。

第 26–30 题检查课题色板与分组检验、浮柱和外部密度云雨图、四维双向误差、温度光谱与阶梯曲线、双框选精确返修。第 21–25 题用实际预览、文献对照图、纵向伴随曲线、组成连接带和整稿统计声明验收。92% 负对照必须准确拒收且不落提案，再用合规表成图。首轮通过要求在首回合完成所有规定阶段且无错误提交。检查每次宿主用量、工具错误和轨迹摘要。保留完整初测与复测，不用单题成绩拼接结果。

`test_proposal_preview.py`、`test_perceptual_review.py`、`test_accessibility_review.py` 覆盖校样缩放、弱信号及墨色。另验 `test_ashby.py`、`test_vertical.py`、`test_stacked_bars.py` 的几何和数据。用 `test_statistical_report.py` 对照只读调用与投稿、交付文件，覆盖摘要篡改、中断回滚、漏登检验和手工区间。工作台回归需核对下载字节。

## 跨图返修与偏好

`test_revision_queue.py` 从 MCP 和 CLI 核对图组顺序、锁、坐标、驳回、改号、部分归档、并发改写、续期和回退。调整、替换和数据修订均用真实采纳事务。浏览器在中英文、420 和 1280 px、浅暗主题下实读复制的指令，在筛选结果之外定位 Pin，检查脉冲、选择性采纳与回退。工作台与 MCP App 共用轻点和拖框操作，检查毫米尺寸、数据区间、框内地址、文字编辑和重开。
`test_preferences_recipes.py` 核对 23 个键的类型与边界，用真实工作台审定个人和课题设置。验证按领域和图种继承、单图显式例外、插图盒须与误差棒、自动和固定抽稀、离线回放。另在浏览器预览新增项、重置并撤销。

## 文件身份与采纳

`test_direct_tables.py` 从真实 stdio 和 Study 入口验证首次建图、同路径工作簿换表、未缓存公式定位、状态行、只读预检、文件替换、并发初始化与发布中断。用合成课题核对漂移、刷新、归档、合稿和采纳前的原件与图件。

test_study_paths.py 覆盖相同表名、相同或不同数据、跨目录搬动、旧记录歧义、具名表对照，以及在提案与采纳之间修改原件、脚本或表。

## 样品返修短验

按上面的开发环境设置运行以下定向检查。测试仅在临时目录写入合成工程。

```sh
.venv/bin/python -B -m pytest -q -p no:cacheprovider checks/test_revision.py checks/test_adjust_ast.py checks/test_table_inspect.py checks/test_current_contracts.py checks/test_label_integrity.py
```

重点看 test_revision_roundtrip。三张图命中 E2，选择一条拉伸曲线和一组柱值，同时更新并重开。比较未选图的修订凭据、对照系列的完整数据和样式、改动后的轴范围、图例，以及随图数据和 PDF、TIFF 文件摘要。test_revision.py 覆盖错误输入、中断和同一样品多物理量。

另见 test_paper_roundtrip。用第四张箱线图演示跨图绑定、同名排除、选择性改数、旧包过期定位与新包四类文件调换检查。test_revision.py 注入第二图渲染中断和并发改写，检查无半套交付，另测未选图变化和错误清单摘要。

关联表定向测试见 checks/test_linked.py，覆盖错量、缺单位、身份与条件冲突、交叉依赖、列重排、过期计划、改色与交付核对。只用合成数据。

## 多实验论文短验

`checks/test_paper_study.py` 在临时目录构造曲线、汇总、散点、箱线、行坐标不一致的剖面和跨工作表输入。覆盖关联失效、数字未动的复核、基准预报、追加、重开和源数据。另验同一本 Excel 的整本换入、两份同名文件互不牵连、只读一次输入和过期复核。`checks/data/cases.json` 另有逐图种输入，含新增的 11 种科学图。清单完整不代表已运行完整发布检查。

## 工程写入与输出短验

按上方设置候选包环境，用 `.venv/bin/python -B -m pytest -q -p no:cacheprovider checks/test_operations.py checks/test_adjust_ast.py checks/test_table_inspect.py` 检查同组编辑、请求失效、重复提交、并发写入、目录同步错误、跨工程版本固定、渲染进程轮换与中途失败。用候选入口的 `doctor --json` 核对实际加载包和 package_sha256。改动技能文档、启动脚本或实现后应重新构建候选包再测。

## 冻结工程回放

分别使用本机 v8.0.0、v8.1.0、v9.0.0、v10.0.0、v11.0.0、v12.0.0、v12.1.0、v13.0.0、v14.0.0 的原版代码保存合成曲线和分类柱图，封存工程、代次、对应 PDF 和 SVG，撤走测试源表。用候选包重新打开，逐字节核对工程与两种矢量文件，并逐一核验每个标签中已有的 v4 和 v5 样式快照。

v8.0.0 的 SVG 写入器为格式 2。v4 工程未保存写入器版本，原版回放需从随附的 SVG 根节点确认格式。仅对明确采用格式 2 的旧件，调用 `publication.render(..., svg=True, archive_svg_format="2")` 恢复原裁剪组和文字长度。所有工程另用当前默认写入器导出，逐字节对照 v14.0.0 重开同一工程的结果。分开报告两组摘要与默认导出差异。新建图不能指定此旧格式。

## 单目录交付验收

`checks/test_portable.py` 用空 HOME 及无效的外部依赖路径验证建图、搬动、撤走输入、返修、过期拒绝、重复提交、篡改检测和追加。另在暂存阶段模拟取消、工程被替换、目的地占用和源工程并发变化。测试按上面的环境使用打包入口。对独立归档另用系统 ditto 解压并运行 doctor，核对与构建回执相同的 package_sha256。命令不改变日用版。


单工程交付的定向检查还包括旧 XLS 导入时诊断与 JSON 分流、首次预演文件集合和专用交付选项的保护。用不同的空目录跑每个样例，避免误用既有回执。

第 44–48 题分别核对多段原件行号、有序色板和图例净距、首次引导与三种热链接字节、三批次合拢的卡片及投稿文件、颜色继承和回退。仅用临时 HOME 内的合成组会，发现工具限定指定目录并禁用最近课题。以本机 v14.0.0 的原版客户端和候选包客户端交替测量，同一工作目录、相同依赖和 o200k_base 编码。逐题核对50 题题序与题干摘要，分别统计前 48 题和全部 50 题的 MCP 请求和结果。1 和 4 进程分别预热再交替运行 12 项任务，核对 9 份分层 SVG，记录所有轮次和中位数。参考客户端累计延迟、真机每题耗时与并行实跑总耗时分开报告。

第 49、50 题用本机沙箱执行被测模型自行编写的外部脚本，只提供合成 CSV、正式手册和工具接口。独立评分器复算派生量、核对原始记录、候选 PDF/SVG 和源数据工作簿。两题都在独立 HOME 自动启动工作台，浏览器回调指向无头 Chromium，确认 URL 指向对应提案和分图，点击候选加载分层 SVG，核对提案仍待审且没有拼版。用 test_raw_bench.py 核对题序摘要、提示边界、脚本权限、变换后的线宽和失败判据。`test_general_quantities.py` 逐项核对本体、通用量名和单位组合，以及缺单位提示、统计绑定、工作簿和专用轴。评分器按原始数值识别附加统计图，逐张比对两轴、单位与 PDF/SVG 文本。原始轨迹、候选图件和提示只留在本机。

`test_measured_strokes.py` 逐套色板核对实测拉伸、DSC、松弛线型与换色，按色值读 SVG 的虚线属性和连续 PDF 笔画的实际分段。保留显式虚线反例和拟合、基线、状态标记例外。

`test_layout_and_binding.py` 用四条合成折线检查图例换列、尺寸、净距与自动刻度的一致性，覆盖真实量名缺单位、双轴统计和 MPO 主帧。工作台无头 Chromium 另验默认图组自然顺序、待审搜索、键盘与点击跳转、关闭后焦点、自定义图组和提案原字节。
