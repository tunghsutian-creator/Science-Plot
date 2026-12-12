# 日用发布验收

从候选区根目录，在能加载本机 Qt 和 Python 框架的开发环境中执行。需要 macOS 上已编译的 Veusz 和同级 research-plots 运行环境。测试用的 Python 是它的 .venv/bin/python。

```sh
python development/package_mac.py
export PYTHONPATH="$PWD/dist/mac/src"
export SCIPLOT_VEUSZ_ROOT="$PWD/dist/mac/third_party/veusz"
export SCIPLOT_TEST_COMMAND="$PWD/dist/mac/skill/scripts/sciplot"
python -B -m pytest -q -p no:cacheprovider checks
python -B checks/release_check.py
```

- 短测做契约、数值、工程损坏、写入中断、换表和选图续改检查。多工作表 XLSX 套图追加 DSC 后移走外部文件，只改一张并核对其他图。
- 长测通过独立 CLI 进程逐张建图、撤走数据、重开核对数列、轴名和图元、输出 PDF 和 TIFF。核对原生回读摘要、像素、字体、物理尺寸和文件摘要，同时检查并发冲突、修改过期、输入错误、重复导出和破损文件。逐份读 PDF，检查嵌入字体和缺失字形，并核对代表性轴和色条的斜体、正体、字号和基线偏移。71 例必须覆盖 rules 列表，任何失败或图面检查警告均不通过。三路并发，实际耗时依赖机器。
- 数据为合成验证表，期望值单独记录在 data/cases.json，测试只读取 data/prepared。图种变化时独立复核这些预期。检查结果和图面概览位于 .tmp_verify/release，发布前复核图面和包摘要。自动检测不提供人工签名。
- data/preprocessing 放可选的外部脚本示例。验证和建包都不读取它们。删除这个目录不影响任何测试。
- 旧 tests 目录内保留了少量含未提交工作的历史文件。它们不会被收集、打包或作为通过条件。
