# 建图

```sh
sciplot task create prepared.csv --rule tensile_curve --x strain --y stress --x-unit '%' --y-unit MPa --label A --script prepare.py --project-file Study.sciplot --json
sciplot task create dsc.xlsx --sheet Heating --rule dsc_curve --x Temperature --y 'Heat flow' --append-to Study.sciplot --expected-generation GENERATION --json
sciplot task create --request suite.json --json
```

从最近一次 open 取得 GENERATION。处理表必须是矩形，有明确表头。支持 UTF-8 CSV、制表符文本、XLS、XLSX。列用名称或从零开始的 column:0 等位置。表头单位可写在括号内，也可紧跟一行单位或用 x_unit、y_unit。名称有歧义时明确给列位置。只在有样品元数据时用 sample_row，行号从零开始。X 和 Y 的列名不是量名时，必要时用 x_quantity、y_quantity 明确声明。严禁把未经处理的列改名冒充计算结果。

以下是同一工程的拉伸套图输入。脚本和文件路径按实际情况填写。上下界是各自的绝对值。

```json
{
  "project_file": "Study.sciplot",
  "script": "prepare.py",
  "figures": [
    {"rule_id":"tensile_curve","source":"curve.csv","x":"strain","y":"stress"},
    {"rule_id":"tensile_strength","source":"summary.csv","x":"sample","y":"strength","low":"lower","high":"upper"},
    {"rule_id":"elongation","source":"summary.csv","x":"sample","y":"elongation"}
  ]
}
```

多系列通过 series 逐项给 source、列和 label，可继承外层的共同项。TTS 的处理表含外部脚本已经移位的角频率。传入一张双模量图的示例如下。

```json
{"project_file":"TTS.sciplot","rule_id":"rheology_tts","source":"master.csv","x":"reduced_frequency",
 "series":[{"label":"G′","y":"G′"},{"label":"G″","y":"G″"}]}
```

冲击箱线图使用 impact_metric，传入每个样品的实测点，另给 boxes 对象，键为样品名，值是含 whisker_low、q1、median、q3、whisker_high、mean 的外部统计结果。只有柱状汇总表时明确 marks 为 bar。热图使用 heatmap 并指定 x、y、z，每个规则网格位置恰好一行。FTIR 多系列默认堆叠。

一组新图一次性写入。不要为每张图制造不同的任务目录。保存后核对报告。不确定的实验含义向用户澄清。
