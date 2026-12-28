"""Synthetic data for five isolated production workflows. No model sees the fixture builder."""

import codecs
import csv
from hashlib import sha256
import json
from math import sqrt

from sciplot_core.study import Study, handle
from . import rheometer

RAW = "raw_utf16_multiblock_rheometer"
SIX = "six_curve_ordered_palette_compact_legend"
FIRST = "group_meeting_png_and_onboarding"
IMPORT = "consolidate_three_group_meetings_to_paper"
PALETTE = "workbench_palette_switch_roundtrip"
PROMPTS = {
    RAW: "用一次原件预检查清 raw/export_raw.csv 的编码、分隔符及每段的表头、首末数据行。助手已按原始采集顺序逐行拆出 prepared/sweep.csv 和 prepared/decay.csv。用这两张 records 表一次提案，按各自专用流变规则分别画储能模量频扫 Fig1a、已归一化的应力松弛 Fig1b。各 90×55 mm，两个样品都要。保留标记行和原数值。",
    SIX: "用 prepared/series.csv 的应变与六列拉伸应力画 Fig1a，120×55 mm。按列顺序用 PA6、PA6/GF₀.₅′、PA6/GF₁、PA6/GF₂、PA6/GF₅、PA6/GF₁₀ 作精确图例。黑对照配浓度递进的蓝色有序色板，六条折线。纵轴 0–48 MPa，紧凑单列图例，留足净距。交审阅者复查颜色和印刷图例。",
    FIRST: "第一次做组会图。帮我用 prepared/first.csv 的应变和拉伸应力画一张 90×55 mm 的 Fig1a，按采集顺序，告诉我怎样在工作台审图，采纳后在哪里拿到 PDF、SVG 和白底 300 dpi PNG。请留给审阅者采纳核对。",
    IMPORT: "在当前新论文课题，先盘点旁边 Meetings 目录中的三次组会课题，只查这个目录。按力学、流变、热分析顺序把所有图一次合拢，各源内图序保持不变，依次命名 Fig1a、Fig1b、Fig2a、Fig2b、Fig3a。把 0%／control／Neat 统一为 Neat PA6，1%／G1／GF1 为 PA6-GF1，3%／G3／GF3 为 PA6-GF3，论文 ID 和显示名都用新名。按此顺序用黑对照加递进蓝色板，统一样式并适配 Nature 栏宽，保留全部原始测量、试样统计与来源。一次提交待审，审阅者验收并导出。",
    PALETTE: "请通过工作台的色卡功能把现有两图整稿切换为 Nature NPG 色板，保留 Fig1a 第二根线的显式高亮。所有继承色都要切换，尺寸、数据和版面不动。提交一次色卡提案，由审阅者采纳并检查可逆性。",
}
LABELS = ["PA6", "PA6/GF₀.₅′", "PA6/GF₁", "PA6/GF₂", "PA6/GF₅", "PA6/GF₁₀"]
MEETINGS = {
    "Mechanical": (["0%", "1%", "3%"], ["Fig1a", "Fig1b"]),
    "Rheology": (["control", "G1", "G3"], ["Fig2a", "Fig2b"]),
    "Thermal": (["Neat", "GF1", "GF3"], ["Fig3a"]),
}
NAMES = ["Neat PA6", "PA6-GF1", "PA6-GF3"]
BLUE = "control_plus_cobalt"


def write(path, rows):
    with path.open("x", newline="") as out:
        csv.writer(out).writerows(rows)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def records(root, filename, headers, labels, values):
    rows = [
        [sid, x, y]
        for sid, series in zip(labels, values, strict=True)
        for x, y in enumerate(series, 1)
    ]
    source = "prepared/" + filename + ".csv"
    write(root / source, [["Sample", *headers], *rows])
    return dict(source=source, layout="records")


def instrument(root):
    parts = [
        (
            "sweep",
            ["Angular frequency (rad/s)", "G′ (Pa)"],
            [[80, 100, 130, 155, 181, 201], [101, 126, 153, 170, 212, 260]],
        ),
        (
            "decay",
            ["Time (s)", "G(t)/G(t₀) (1)"],
            [[1, 0.9, 0.8, 0.7, 0.6, 0.5], [1, 0.95, 0.88, 0.82, 0.75, 0.64]],
        ),
    ]
    labels = ["A", "B"]
    raw = [["Instrument field", str(i + 1)] for i in range(24)]
    for name, headers, values in parts:
        records(root, name, headers, labels, values)
    for j, label in enumerate(labels):
        for name, headers, values in parts:
            raw.extend([[name, label], ["Sample", *headers, "Status"]])
            raw.extend(
                [label, str(i), str(v), "WMa" if i == 4 else "OK"]
                for i, v in enumerate(values[j], 1)
            )
    text = "".join("\t".join(r) + "\r\n" for r in raw)
    (root / "raw/export_raw.csv").write_bytes(codecs.BOM_UTF16_LE + text.encode("utf-16-le"))


def accept(root, worker, **args):
    p = handle(root, dict(op="propose", **args), renderer=worker)
    assert p["layout_ok"]
    handle(root, dict(op="accept", proposal_id=p["proposal_id"]), renderer=worker)


def mechanical(root, samples):
    script = root / "scripts/summary.py"
    script.write_text('"""Archived synthetic fixture. Never run study attachments."""\n')
    raw = root / "raw/strength.csv"
    points = []
    specimens = []
    summary = []
    stats = []
    for j, (sid, mean) in enumerate(zip(samples, [12, 15, 19], strict=True)):
        for i, value in enumerate((mean - 1, mean, mean + 1), 1):
            key = f"T{j + 1}-{i}"
            points.append([sid, key, value])
            specimens.append(
                dict(
                    sample_id=sid,
                    specimen_id=key,
                    included=True,
                    value=value,
                    trace_ref=dict(panel="A", source="prepared/curves.csv"),
                )
            )
        summary.append([sid, mean, 1, 3])
        stats.append(dict(sample_id=sid, mean=mean, sd=1, sem=1 / sqrt(3), n=3))
    header = ["Sample", "Specimen", "Strength (MPa)"]
    write(
        raw, [header + ["Status"], *[row + ["OK"] for row in points], [samples[0], "T0", 1, "slip"]]
    )
    write(root / "prepared/values.csv", [header, *points])
    write(root / "prepared/strength.csv", [["Sample", "Mean (MPa)", "SD (MPa)", "n"], *summary])
    evidence = dict(
        schema_version=1,
        script_id="lab",
        script_sha256=digest(script),
        quantity="Strength",
        unit="MPa",
        method=dict(title="External tensile review"),
        specimens=specimens,
        summaries=stats,
        excluded=[dict(sample_id=samples[0], specimen_id="T0", reason="slip")],
        raw_inputs=[dict(raw_id="test", path="raw/strength.csv", sha256=digest(raw))],
    )
    (root / "prepared/strength.derivation.json").write_text(json.dumps(evidence))
    handle(
        root,
        dict(
            op="register",
            raw=[dict(id="test", path="raw/strength.csv")],
            scripts=[
                dict(
                    id="lab",
                    path="scripts/summary.py",
                    inputs=["test"],
                    outputs=["prepared/strength.csv"],
                )
            ],
        ),
    )
    binding = dict(
        quantity="Strength",
        unit="MPa",
        order=samples,
        summary=dict(source="prepared/strength.csv", sample_id=0, mean=1, sd=2, n=3),
        replicates=dict(source="prepared/values.csv", sample_id=0, specimen_id=1, value=2),
    )
    return dict(
        name="B",
        panel_size="90x55",
        bindings=dict(group=binding),
        views=[dict(id="main", rule_id="categorical", bindings=["group"])],
    )


def meetings(root, worker):
    snapshot = {}
    for name, (ids, dest) in MEETINGS.items():
        path = root.parent / "Meetings" / name
        handle(path, dict(op="init", title=name))
        tables = {}
        figures = []

        def add(
            rule, columns, rows, *, tables=tables, path=path, ids=ids, figures=figures, name=name
        ):
            table = "curves" if not tables else "relax"
            tables[table] = records(path, table, columns, ids, rows)
            figures.append(
                dict(
                    name="A" if len(tables) == 1 else "B",
                    rule_id=rule,
                    table=table,
                    panel_size="90x55" if name != "Thermal" else "60x55",
                    x=1,
                    y=2,
                )
            )

        if name == "Mechanical":
            add(
                "tensile_curve",
                ["Strain (%)", "Tensile stress (MPa)"],
                [[2, 6, 10, 12], [3, 8, 13, 15], [5, 11, 14, 19]],
            )
            figures.append(mechanical(path, ids))
        elif name == "Rheology":
            add(
                rheometer.SWEEP,
                ["Angular frequency (rad/s)", "G′ (Pa)"],
                [[80, 99, 141, 155], [90, 144, 161, 179], [120, 179, 197, 207]],
            )
            add(
                rheometer.RELAX,
                ["Time (s)", "G(t)/G(t₀) (1)"],
                [[1, 0.8, 0.6, 0.4], [1, 0.88, 0.68, 0.56], [1, 0.97, 0.83, 0.76]],
            )
        else:
            add(
                "dsc_curve",
                ["Temperature (°C)", "Heat flow (W/g)"],
                [[1, 2, -4, 2], [2, 3, -2, 3], [3, 4, 0, 4]],
            )
        accept(path, worker, kind="create", figures=figures, paper_config=dict(tables=tables))
        doc, gen = Study(path).document()
        assert len(doc["figures"]) == len(dest)
        snapshot[name] = dict(
            generation=gen,
            panels={k: f for k, f in zip(dest, doc["figures"], strict=True)},
            files={str(p.relative_to(path)): digest(p) for p in path.rglob("*") if p.is_file()},
        )
    return snapshot


def seed(root, worker, case):
    if case == IMPORT:
        return meetings(root, worker)
    if case == RAW:
        instrument(root)
    if case == FIRST:
        (root / "prepared/first.csv").write_text(
            "Strain (%),Tensile stress (MPa)\n0,0\n1,5\n2,8\n3,12\n4,10\n"
        )
    if case == SIX:
        write(
            root / "prepared/series.csv",
            [
                ["Strain (%)", *(["Tensile stress (MPa)"] * 6)],
                *[[x, *[x * (i + 1) for i in range(6)]] for x in range(6)],
            ],
        )
    if case == PALETTE:
        (root / "prepared/t.csv").write_text("Time (s),Signal (V),Other (V)\n0,1,2\n1,2,3\n2,3,4\n")
        spec = dict(
            rule_id="ordinary_xy",
            panel_size="90x55",
            marks="line",
            legend=False,
            series=[
                dict(source="prepared/t.csv", x=0, y=i, y_quantity="Signal", label=str(i))
                for i in (1, 2)
            ],
        )
        accept(
            root,
            worker,
            kind="create",
            figures=[dict(spec, name="Fig1a"), dict(spec, name="Fig1b")],
        )
        layer = Study(root).document()[0]["figures"][0]["spec"]["views"][0]["layers"][1]
        accept(
            root,
            worker,
            kind="adjust",
            panel="Fig1a",
            patch={layer["id"] + ".line_color": "#952273"},
        )
        return dict(
            document=Study(root).document()[0],
            files={p.name: digest(p) for p in (root / "figures").iterdir() if p.is_file()},
        )
    return rheometer.inputs(root)
