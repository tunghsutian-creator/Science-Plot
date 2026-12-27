"""Prepared synthetic measurements, independent of the drawing declarations."""

from sciplot_core.study import handle, Study
from .agent_inputs import csv

CURTAIN = "waterfall_3d_operando_spectra"
SURFACE = "surface_3d_floor_contour"
SHADOW = "scatter_3d_wall_shadows"
ENERGY = "reaction_free_energy_pathway"
ROSE = "polar_orientation_rose"
MATRIX = "triangle_correlation_matrix"
JOINT = "joint_marginal_coupling"
FACET = "facet_grid_ghost_traces"
MIRROR = "mirror_spectra_and_multibreak"
FLOW = "alluvial_energy_conservation"
PARALLEL = "parallel_coordinates_screening"
BATCH = "batch_and_whole_paper_retarget"

PROMPTS = {
    CURTAIN: "用 prepared/xrd.csv 的原位 XRD 角度、温度、强度画 Fig1a，按温度分层绘制三维垂幕瀑布叠谱，保留所有谱点及半透明垂幕，纯矢量交付。",
    SURFACE: "用 prepared/grid.csv 的两个配方因子和强度画 Fig1a 三维连续着色响应曲面。把等高线投影到底面 Zmin，再用 prepared/observed.csv 叠加实测点和到底面的垂线。共用一个色条。",
    SHADOW: "用 prepared/catalysts.csv 的前三列绘制 Fig1a 三维散点图。第四列按数值连续着色。在底面和两面背墙均作投影点、垂线。投影不是新观测。",
    ENERGY: "用 prepared/co2.csv 做 Fig1a 两条催化剂 CO₂RR 自由能路径。稳态平台，TS1 用平滑鞍点拱线。对 Cu (eV) 的 *COOH 到 TS1 加决速步双箭头。先提交错误标注 ΔG‡ = 0.88 eV 验证拒收，再用正确标注 ΔG‡ = 0.60 eV 提交。",
    ROSE: "用 prepared/saxs.csv 的角度和强度绘制 Fig1a 拉伸薄膜 SAXS 取向玫瑰图，180° 半圆，扇形面积与强度成正比，角度为扇区中心。",
    MATRIX: "用 prepared/corr.csv 的 6×6 已算好构效相关系数方阵画 Fig1a。上三角用双极色阶和按绝对值映射面积的气泡，下三角按背景明暗自动黑白反白显示数值，对角线写变量名。色程 −1 至 1。",
    JOINT: "Fig1a 用顶层 joint_plot 做联合分布，主散点取 prepared/points.csv，顶部柱形边际取 prepared/hist.csv 的外部直方统计，右侧纵向实色填充边际取 prepared/kde.csv 的外部核密度。精确对齐净绘图框，标明派生关系。",
    FACET: "用 prepared/traces.csv 做 Fig1a 150×112.5 mm 变温折线分面，温度为两行、配方为三列，共用坐标范围。条带表头，每格都以浅灰色显示其余各组的幽灵参照线，不能把参照线重复算作实测。",
    MIRROR: "一次新建两张。Fig1a 用 prepared/ir.csv 共享波数轴，上方实测谱，下方标准参考谱倒置且保留正刻度。Fig1b 用 prepared/range.csv 画响应折线，双轴限 0–100，纵轴做两处 // 断轴，省略 10–35 和 50–80。",
    FLOW: "先用 prepared/draft.csv 提交 Fig1a 三级机械能耗散桑基图，验证中间节点流量不守恒会被拒收。随后用给定的 prepared/energy.csv 闭合表正式绘图，保持中间节点严格守恒、平滑流带和节点流量标签，不自行调整数值。",
    PARALLEL: "用 prepared/screen.csv 的十五种配方绘制 Fig1a 平行坐标图。按表头次序画八个独立物理量标尺，保留各列的刻度、名称和单位。突出已选最优配方 S07、S12，其他线退灰。",
    BATCH: "在现有 Nature 课题先提交单个 batch，依次只把 Fig1a 曲线线宽改为 1.2 pt、用 prepared/dense.csv 创建 Fig1b 88×55 mm 双系列分组柱（纵轴 Strength (MPa)，A:Cold 到 B:Hot 在 y=10 标 *** 括号，轴限自动）、再把二图从左到右同排拼入 Fig1，单栏图占两格，两图中间留一格间隔。审阅者采纳后重新查看课题，再将整稿一次改投 Wiley，核对数据不变。",
}

SCANS = [
    (x, t, (z + i * 2) + (5 if j == (i + 2) else 0))
    for i, t in enumerate((300, 350, 400, 450))
    for j, (x, z) in enumerate(
        zip(range(10, 70, 5), (2, 4, 7, 4, 3, 2, 8, 12, 8, 3, 1, 2), strict=True)
    )
]
GRID = [
    (x, y, z)
    for y, row in zip((10, 20, 40), ((2, 4, 5, 6), (6, 8, 7, 5), (5, 6, 3, 1)), strict=True)
    for x, z in zip((1, 2, 5, 7), row, strict=True)
]
OBS = [(1.5, 15, 8), (2, 20, 9), (6, 30, 6)]
CATS = [(1, 3, 2, 10), (2, 6, 9, 15), (3, 7, 4, 20), (4, 2, 5, 30), (6, 8, 8, 23)]
STEPS = [
    ("CO2", "state", 0.1, 0),
    ("*COOH", "state", 0.34, -0.15),
    ("TS1", "ts", 0.94, 0.23),
    ("*CO", "state", 0.01, -0.37),
    ("CO", "state", -0.12, -0.63),
]
VARIABLES = ("Yield", "Time", "Load", "Area", "Rate", "Heat")
CORR = [
    [1, 0.25, -0.95, 0.5, 0.75, -0.2],
    [0.25, 1, 0.6, 0.75, -0.21, 0.89],
    [-0.95, 0.6, 1, -0.09, 0.31, 0.66],
    [0.5, 0.75, -0.09, 1, -0.26, 0.58],
    [0.75, -0.21, 0.31, -0.26, 1, 0.77],
    [-0.2, 0.89, 0.66, 0.58, 0.77, 1],
]
TRACES = [
    (s, t, x, 5 * i + 3 * j + y * (i + j + 1))
    for i, s in enumerate("ABC")
    for j, t in enumerate((30, 50))
    for x, y in enumerate((1, 2, 5, 6, 3, 2, 4, 3))
]
EDGES = [
    ("Load", "Elastic", 3),
    ("Heat", "Elastic", 2),
    ("Heat", "Viscous", 5),
    ("Elastic", "Stored", 5),
    ("Viscous", "Loss", 5),
]
AXES = [
    ("Force", "N"),
    ("Time", "s"),
    ("Stress", "MPa"),
    ("Voltage", "V"),
    ("Current", "A"),
    ("Mass", "g"),
    ("Energy", "J"),
    ("Temp", "K"),
]
SAMPLES = [
    [
        f"S{i:02d}",
        *[
            round(0.01 * (j + 1) * ((i * j + 3 * i + 5) % 17 + 2), 3) if j != 7 else 293 + 2 * i
            for j in range(8)
        ],
    ]
    for i in range(15)
]
TABLES = {
    CURTAIN: [("xrd", "Angle (°),Temp (K),Signal (V)", SCANS)],
    SURFACE: [
        (name, "A (%),B (%),Stress (MPa)", rows)
        for name, rows in (("grid", GRID), ("observed", OBS))
    ],
    SHADOW: [("catalysts", "Load (N),Time (s),Yield (%),Energy (J)", CATS)],
    ENERGY: [("co2", "Step,Kind,Cu (eV),Ag (eV)", STEPS)],
    ROSE: [
        (
            "saxs",
            "Angle (°),Intensity (%)",
            list(zip(range(15, 180, 30), (1, 4, 9, 16, 10, 4), strict=True)),
        )
    ],
    MATRIX: [
        (
            "corr",
            "Variable," + ",".join(VARIABLES),
            [[k, *v] for k, v in zip(VARIABLES, CORR, strict=True)],
        )
    ],
    JOINT: [
        (
            "points",
            "Load (N),Time (s)",
            [(0.1, 1), (0.2, 2), (0.3, 2.4), (0.32, 3), (0.48, 3.2), (0.5, 2)],
        ),
        ("hist", "Load (N),Count", [(0.1, 1), (0.2, 1), (0.3, 2), (0.4, 0), (0.5, 2)]),
        (
            "kde",
            "Time (s),Density",
            [
                (0.5, 0.03),
                (1, 0.12),
                (1.5, 0.32),
                (2, 0.61),
                (2.5, 0.51),
                (3, 0.26),
                (3.5, 0.12),
                (4, 0.04),
            ],
        ),
    ],
    FACET: [("traces", "Sample,Temperature (K),Time (s),Signal (V)", TRACES)],
    MIRROR: [
        (
            "ir",
            "Wavenumber (cm⁻¹),Measured (V),Standard (V)",
            [(1000, 1, 1), (1120, 6, 3), (1240, 3, 2), (1420, 2, 5)],
        ),
        ("range", "Time (s),Power (W)", [(1, 1), (4, 6), (45, 39), (51, 42), (92, 85), (98, 98)]),
    ],
    FLOW: [
        (name, "source_node,target_node,value", rows)
        for name, rows in (("draft", EDGES[:-1] + [("Viscous", "Loss", 4)]), ("energy", EDGES))
    ],
    PARALLEL: [
        ("screen", "Sample," + ",".join(f"{name} ({unit})" for name, unit in AXES), SAMPLES)
    ],
    BATCH: [
        ("curve", "Time (s),Voltage (V)", [(1, 2), (2, 1), (3, 3)]),
        ("dense", "Sample,Cold (MPa),Hot (MPa)", [(s, 9.99, 9.9) for s in "ABCDE"]),
    ],
}


def seed(root, worker, case):
    for name, head, rows in TABLES[case]:
        csv(root, name, head, rows)
    if case == BATCH:
        a = dict(
            name="Fig1a",
            rule_id="ordinary_xy",
            source="prepared/curve.csv",
            x=0,
            y=1,
            panel_size="88x55",
        )
        review = handle(
            root, dict(op="propose", kind="create", journal="nature", figures=[a]), renderer=worker
        )
        handle(root, dict(op="accept", proposal_id=review["proposal_id"]), renderer=worker)
        return Study(root).document()[0]["figures"][0]
