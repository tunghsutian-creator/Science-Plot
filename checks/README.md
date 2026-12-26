# Mac 构建与日用验收

在唯一开发仓库根目录中运行。8.0.0 全量验收应使用同一个候选包，失败、报错、跳过或警告均需处理后重验。当前发行基线为 Apple Silicon、Apple Clang、Python 3.14、SIP 6 和 Qt 6.11.2。开发入口由本仓库 .venv 提供。development/requirements-mac.txt 固定实测的构建、运行和测试依赖，可在新虚拟环境中用 pip install -r development/requirements-mac.txt 安装。Qt 开发头文件默认位于 .local/runtime/qt/lib，也可用 SCIPLOT_QT_HEADERS 指定。系统命令使用独立安装。

构建前核对 git status。先将属于发行物的新源码和技能文件纳入 Git 索引。打包器从索引核对成员，从工作树读取字节，缺失文件、额外文件和链接均会拒绝。用独立解释器编译标准库和依赖，避免本机缓存改变包内容。

```sh
export TMPDIR="$PWD/.tmp_verify"
mkdir -p "$TMPDIR"
export DYLD_FRAMEWORK_PATH="$(dirname "$(realpath .venv/bin/python)" | sed 's|/Python.framework/.*||'):$PWD/.local/runtime/qt/lib"
.venv/bin/python -B -m pip check
.venv/bin/ruff check --no-cache .
.venv/bin/ruff format --check --no-cache src checks development
for js in checks/workbench_browser.cjs src/sciplot_core/study/ui/*.js docs/assets/specs.js; do node --check "$js"; done
git diff --check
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
mkdir -p "$TMPDIR/bench1" "$TMPDIR/bench4"
.venv/bin/python -B -m benchmarks.sciplot_bench.run "$TMPDIR/bench1" 1
.venv/bin/python -B -m benchmarks.sciplot_bench.run "$TMPDIR/bench4" 4
```

- 浏览器回归使用已有的 Playwright 与 Chromium。需让 Node 能找到 Playwright。覆盖 1280 与 420 px、中英文、明暗主题、宿主模拟、400% PDF 视口、拼版和分图审定。进程测试在新解释器内分别验证服务和 MCP 处理并发请求后没有载入 PyQt6。基准每次应有 12 项任务和 9 份无位图的分层 SVG。
- `test_atlas.py` 解压公开合成示例，在空目录重做五项提案，逐字节对比 11 份 PDF、11 份 SVG 和工作簿，核对每页单元格和预览像素。另用候选 ZIP 在隔离 HOME 安装，按包内 README 逐步复现。若有本机发布策略，执行 `.venv/bin/python -B scripts/public_release.py --policy LOCAL_JSON --package ZIP` 并复核所有命中。
- 短测做契约、数值、工程损坏、写入中断、换表和选图续改检查。多工作表 XLSX 套图追加 DSC 后移走外部文件，只改一张并核对其他图。
- 长测通过独立 CLI 进程逐张建图、撤走数据、重开核对数列、轴名和图元、输出 PDF 和 TIFF。核对原生回读摘要、像素、字体、物理尺寸和文件摘要，同时检查并发冲突、修改过期、输入错误、重复导出和破损文件。逐份读 PDF，检查嵌入字体和缺失字形，并核对代表性轴和色条的斜体、正体、字号和基线偏移。用例清单必须覆盖 rules 列表，任何失败或图面检查警告均不通过。三路并发，实际耗时依赖机器。
- 数据为合成验证表，期望值单独记录在 data/cases.json，测试只读取 data/prepared。图种变化时独立复核这些预期。检查结果和图面概览位于 .tmp_verify/release，发布前复核图面和包摘要。自动检测不提供人工签名。

## Agent-Bench

在安装了 tiktoken 的开发环境里，运行 `.venv/bin/python -B -m benchmarks.sciplot_bench.agent_bench "$TMPDIR"`。十项任务都必须完成，局部修改意外改动率必须为 0。载荷计数和自然语言任务说明见 [Agent-Bench](../benchmarks/sciplot_bench/README.md#agent-bench)。

## 文件身份与采纳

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

## 单目录交付验收

`checks/test_portable.py` 用空 HOME 及无效的外部依赖路径验证建图、搬动、撤走输入、返修、过期拒绝、重复提交、篡改检测和追加。另在暂存阶段模拟取消、工程被替换、目的地占用和源工程并发变化。测试按上面的环境使用打包入口。对独立归档另用系统 ditto 解压并运行 doctor，核对与构建回执相同的 package_sha256。命令不改变日用版。


单工程交付的定向检查还包括旧 XLS 导入时诊断与 JSON 分流、首次预演文件集合和专用交付选项的保护。用不同的空目录跑每个样例，避免误用既有回执。
