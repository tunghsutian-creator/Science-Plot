"""Synthetic observations and reviewed input fixtures for the five spatial workflows."""

from math import sin
from statistics import stdev
from xml.etree import ElementTree as ET

from sciplot_core.study import Study, handle, previews
from .agent_inputs import csv, external

GROUPED = "screenshot_palette_grouped_archetype"
CLOUD = "window_span_and_raincloud"
TRADE = "bubble_4d_tradeoff_cross"
FAMILY = "parametric_curves_step_zoom_callout"
SPATIAL = "box_pin_spatial_revision"
PALETTE = ["#17365D", "#D55E00", "#36ADA1", "#DDAA33"]
SAMPLES = ["A", "B", "C", "D", "E"]
TEMPS = ["25 °C", "60 °C", "90 °C"]
IMPACT = [-2, -1, 0, 0, 1, 2]
TRAJECTORY = [4, 6, 8, 6, 4, 3]
PROMPTS = {
    GROUPED: "按参考图的四个色号 #17365D、#D55E00、#36ADA1、#DDAA33 依序设论文色板。用 prepared/strength.csv 和 repeats.csv 的三种复合材料各三个温度画 Fig1a，原生簇状分组柱展示均值 ± SD，按温度分色，刻度朝内。按已登记的检验给 B 的 25 °C 与 90 °C 两根子柱加显著性括号，保留方法和 p 值。检查色觉与色板提示。",
    CLOUD: "做一张左右双视图 Fig1a。左边用原生区间浮柱画四种配方的发泡窗口 Tc 到 Tm，横排或标注两端数值。右边用冲击试样、给定箱线汇总和外部 kde.csv 做原生云雨图，左半云、居中箱线、右边防撞的全部试样点。使用已有核密度和带宽，不再计算。",
    TRADE: "用 prepared/summary.csv 与 specimens.csv 画五种材料的 Fig1a 强韧权衡图，断裂伸长率横轴、拉伸强度纵轴。按同一批试样在两轴都画均值 ± SD 交叉误差十字，每组 n=5。填料含量 wt% 连续映射点色，比吸收能 J/g 按面积映射气泡，保留连续色条和标定气泡图例，保留两维试样证据。",
    FAMILY: "一次建两张图。Fig1a 把 family.csv 的 12 条变温光谱用单根温度连续色条编码，不要逐条文字图例。弱特征区 x=1 到 4、y=1 到 30 做左上放大插图，父图上要虚线框与两条角点引线。Fig1b 用 rate.csv 的实测点画后阶梯倍率曲线，保持真实点数。",
    SPATIAL: "请读取跨图返修队列的两条框选批注，按框选数据范围和另一框的位置对 Fig1a 一次局部调整。两条都按 ID 销账，主曲线和其他属性完全保留。",
}

# Only this external fixture script computes the density. The renderer receives a table.
KDE = """import csv,math
from pathlib import Path
p=Path("prepared")
rows=list(csv.reader((p/"impact.csv").read_text().splitlines()))[1:]
with (p/"kde.csv").open("w",newline="") as out:
    writer=csv.writer(out)
    writer.writerow(["Sample","Impact (kJ/m2)","Density"])
    for sample in sorted(set(row[0] for row in rows)):
        values=[float(row[2]) for row in rows if row[0]==sample]
        bandwidth=0.65
        for i in range(-8,9):
            y=sum(values)/len(values)+i/2
            d=sum(math.exp(-0.5*((y-v)/bandwidth)**2) for v in values)/(len(values)*bandwidth*math.sqrt(2*math.pi))
            writer.writerow([sample,y,round(d,7)])
"""


def boxes():
    return {
        s: dict(mean=v, whisker_low=v - 2, q1=v - 1, median=v, q3=v + 1, whisker_high=v + 2)
        for s, v in zip(SAMPLES[:4], [8, 10, 13, 15], strict=True)
    }


def seed(root, worker, case):
    if case == GROUPED:
        groups = [
            (s, t, 32 + i * 4 - j * 5)
            for i, s in enumerate(SAMPLES[:3])
            for j, t in enumerate(TEMPS)
        ]
        csv(
            root,
            "strength",
            "Sample,Condition,Mean (MPa),SD (MPa),n",
            [(s, t, v, 1, 3) for s, t, v in groups],
        )
        csv(
            root,
            "repeats",
            "Sample,Condition,Specimen,Strength (MPa)",
            [(s, t, f"{s}{j}", v + j) for s, t, v in groups for j in [-1, 0, 1]],
        )
        csv(
            root,
            "tests",
            "Sample,Condition 1,Condition 2,Method,Sidedness,p,Symbol",
            [("B", TEMPS[0], TEMPS[2], "Welch t-test", "two-sided", 0.000255, "***")],
        )
    elif case == CLOUD:
        csv(
            root,
            "windows",
            "Sample,Tc (°C),Tm (°C)",
            [(s, 95 + i * 7, 142 + i * 6) for i, s in enumerate(SAMPLES[:4])],
        )
        csv(
            root,
            "impact",
            "Sample,Specimen,Impact (kJ/m2)",
            [
                (s, f"{s}{j}", values["mean"] + dv)
                for s, values in boxes().items()
                for j, dv in enumerate(IMPACT)
            ],
        )
        csv(
            root,
            "boxes",
            "Sample,Mean,Whisker low,Q1,Median,Q3,Whisker high",
            [(s, *v.values()) for s, v in boxes().items()],
        )
        external(root, "density.py", KDE)
    elif case == TRADE:
        csv(
            root,
            "summary",
            "Sample,Elongation (%),SD X (%),n X,Strength (MPa),SD Y (MPa),n Y,Filler (wt%),Energy (J/g)",
            [
                (
                    s,
                    10 + 6 * i,
                    stdev(range(5)),
                    5,
                    14 - 2 * i,
                    stdev(range(0, 10, 2)),
                    5,
                    2 + i * 3,
                    10 + 10 * i,
                )
                for i, s in enumerate(SAMPLES)
            ],
        )
        csv(
            root,
            "specimens",
            "Sample,Specimen,Elongation (%),Strength (MPa)",
            [
                (s, f"{s}{j}", 8 + i * 6 + j, 10 + 2 * j - 2 * i)
                for i, s in enumerate(SAMPLES)
                for j in range(5)
            ],
        )
    elif case == FAMILY:
        csv(
            root,
            "family",
            "Wavelength (nm),Signal (a.u.),Temperature (°C)",
            [
                (x, j + x * x + (3 if x == 2 else 0), 25 * j)
                for j in range(1, 13)
                for x in range(12)
            ],
        )
        csv(root, "rate", "Cycle,Rate (A/g)", list(enumerate(TRAJECTORY)))
    else:
        assert case == SPATIAL
        csv(
            root,
            "trace",
            "Time (s),Signal (V)",
            [
                (
                    i / 2,
                    round(1.5 + 0.15 * sin(i) + (0.8 if i == 14 else 0) + max(0, i - 16) * 1.5, 4),
                )
                for i in range(21)
            ],
        )
        fig = dict(
            name="Fig1a",
            panel_size="120x75",
            rule_id="ordinary_xy",
            source="prepared/trace.csv",
            x=0,
            y=1,
            marks="line",
            limits=dict(x=[0, 10], y=[0, 10]),
        )
        proposal = handle(root, dict(op="propose", kind="create", figures=[fig]), renderer=worker)
        handle(root, dict(op="accept", proposal_id=proposal["proposal_id"]), renderer=worker)
        svg = ET.fromstring(previews.svg(Study(root), worker, "Fig1a"))
        view = svg.find(".//{*}g[@data-view-id='main']")
        origin, t, w, h = map(float, view.get("data-plot-mm").split(","))
        targets = list(
            dict.fromkeys(
                g.get("data-target")
                for g in view.iter()
                if g.get("data-target", "").startswith(("view:", "layer:"))
            )
        )
        for (a, b, c, d), text in [
            ((0.5, 0.68, 0.32, 0.24), "把框选区间放大成插图并带虚线引出框与双角引线"),
            ((0.04, 0.04, 0.39, 0.43), "把放大插图放到这个框的位置"),
        ]:
            left, top, width, height = origin + a * w, t + b * h, c * w, d * h
            box = [left / 120, top / 75, (left + width) / 120, (top + height) / 75]
            pin = dict(
                kind="box",
                text=text,
                target="view:main",
                box=box,
                x=(box[0] + box[2]) / 2,
                y=(box[1] + box[3]) / 2,
                box_mm=[round(n, 2) for n in [left, top, width, height]],
                targets_in_box=targets,
                view_relative_box=dict(view_id="main", box=[a, b, c, d]),
                data_box=dict(
                    view_id="main",
                    x=[round(a * 10, 5), round((a + c) * 10, 5)],
                    y=[round((1 - b - d) * 10, 5), round((1 - b) * 10, 5)],
                ),
            )
            handle(root, dict(op="context", selected_panel="Fig1a", add_pin=pin))
        _, ctx, doc, _ = Study(root).snapshot()
        return doc["figures"][0], ctx["panel_pins"]["Fig1a"]
