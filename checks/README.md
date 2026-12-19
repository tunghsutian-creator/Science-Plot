# 日用发布验收

从候选区根目录，在能加载本机 Qt 和 Python 框架的开发环境中执行。构建需要本机 Apple Silicon、Apple Clang、SIP 6、与 PyQt6-Qt6 6.11.2 完全一致的 Qt 6.11.2 开发头文件和本机构建环境的 Python 3.14。可通过 SCIPLOT_QT_HEADERS 指定 Qt 框架头文件根目录。构建与开发测试使用同级 research-plots 的 .venv/bin/python。打包后的 CLI 有独立运行环境。构建使用 mac-build 依赖。已有开发环境的运行库版本较旧时，可将经过校验的 PyQt6-Qt6 6.11.2 arm64 wheel 用 pip install --no-deps --target 装入独立目录，仅在打包时把该目录加入 PYTHONPATH 首位。不会改动现用环境。

```sh
python development/package_mac.py
export PYTHONPATH="$PWD/dist/mac/src"
export SCIPLOT_VEUSZ_ROOT="$PWD/dist/mac/third_party/veusz"
export SCIPLOT_TEST_COMMAND="$PWD/dist/mac/skill/scripts/sciplot"
python -B -m pytest -q -p no:cacheprovider checks
python -B checks/release_check.py
```

- 短测做契约、数值、工程损坏、写入中断、换表和选图续改检查。多工作表 XLSX 套图追加 DSC 后移走外部文件，只改一张并核对其他图。
- 长测通过独立 CLI 进程逐张建图、撤走数据、重开核对数列、轴名和图元、输出 PDF 和 TIFF。核对原生回读摘要、像素、字体、物理尺寸和文件摘要，同时检查并发冲突、修改过期、输入错误、重复导出和破损文件。逐份读 PDF，检查嵌入字体和缺失字形，并核对代表性轴和色条的斜体、正体、字号和基线偏移。用例清单必须覆盖 rules 列表，任何失败或图面检查警告均不通过。三路并发，实际耗时依赖机器。
- 数据为合成验证表，期望值单独记录在 data/cases.json，测试只读取 data/prepared。图种变化时独立复核这些预期。检查结果和图面概览位于 .tmp_verify/release，发布前复核图面和包摘要。自动检测不提供人工签名。
- data/preprocessing 放可选的外部脚本示例。验证和建包都不读取它们。删除这个目录不影响任何测试。
- 旧 tests 目录内保留了少量含未提交工作的历史文件。它们不会被收集、打包或作为通过条件。

## 2.0 样品返修短验

按上面的开发环境设置运行以下定向检查。测试仅在临时目录写入合成工程。

```sh
python -B -m pytest -q -p no:cacheprovider checks/test_revision.py checks/test_local_cli.py checks/test_current_contracts.py checks/test_label_integrity.py
```

重点看 test_revision_roundtrip。三张图命中 E2，选择一条拉伸曲线和一组柱值，同时更新并重开。比较未选图的修订凭据、对照系列的完整数据和样式、改动后的轴范围、图例，以及随图数据和 PDF、TIFF 文件摘要。test_revision.py 覆盖错误输入、中断和同一样品多物理量。

另见 test_paper_roundtrip。用第四张箱线图演示跨图绑定、同名排除、选择性改数、旧包过期定位与新包四类文件调换检查。test_revision.py 注入第二图渲染中断和并发改写，检查无半套交付，另测未选图变化和错误清单摘要。

关联表定向测试见 checks/test_linked.py，覆盖错量、缺单位、身份与条件冲突、交叉依赖、列重排、过期计划、改色与交付核对。只用合成数据。

## 多实验论文短验

`checks/test_paper_study.py` 在临时目录构造曲线、汇总、散点、箱线、行坐标不一致的剖面和跨工作表输入。覆盖关联失效、数字未动的复核、基准预报、追加、重开和源数据。另验同一本 Excel 的整本换入、两份同名文件互不牵连、只读一次输入和过期复核。`checks/data/cases.json` 另有逐图种输入，含新增的 11 种科学图。清单完整不代表已运行完整发布检查。

## 工程写入与输出短验

按上方设置候选包环境，用 `python -B -m pytest -q -p no:cacheprovider checks/test_operations.py checks/test_local_cli.py` 检查同组编辑、请求失效、重复提交、并发写入、目录同步错误、跨工程版本固定、渲染进程轮换与中途失败。用候选入口的 `doctor --json` 核对实际加载包和 package_sha256。改动技能文档、启动脚本或实现后应重新构建候选包再测。

## 单目录交付验收

`checks/test_portable.py` 用空 HOME 及无效的外部依赖路径验证建图、搬动、撤走输入、返修、过期拒绝、重复提交、篡改检测和追加。另在暂存阶段模拟取消、工程被替换、目的地占用和源工程并发变化。测试按上面的环境使用打包入口。对独立归档另用系统 ditto 解压并运行 doctor，核对与构建回执相同的 package_sha256。命令不改变日用版。


单工程交付的定向检查还包括旧 XLS 导入时诊断与 JSON 分流、首次预演文件集合和专用交付选项的保护。用不同的空目录跑每个样例，避免误用既有回执。
