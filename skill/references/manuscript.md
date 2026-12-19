# 正文和补充图统一交付

画布另存的原生整页请用[整页交接](study.md#整页交接)，每次保留整张画布。准备对外材料用[单图投稿候选](study.md#单图投稿候选)，勿复制整个交接包。以下说明适用于常规绘图工程。

需要把可续改的工程也封装进目录时，按[单工程交付](portable.md)使用 --publish-to。以下 --output-dir 示例只交付图和数据。

先 `open` 核对工程、关联身份、独立图、坐标和待复核统计。对[具名标准表](linked-paper.md)创建的一篇论文，直接给工程路径就能交付所有面板。名称用 1 至 31 位字母或数字开头的代号，可含短横线或下划线。忽略大小写仍须唯一，避开 Contents、Trace 和 History。

把 FIRST_GEN 与 NEW_GEN 换成各次预先核过的工程 generation。可从 `open --scope index` 或[一次返修](transaction.md)的保存回执取得。清单摘要则来自相应的交付回执。用 release.json 时去掉命令行的 `--expected-generation`，在每个 `projects` 条目中分别填写 `expected_generation`。省略工程摘要时读取当时的最新版本，无法保证它是此前看过的那一版。

```sh
sciplot manuscript --request Paper.sciplot --expected-generation FIRST_GEN --output-dir First --json
sciplot manuscript --request Paper.sciplot --expected-generation FIRST_GEN --verify First --manifest-sha256 FIRST_DIGEST --json
sciplot manuscript --request Paper.sciplot --expected-generation NEW_GEN --since First --manifest-sha256 FIRST_DIGEST --output-dir Revised --json
sciplot manuscript --request Paper.sciplot --expected-generation NEW_GEN --verify Revised --manifest-sha256 NEW_DIGEST --json
```

每次保留返回的 `manifest_sha256` 在包外。`--since` 用上次已确认的整稿目录及摘要，按面板身份比较中间多次改动。换了交付格式、删图、重编号或换工程时先重新确认完整清单，另建基准。校验会检查每个文件摘要、面板身份、渲染与数据、工作簿内容。包摘要不提供数字签名。

- 打开 `proof.pdf` 看缩览和变化前后的图。较大的返修包首页先列最多四项变化及核表范围。缩览上标出变化对照页码，上游也在本次对照中时，复核页会标明相应曲线的页码。`changes.csv` 给出面板状态和 PDF 摘要。`review.csv` 累积列出单元值、重复测量、复核依据和可比较的显示字段变化，完整的数据来源和样式记录见 JSON。
- 单图 PDF 位于 `figures/`，`data/` 里的 CSV 和 JSON 与它们同名。旧数据未变时沿用核验过的导出。`reviewed` 表示仅复核依据变化，重发受影响的面板，数值未变。图片排版和拼版由外部工具负责。

## 投稿表与内部核对表

- 将正文面板命名为 `Fig2a`、`Fig2c`，无子图的整图可用 `Fig3`。补图用 `S7a`、`S10`。工程里名字不适合投稿时，在下方 `panels` 映射中明确指定代号。不要给没画的图补号。同一图号不可混用整图和子图，也不能重复同一个字母。
- 对外只取 `source-data.xlsx`。每个已选正文图号单独一页，按图号和子图字母排序。顶部是按本次交付的单图 PDF 内嵌的预览，点击标题跳到对应的数据区，再点击数据区标题返回。默认用响应量作为标题，也可在清单顶层提供 `titles`，只给已选正文图设置简短的说明。说明由提交者核对，不用它改量名、单位或样品。
- 曲线按样品和条件给出实际 X/Y，异长留空。热图按样品给出位置和色值，数值网格保留 X/Y/Z。均值和误差柱保留均值与样本标准差，显式区间保留上下界。箱线图给出构成箱体的个体测量。表中不带原始仪器附加列、未画的统计重复、数据路径或内部追踪字段。
- 交付及 `--verify` 返回 `publication.sheets`、`embedded_images`、`checked_numbers`、`excluded_si` 和 `unmapped`。以这些字段确认实际范围。正文和无法识别的代号混在一起时会停止。全部是补图或非正文代号时仅产出内部表，`publication.file` 为 null。未选面板、拼图和照片不会自动补入。核验会逐格比对数字和标题，检查图片摘要、位置和双向跳转。
- `internal/trace.xlsx` 供自己核对，包含选中的正文和补图。Contents、Trace 可点击跳转。Trace 可按样品、条件、工作表、来源和复核上游筛选。Row mask 记录共享表上明确选用的行标记。Series source 是该系列当初取数的文件，Latest checked table 是最近一次核过的整表。只更新一个样品后其他系列可能来自较早的文件，入图值保持一致。表内含样品名和源文件名，分享前检查隐私。

旧版整稿包（格式 2）的 `source-data.xlsx` 和局部 `deliver` 的工作簿仅供核对，不能当成上述投稿表。旧整稿包可以按原摘要验证，也可用作本次 `--since` 的基准。不要把内部包整体发给期刊。

## 选择范围、TIFF 和外部核表

要核对旧投稿表、选部分面板或合并多份工程，用下列结构保存为 `release.json`，把命令里的 `Paper.sciplot` 换成该文件名。工程和工作簿路径从该清单目录解析。省略 `panels` 则选择此工程所有面板。多工程交付只读，相同样品 ID 表示同一身份。程序核对关联图的单位、标签、点形和条件颜色，不能猜测无标识的独立数据、同步不同工程或自动配对未声明的依赖。

```json
{"tiff":true,"titles":{"Fig1a":"Tensile stress–strain curves"},"projects":[
  {"file":"Paper.sciplot","project_id":"PROJECT_ID",
   "reference":"submission.xlsx",
   "regions":[{"panel":"Fig1a","sheet":"Figure 1","start":"A7"},
              {"panel":"Fig1b","sheet":"Figure 1","start":"A514","condition_heading":"Opening"}]},
  {"file":"Other.sciplot","project_id":"OTHER_ID","panels":{"S2b":"plot:ID"}}
]}
```

只核表时保存含 `regions` 的对象为 `regions.json`，执行 `sciplot check-workbook Paper.sciplot --workbook submission.xlsx --request regions.json --json`。工作簿只读，不执行公式。检查明确映射的数据矩形和末尾空行。整稿响应的 `references` 分开列出 `compared` 和 `not_mapped`。核表计数包含非空标题。一旦映射不符，先核对单元格和输入，再重新交付。不要为了通过校验覆盖旧表。若新数据理应与原投稿表不同，请使用另存的已核对新版或明确按新数据出包，并如实说明未对照旧表的范围。

| 表格形式 | 可用声明 |
| --- | --- |
| 双列曲线或剖面 | 默认 `layout=block`。第一行每组样品，第二行带单位的量名，接着 X/Y 或位置/Z 数值。`sample_headers` 可选 `display`、`id`、`id condition`、`id, condition` |
| 按标签分区的双列曲线 | `"row_kind":{"heading":"Series","include":"Reading","exclude":["Marker"]}`。每组有类型、X 和 Y。只有明确列出的辅助行可排除，返回排除计数 |
| 汇总柱 | 默认四列依次为条件、统计类型、样品、量值。先均值、样本标准差，再逐个测量。可用 `condition_heading` 和 `individual_label` |
| 分类单值或每组一个散点 | `layout=by_condition`。每个条件一组样品和值，或样品和 X/Y。若列组顺序不同，`condition_order` 必须完整列出各条件 |
| 单条件箱线图 | `layout=individual`。按样品列出每个测量值 |

使用 `condition_labels` 显式映射条件名称，须能区分各组。`input_header` 和 `response_header` 仅能提供同量同单位的原表拼写。比较范围外的图片、文字、公式和未映射值由外部核对。

### 复核后锁定外部工作簿

`check-workbook` 返回整本文件的 `reference_sha256`。先看 `excluded_rows` 和未映射区，逐组核准标记、延长线等辅助数据。内审 PDF 显示跳过的行数，按各区段累计，同一行中的多个样品只计一次。仅凭摘要无法确认取值或科研方法正确。

独立复核后保存该摘要。再次核表时将它放在请求的 `regions` 旁边，生成整稿时放在对应的 `projects[]` 项内，与 `reference` 和 `regions` 同级。只移目录仍可验证。重存工作簿即使只改了排除行或元数据也可能改变摘要，遇到不符先查版本和差异，不自动用新摘要覆盖。旧请求可省略此字段，省略时只核对本次输入，不约束上次核准的版本。

## 已有独立柱图

新工程优先在具名表声明 `review_with`。已有独立柱图可先用 category_ids 绑定样品，再按下例向 `revise` 提交计划。先核对上游和重复测量，再提交返回的 `apply_request`。软件校验均值、样本标准差和对应误差区间，不会从代表曲线计算统计结果。

```json
{"mode":"plan","expected_generation":"GEN","statistics":[
 {"plot_id":"plot:BAR","sample_id":"A","condition":"dry","unit":"MPa","mean":8,"sd":1,"values":[7,8,9],
  "review_with":{"plot_id":"plot:CURVE","dataset_id":"source:0"}}
]}
```
