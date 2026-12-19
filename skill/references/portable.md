# 一份能重开和返修的交付

用本技能旁的 `scripts/sciplot` 替代下文的 sciplot。需要同时拿到工程和整套出图时，给 `--publish-to` 一个尚不存在的目录。需要频繁试改草稿时，仍可直接保存单文件工程。

## 新建或接入已有工程

```sh
sciplot create stress.csv --rule tensile_curve --name Fig1a --sample-id A --x Strain --y "Tensile stress" --publish-to First --json
sciplot verify First --manifest-sha256 FIRST_DIGEST --json
sciplot open First --scope index --json
```

这条示例取列名 Strain 和 Tensile stress，数据应已整理为 % 和 MPa。多张图按[关联工程](linked-paper.md)提供 JSON，去掉 project_file，改用 `create --request study.json --publish-to First --json`。各图须有不同的短代号，统一按[交付说明](manuscript.md)区分正文和补图。交付包含输入工程的全部面板，不能跳过待复核统计或猜测图号。

已有单文件工程可用 `manuscript --request Paper.sciplot --expected-generation GEN --publish-to First --json` 接入。已有核验过的交付时可附加 `--since Prior --manifest-sha256 PRIOR_DIGEST`。若要汇集多工程、选择部分图、映射自定义图号、指定 TIFF 或核对外部工作簿，请继续用 manuscript 的清单与 --output-dir。单图导出仍支持 --tiff。若旧清单含 TIFF、自定义标题或外表核对，简化流程会拒绝接续，防止返修悄悄省掉约定的附件或核对。此时沿用原清单和 --output-dir。

## 搬动、重开和返修

- 整个 First 目录可改名或移动。保持内部相对路径和文件内容不变。目录不要命名为 .sciplot 文件。请另外保留成功回执里的 manifest_sha256，替换示例中的 FIRST_DIGEST。无外部摘要时 `verify First --json` 只检查目录内部是否一致，返回 manifest_pinned=false。
- `open First --scope index --json` 读取工程、图号和 generation。它不会逐个核验交付文件。先核验再交稿。impact、samples、export、deliver 也可直接读 First。工程中含入图数据、设置及已归档脚本文本，不包含整份仪器原表、未选用的数据或外部计算环境。不要执行附件。
- 若要单独续改一个草稿，可将 internal/Paper.sciplot 单独复制到目录外，以普通工程编辑。对已交付目录做正式返修时，先定位图号和数据关联，再按[一次预演和保存](transaction.md)写 plan.json。

```sh
sciplot revise First --request plan.json --publish-to Revised --json > preview.json
# 核对 preview.json，单独提取 apply_request 对象到 apply.json
sciplot revise First --request apply.json --json
sciplot verify Revised --manifest-sha256 REVISED_DIGEST --json
```

只在预演时指定新目录。直接从普通 .sciplot 文件预演首次交付时，所有面板会列为 added，没有上次交付对照表。程序自动以 First 为基准，把版本、目的地和基准摘要绑定到请求。留意 delivery.affected、delivery.reused 和 statistics_pending。若移动了输入或输出位置，请重新预演。要新增一张图，用 `create` 的 `--append-to First --expected-generation GEN --publish-to Revised`。追加同样保留原目录。

## 如何判断完成

核对退出状态、ok、generation、manifest_sha256、verified、actions 和 publication。成功后目录内含工程、PDF、对应数据、校样和同一份 manifest.json。整份交付作为一个新目录出现，原工程及原目录保持不变。输入改变、统计过期或核验失败时，先处理错误。被取消或回执丢失时先检查目标目录。重复提交已经完成的返修时，程序重新核验相同结果，返回非零、already_current 和原摘要。

**只将用户指定的对外文件交给期刊。** internal/Paper.sciplot 包含项目数据和脚本，internal/trace.xlsx 含内部来源。对外正文数据表为 source-data.xlsx，实际覆盖以 publication.sheets 为准。只有非正文代号时不会生成此表。
