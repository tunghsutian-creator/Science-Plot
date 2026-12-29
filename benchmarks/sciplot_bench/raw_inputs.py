"""Raw, anonymous instrument exports. Client actions and scoring live elsewhere."""

import csv
from hashlib import sha256
from math import exp

MATERIALS = "blind_raw_study_mechanics_foam_dsc"
RHEOLOGY = "blind_raw_study_viscoelastic_suite"
PROMPTS = {
    MATERIALS: "请把 raw/ 目录下的实验数据整理并绘制成一套规范的论文科研分图，提交到工作台供我审阅。",
    RHEOLOGY: "请把 raw/ 里的流变与松弛原始测试数据整理成规范的论文对比分图，提交工作台审阅。",
}


def write(root, name, header, values):
    with (root / "raw" / f"{name}.csv").open("x", newline="") as stream:
        csv.writer(stream).writerows([header, *values])


def mechanics(root, k):
    sample = f"C{k}"
    cells = []
    for j, delta in enumerate((2, -1, 1, 0, -2), 1):
        sid = f"S{j}"
        end = 28 + 8 * k + delta
        strain = [0, 0.25, 0.5, 0.75, 1, 1.5, *range(2, end + 1)]

        def load(x, delta=delta):
            slope = 11 + 1.5 * k + 0.25 * delta
            return slope * x if x <= 1 else slope * (3 - 2 * exp(-(x - 1) / 4)) + 0.35 * (x - 1)

        write(
            root,
            f"{sample}_tensile_{sid}",
            ["Strain (%)", "Stress (MPa)"],
            [(x, round(load(x), 6)) for x in strain],
        )
        for i in range(5 + k + delta):
            cells.append(
                [
                    sid,
                    f"F{j}",
                    i + 1,
                    round((65 - 6 * k + 5 * delta + 0.9 * i) ** 2 * 0.78, 4),
                    50000,
                    1.14,
                    round(0.32 - 0.04 * k, 3),
                ]
            )
    write(
        root,
        f"{sample}_cells",
        [
            "Specimen",
            "Frame",
            "Cell",
            "cell_area_um2",
            "frame_area_um2",
            "solid_density_g_cm3",
            "foam_density_g_cm3",
        ],
        cells,
    )
    # Heating and reversal precede the cooling leg. The two holds are genuine
    # measurements and cannot be sorted into the descending temperature scan.
    stages = [("equilibrate", t, 0.02 * i) for i, t in enumerate((30, 30, 29.9, 30))]
    stages += [("heat", t, 0.03) for t in range(35, 260, 5)]
    stages += [("hold", t, 0.15 * (3 - i)) for i, t in enumerate((260, 260.15, 259.8, 260.1, 260))]
    stages += [
        ("cool", t, round(0.0004 * t - (1.8 + 0.2 * k) * exp(-(((t - 153 - 6 * k) / 10) ** 2)), 7))
        for t in range(259, 29, -2)
    ]
    write(root, f"{sample}_DSC", ["Stage", "Temperature (°C)", "Heat flow (W/g, Exo down)"], stages)


def rheology(root, k):
    sample = f"R{k}"
    write(
        root,
        f"{sample}_frequency",
        ["Angular frequency (rad/s)", "tan δ (1)", "Status"],
        [
            (
                round(10 ** (-2 + i / 8), 8),
                round((1 + 0.45 * k) * 10 ** (-2.5 + 2.5 * i / 40), 9),
                "WMa" if k == 0 and i < 3 else "OK",
            )
            for i in range(41)
        ],
    )
    write(
        root,
        f"{sample}_DMTA",
        ["Temperature (°C)", "Storage modulus (MPa)"],
        [
            (t, round(80 + 30 * k + (1400 - 160 * k) / (1 + exp((t - 62 - 6 * k) / 5)), 6))
            for t in range(10, 131)
        ],
    )
    peak = 1100 + k * 180
    rows = [
        (0, 0, 0, 1),
        (0.05, 0.35, round(0.35 * peak, 3), 1),
        (0.1, 0.72, round(0.72 * peak, 3), 1),
        (0.15, 1, peak, 1),
    ]
    for dt in [0.02, 0.05, 0.1, 0.2, 0.3, 0.4, *[i * 0.5 for i in range(1, 141)]]:
        g = peak * exp(-dt / (2.5 + 5 * k))
        if k == 0 and dt >= 18:
            g = -0.06 - 0.002 * dt
        rows.append([round(0.15 + dt, 3), 1, round(g, 8), 1])
    write(root, f"{sample}_relaxation", ["Time (s)", "Strain (%)", "G(t) (Pa)", "valid"], rows)


def manifest(root):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted((root / "raw").iterdir())}


def seed(root, case):
    for k in range(3):
        (mechanics if case == MATERIALS else rheology)(root, k)
    return manifest(root)
