# SciPlot 1.0

用本机 CLI 读入处理好的表，按图种契约画图，保留可重开的单文件工程。此版支持自己新建的 `.sciplot`，旧目录工程、旧同名文件和独立 VSZ 均保留原件并从数据重建。工程没有长期版本历史。

## 日常操作

先让 AI 明确图种、列、量和单位，用外部可复跑脚本完成单位换算、拟合、移位、归一化和统计。对于已经处理好的应变、应力表，命令如下。

```sh
sciplot doctor --json
sciplot rules --json
sciplot task create prepared.csv --rule tensile_curve --x strain --y stress --x-unit '%' --y-unit MPa --project-file Study.sciplot --json
sciplot plot open Study.sciplot --scope summary --json
sciplot plot export Study.sciplot --output-dir Selected --tiff --json
```

默认导出 PDF。加 `--tiff` 同时得到 300 dpi TIFF。导出目录必须尚不存在。多图工程通过 `--plot-id` 导出选定图。建套图、追加、重开和修改见 [AI 操作指引](skill/SKILL.md)。提交修改前先核对计划，确认后原样使用 `apply_request`。所有相对路径从调用命令的目录算起。

## 工程与验证

- [层次和写入边界](docs/ARCHITECTURE.md)及[精简计划和取舍](docs/SIMPLIFICATION.md)。
- `src/sciplot_core` 为日用源码。开发区的 `./sciplot` 用源码和同级 research-plots 中的 Python、Qt 与原生扩展。系统的 `sciplot` 使用独立部署的版本。
- [新验证说明](checks/README.md)涵盖独立打包、短测和全图种发布检查。执行验证不会切换 Mac 入口。原始第三方源码仅供开发，日用装配只带实际使用的后端子集。
- [第三方许可](docs/THIRD_PARTY_NOTICES.md)和[项目许可](LICENSE)。
