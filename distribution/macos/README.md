# macOS 本地分发构建

## What installed verification covers

New builds record the checkout-relative copy policy for active application
sources, including the shipped SciPlot skill, its generated dispatch and the
canonical Welcome script in `Contents/Resources/distribution-source`. A
local verification fails before launch if a selected source is missing,
changed, or an unplanned member appears in the active payload. Native
relocation, launcher modes and runtime execution are checked separately.
Older manifests can still report a working launcher/runtime but their source
payload is marked `partial`.

The installed manifest checks consistency with the original build; it does not
authenticate an arbitrary bundle. The release's independently held whole-bundle
digest verifies transport, and the public release's normal signature and
notarization rules still apply.


此目录构建带 Python、Qt、Veusz 和 Python 运行依赖的 `SciPlot.app`。
双击应用即可选择「打开项目」或「连接 AI」；连接和使用说明从「连接 AI」进入，科研任务继续由外部 AI 驱动现有公开接口。
应用将 `.sciplot` 声明为可编辑的文档类型。关联到本应用的文件走 Qt 文件打开事件。
单图项目直接打开；多图项目在窗口里选图，不会自动打开第一张图。核对后可把坐标轴标题或主刻度写回同一个文件。
AI 在同一项目里加图后，点「读取最新版本」可选择新图，当前图不会被自动切换。
在 Finder 再次打开已打开的项目时，窗口会读取已保存的新版本，保留当前图；待确认的保存或正在输入的修改不会被覆盖。
普通 XY 图可按曲线 ID 改线色；「文件」菜单可单独导出当前图的 PDF 或 300 dpi TIFF，不改项目原文件。
已知图 ID 时，也可以用 `sciplot plot editor 文件 --figure 图ID` 直接打开对应的图。
CLI 和 MCP 使用包内 `Contents/MacOS/sciplot`；用户按欢迎页生成的连接配置操作。
程序不安装内部模型，不写入 Codex 或其它 AI 工具的配置。

在当前已通过 Doctor 的 macOS 开发环境中构建。把产物和验证输出放在仓库外。准备发行时先只构建，由下面的 release 命令统一验证搬移后的最终包：

```bash
artifact_root=$(mktemp -d "$HOME/SciPlot-release.XXXXXX")
"${SCIPLOT_PYTHON:-.venv/bin/python}" -m distribution.macos.build \
  --out "$artifact_root/SciPlot.app"
```

构建器不下载依赖，也不复制整台机器或整个仓库。源码目录必须包含当前 Python 对应的 Veusz 编译模块；构建环境里已安装的 SciPlot 版本也必须与源码一致。任一项不符都不会创建应用。它读取 `pyproject.toml` 的运行依赖与
`studio` 和 `mcp` extras，并带上 Veusz 使用的 Matplotlib、Setuptools；递归解析当前环境中
已安装的依赖与所选 extras，记录确切版本。复制标准库、应用源码、公开 skill、Veusz
源码、界面资源及依赖许可证，排除 editable `.pth`、缓存、项目和原始实验数据。
Qt 分发范围限定为 Veusz 的 Widgets/SVG/打印栈及其依赖，不带 QML、多媒体模块。
源码在复制前后比较身份，复制期间发生修改会中止构建。包内保留构建工具源码，
移除 editable 安装元数据中的开发机源路径；原始 Python 工具链构建配置仍是历史元数据，
运行时不借此加载外部库，也不将本包作为开发编译环境。
开发测试范围和私有语料清单仅保留在源码仓库，不随应用提供。从源码仓库运行 `sciplot verify`
执行开发测试或查看其记录；检查已安装应用请用包内的 `sciplot doctor` 或 `sciplot smoke`。

所有非系统 Mach-O 依赖都会复制到包内并改成相对 `@loader_path` 引用（必要时通过包内
短链接，适配没有 linker header padding 的扩展）；Veusz helpers
与 PyQt 使用同一份包内 Qt。构建器拒绝任何缺失依赖、出包链接或残留的非系统绝对库路径，
修改后的二进制使用 ad-hoc 签名。原开发环境和第三方源二进制不改写。
Finder 入口由本机 Clang 编译为一个在同一进程中启动包内 Qt 文件入口的小型启动程序，构建需要
Apple Command Line Tools；终端用户不需要编译器。
这个版本提供可重复执行的构建过程与版本/源码身份清单，不宣称字节级可重现。

`--out` 必须是尚不存在的 `.app`，不会覆盖用户已放好的应用。验证用新 evidence 目录，
清除继承的 Python/Qt/SciPlot 路径，并把 PATH 限制为系统目录；随后运行 Doctor、生成
欢迎页、运行现有的无界面 Qt 导出 smoke，并用官方 MCP SDK 读取欢迎页生成的连接配置，
实际发现 daily 工具和调用能力接口。默认跑 quick smoke；加 `--smoke` 则改跑完整
runtime smoke，不重复跑 quick。验证不调用模型，也不等于真实 AI 客户端完成用户任务。
构建成功本身不等于验证通过，应查看 `verification.json`。
验证在启动包内代码前检查源文件身份和原生依赖，并在结束后比较应用的完整文件内容、
权限与内部链接。任何检查失败、异常退出或超时都会保留失败报告；退出码为零但 JSON
状态失败同样不能通过。欢迎页提供不含数据、路径、
错误全文或密钥的 `feedback.json`；本地页面下载用内嵌内容，避免浏览器阻止 file 链接下载。

候选归档使用独立的新目录：

```bash
"${SCIPLOT_PYTHON:-.venv/bin/python}" -m distribution.macos.release \
  --app "$artifact_root/SciPlot.app" \
  --out "$artifact_root/candidate"
```

命令先在私有目录生成并解压待发布 ZIP，再用其**确切解压应用**执行完整 runtime smoke 和一次官方 Daily MCP 首图校验。首图校验包括选列、原始测量、前后预览、一次保存、新 stdio 与绘图引擎恢复保存回执，以及当前版和历史版的 PDF、300 dpi TIFF 和 Source Data。失败时不发布 ZIP。默认单独验证构建时不运行此首图流程。

开发机可在同一发行命令加 `--codex /path/to/codex`，选择检查真实 Codex App Server 的连接。它只读取同一个合成项目已经保存的回执，不重复选列、绘图、审批或导出。实际检查包括临时 Codex 配置、同一包内可执行文件、完整 Daily 工具契约、任务契约、回执与当前归档版本，以及先前文档的文件校验。未显式要求时，不把 Codex 探针加到发行门槛。此前独立的完整 Codex 脚本只是可选诊断，不是重复执行的必需 CI。

已有一次完整候选验证，也可单独验证同一构建的连接，而不重做首图。将该应用的两份未修改的 Welcome 配置放入同一目录。如果该应用移动过，用其新位置重新生成 Welcome 配置：

```bash
python -m distribution.macos.codex_probe \
  --codex "$(command -v codex)" \
  --verification "$artifact_root/candidate/verification/verification.json" \
  --connection-directory "$welcome_directory" \
  --command "$app/Contents/MacOS/sciplot" \
  --output "$artifact_root/codex-transport"
```

缺少有效本地回执时，此方式会停止，不会默默回退到绘图。省略 `--verification` 则明确选择此前独立的完整脚本诊断。两种脚本都不修改日用 Codex 配置、不启动模型回合，不等同于真人验收、Finder 或真实模型任务。每次结果记录在新的证据目录中；失败记录不会被覆盖。

候选归档结果包含 `release.json`、`SHA256SUMS` 和新用户说明。
默认渠道是 candidate，不表示已具备公开分发身份。已由维护者完成签名/公证的应用可加
`--public`，强制验证 Developer ID、附加公证票据和 Gatekeeper；不通过则不生成公开 ZIP。
命令不会签名、上传或发布。公开包的技术门槛和独立用户/干净机器验收必须分别记录。
完整边界与用户指南见 [PUBLIC_BETA.md](../../docs/PUBLIC_BETA.md)。

要验证搬移后的包：

```bash
verify_root=$(mktemp -d "$HOME/SciPlot-verify.XXXXXX")
"${SCIPLOT_PYTHON:-.venv/bin/python}" -m distribution.macos.build --verify-existing \
  --out '/新位置/SciPlot.app' --verify "$verify_root/moved"
```

首次放置应用后双击它，即可打开已有 .sciplot 项目或点「连接 AI」查看连接指南；或以 `Contents/MacOS/sciplot --welcome --no-open --out DIR`
生成可审阅的中文说明、环境检查和两种 MCP 配置片段。移动应用后，若两份旧片段已保存在同一目录，
可从**新位置**用 `Contents/MacOS/sciplot --welcome --check-connection DIR` 只读检查旧片段。
此检查不启动 MCP，也不修改文件或客户端。请从新位置重新生成片段，手工更新客户端命令并重连，
再实际调用 `sciplot_capabilities`。欢迎页默认只写入临时目录；不会安装配置、登录账户或调用付费模型。

使用流程以应用生成的欢迎页为准。历史包内 launcher 仍可做静态识别和完整性检查，
不再作为欢迎页的操作步骤。移动应用需要更新 MCP 路径；移动交付快照不是工程迁移。

离屏 Qt 文件事件和原生编辑测试不等于安装后在 Finder 双击的验收。
验证范围必须分别记录：本机启动与依赖封闭审计、另一台没有 Python/Qt/Homebrew 的干净
Mac、macOS 版本/架构兼容、Developer ID 签名与公证、真实小白任务测试。这里生成的包
没有 Developer ID 签名或公证；ad-hoc 签名不能替代发行身份认证。本机成功不能替代
干净机器或小白验收，也不承诺其它 macOS 版本及 CPU 架构。

技术依据：[Qt 官方部署说明](https://doc.qt.io/qt-6/macos-deployment.html)、
[Python 官方 macOS 说明](https://docs.python.org/3.13/using/mac.html)、
[官方 MCP 配置说明](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)。

在未打开项目的窗口，也可以点「从数据继续已保存的图」。输入原始数据的绝对路径
（外部原件已移动时可输入原记录路径），再明确选择包含项目的文件夹。SciPlot 不会在
启动时搜索。匹配到当前图时进入原编辑器；匹配到明确的已保存历史修订时，仅核对该
版本的图和数据，不能在历史视图里编辑。不创建新项目、不更新原件路径。
