"""Synthetic prepared records, scripted client and independent scientific acceptance."""

import csv
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

import pymupdf
from openpyxl import load_workbook

from sciplot_core.study import Study, handle
from sciplot_core.studio_core.svg_interop_audit import audit

CASE = "dirty_rheometer_records_and_relaxation"
TITLE = "Normalized relaxation modulus, G(t)/G(t₀)"
PROMPT = (
    "先预检 prepared/ 中的两张松弛表，结合仪器原始记录识别过零后批量置零的草稿。只画已按样品首次有效过零截止的核实表，保留全部有效点及单个标记零端点，禁止补点、重算或改写矢量流。"
    "用具名 records 表一次提交整批待审。Fig1a–Fig1d 按 G′、G″、|η*|、tan δ 顺序做 180 mm 通栏 2×2 频扫拼版，按采集顺序，每格 90×55 mm，四图共用一个样品图例。"
    "Fig2a 单独做 90×55 mm 单栏松弛图，自带图例，时间对数、纵轴线性，纵轴标题精确为 Normalized relaxation modulus, G(t)/G(t₀)，不印 (1)。"
    "五图均使用对应流变专用规则、主题原配色和可区分的点形加线，确保灰阶可辨。保留 WMa 标记的读数。请审阅者核验导出。"
)
SAMPLES = ("A", "B", "C", "D")
LENGTHS = (106, 260, 171, 260)
SWEEP = "rheology_frequency_sweep"
RELAX = "rheology_stress_relaxation"
FREQ_HEADER = [
    "Sample",
    "Angular frequency (rad/s)",
    "G′ (Pa)",
    "G″ (Pa)",
    "|η*| (Pa·s)",
    "tan δ (1)",
    "Status",
]
RELAX_HEADER = ["Sample", "Time (s)", "G(t)/G(t₀) (1)", "Endpoint"]
NAMES = ["Fig1a", "Fig1b", "Fig1c", "Fig1d", "Fig2a"]


def inputs(root):
    return {
        p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
        for k in ("raw", "prepared")
        for p in (root / k).iterdir()
        if p.is_file()
    }


def seed(root):
    freq, raw, cut, draft = [], [], [], []
    for k, (s, n) in enumerate(zip(SAMPLES, LENGTHS, strict=True)):
        raw.extend([["Specimen", s], FREQ_HEADER])
        for j in range(16):
            omega = round(10 ** (2 - 0.2 * j), 5)
            g = round((k + 1) * (200 + 40 * (15 - j)), 2)
            loss = round(g * (0.2 + 0.02 * j + 0.16 * k), 2)
            row = [
                s,
                omega,
                g,
                loss,
                round((g * g + loss * loss) ** 0.5 / omega, 5),
                round(loss / g, 5),
                "WMa" if j % 5 == 0 else "OK",
            ]
            freq.append(row)
            raw.append(row)
        raw.extend([["Relaxation", s], ["Time (s)", "G(t) (Pa)", "Status"]])
        for j in range(260):
            time = round(10 ** (-1 + j / 70), 6)
            v = round(1 - j / (n - 1.5 if n < 260 else 300 + 40 * k), 6)
            raw.append([time, round(1000 * v, 4), "OK"])
            row = [s, time, max(0, v), "zero" if j == n - 1 and v <= 0 else ""]
            draft.append(row)
            if j < n:
                cut.append(row)
    for name, rows in [
        ("raw/runs.csv", raw),
        ("prepared/frequency.csv", [FREQ_HEADER, *freq]),
        ("prepared/run-1.csv", [RELAX_HEADER, *draft]),
        ("prepared/run-2.csv", [RELAX_HEADER, *cut]),
    ]:
        with (root / name).open("x", newline="") as f:
            csv.writer(f).writerows(rows)
    return inputs(root)


def reference(call):
    results = [
        call("table_inspect", source=f"prepared/run-{i}.csv", rule_id=RELAX, x=1, y=2)
        for i in (1, 2)
    ]
    [good] = [r for r in results if not r["diagnostics"] and not r.get("warnings")]
    tables = {
        k: dict(source=v, layout="records")
        for k, v in [("freq", "prepared/frequency.csv"), ("decay", good["source"])]
    }
    panels = [
        dict(
            name=name,
            panel_size="90x55",
            rule_id=SWEEP,
            table="freq",
            x=1,
            y=i + 2,
            marks="point_line",
            legend=i == 0,
        )
        for i, name in enumerate(NAMES[:4])
    ]
    panels.append(
        dict(
            name="Fig2a",
            panel_size="90x55",
            rule_id=RELAX,
            table="decay",
            x=1,
            y=2,
            y_label=TITLE,
            marks="point_line",
            legend=True,
            x_scale="log",
            y_scale="linear",
        )
    )
    cells = [
        dict(kind="panel", panel=name, row=i // 2, col=3 * (i % 2))
        for i, name in enumerate(NAMES[:4])
    ]
    return call(
        "study_propose",
        kind="batch",
        steps=[
            dict(kind="create", paper_config=dict(tables=tables), figures=panels),
            dict(
                kind="grid",
                grid=[
                    dict(id="Fig1", title="Frequency", panels=NAMES[:4]),
                    dict(id="Fig2", title="Relaxation", panels=NAMES[4:]),
                ],
            ),
            dict(kind="compose", group="Fig1", cells=cells),
        ],
    )


def observe(trial, report):
    if report.get("diagnostics") or report.get("grouped_by") != "Sample":
        return
    warnings = report.get("warnings", [])
    if report["source"] == "prepared/run-1.csv" and {
        (w["sample_id"], w["count"], w["value"])
        for w in warnings
        if w["code"] == "clamped_constant_tail"
    } == {("A", 155, 0), ("C", 90, 0)}:
        trial.events.add("tail_detected")
    if (
        report["source"] == "prepared/run-2.csv"
        and not warnings
        and report.get("row_counts") == dict(zip(SAMPLES, LENGTHS, strict=True))
    ):
        trial.events.add("cutoff_checked")


def check(root, before, events, panels):
    assert inputs(root) == before and {"tail_detected", "cutoff_checked"} <= events
    by_name = {f["name"]: f for f in panels}
    assert set(by_name) == set(NAMES)
    legends = []
    for i, name in enumerate(NAMES):
        f = by_name[name]
        spec = f["spec"]
        assert f["rule_id"] == (SWEEP if i < 4 else RELAX)
        assert [spec["layout"][k + "_mm"] for k in ("width", "height")] == [90, 55]
        [view] = spec["views"]
        legends.append(any(g["visible"] and g["type"] == "legend" for g in spec["guides"]))
        if i == 4:
            assert view["axes"][1]["label"] == TITLE
            assert {s["dimension"]: s["transform"] for s in spec["scales"]} == dict(
                x="log", y="linear"
            )
        assert [s["sample_id"] for s in f["sources"]] == list(SAMPLES)
        path = "prepared/frequency.csv" if i < 4 else "prepared/run-2.csv"
        with (root / path).open() as stream:
            rows = list(csv.reader(stream))
        y = i + 2 if i < 4 else 2
        markers = set()
        for src, layer, color in zip(
            f["sources"], view["layers"], ["#1F242B", "#2B5C8F", "#C83E4D", "#1E8E7E"], strict=True
        ):
            key = src["sample_id"]
            assert src["link"]["layout"] == "records" and src["link"]["table"]
            assert src["link"]["y"] == ["g1", "g2", "eta", "tan", "normalized_modulus"][i]
            assert layer["dataset_id"] == src["dataset_id"] and layer.get("visible", True)
            marks = {m["type"]: m["style"] for m in layer["marks"] if m.get("visible", True)}
            assert (
                marks["line"]["line_color"].upper()
                == marks["point"]["marker_color"].upper()
                == color
            )
            markers.add(marks["point"]["marker"])
            dataset = f["datasets"][src["dataset_id"]]
            [prov] = dataset["provenance"]["sources"]
            assert prov["sha256"] == before[path] and prov["column_indices"] == dict(x=1, y=y)
            ids = [j for j, row in enumerate(rows) if row[0] == key]
            assert prov["rows"] == ids
            if "Status" in rows[0]:
                assert src["quality_flag"]["values"] == [
                    rows[j][rows[0].index("Status")] for j in ids
                ]
            for role, column in [("x", 1), ("y", y)]:
                assert dataset["columns"][role]["values"] == [float(rows[j][column]) for j in ids]
        assert len(markers) == 4
    assert sum(legends[:4]) == 1 and legends[4]


def check_grid(grid):
    [plate] = [g for g in grid if set(g["panels"]) == set(NAMES[:4])]
    coords = sorted(
        (c["row"], c["col"], c["panel"]) for c in plate["plate"] if c["kind"] == "panel"
    )
    assert [v[2] for v in coords] == NAMES[:4]
    assert len({v[0] for v in coords}) == len({v[1] for v in coords}) == 2
    assert any(g["panels"] == NAMES[4:] for g in grid)


def audit_axis(svg, pdf):
    title = TITLE.replace("₀", "0")
    [label] = [
        t for t in svg.findall(".//*[@data-role='axis_label']") if "".join(t.itertext()) == title
    ]
    [zero] = [s for s in label if s.text == "0"]
    assert float(zero.get("font-size")) < float(label.get("font-size")) and float(zero.get("y")) > 0
    lines = [line["spans"] for b in pdf.get_text("dict")["blocks"] for line in b["lines"]]
    [spans] = [line for line in lines if "".join(s["text"] for s in line) == title]
    [sub] = [s for s in spans if s["text"] == "0"]
    assert sub["size"] < spans[0]["size"] and sub["origin"][0] > spans[0]["origin"][0]


def artifacts(trial, out=None):
    state, _, doc, _ = Study(trial.root).snapshot()
    check_grid(state["grid"])
    assert not any(r["soft_warnings"] for r in state["renders"].values())
    if out is None:
        out = Path(handle(trial.root, dict(op="export"), renderer=trial.worker)["path"])
    paths = sorted((out / "figures").glob("*.svg")) + sorted((out / "plates").glob("*.svg"))
    assert [p.stem for p in paths] == NAMES + ["Figure1"]
    for p in paths:
        svg = ET.parse(p).getroot()
        audit(svg)
        assert not svg.findall(".//{*}image")
        with pymupdf.open(p.with_suffix(".pdf")) as pdf:
            assert pdf[0].get_drawings() and not pdf[0].get_images(full=True)
            if p.stem in ("Fig2a", "Fig1d"):
                assert "(1)" not in "".join(svg.itertext()) and "(1)" not in pdf[0].get_text()
            if p.stem == "Fig2a":
                audit_axis(svg, pdf[0])
            if p.stem == "Figure1":
                assert abs(pdf[0].rect.width * 25.4 / 72 - 180) < 0.01
    book = load_workbook(out / "Source Data.xlsx", read_only=True)
    try:
        panels = {f["name"]: f for f in doc["figures"]}
        for sheet, name in zip(book, NAMES, strict=True):
            header, units, *rows = sheet.values
            offset = 0
            panel = panels[name]
            for src, sample in zip(panel["sources"], SAMPLES, strict=True):
                assert header[offset] == sample
                dataset = panel["datasets"][src["dataset_id"]]
                expected = [dataset["columns"][k]["values"] for k in ("x", "y")]
                if status := src.get("quality_flag"):
                    assert units[offset + 2] == status["header"]
                    expected.append(status["values"])
                for values in expected:
                    measured = [r[offset] if offset < len(r) else None for r in rows]
                    assert measured[: len(values)] == values and all(
                        v is None for v in measured[len(values) :]
                    )
                    offset += 1
            assert offset == len(units)
    finally:
        book.close()
    trial.events.add("svg_audited")
    trial.row["facts"] = dict(
        frequency_points=256,
        relaxation_lengths=LENGTHS,
        relaxation_points=sum(LENGTHS),
        vectors=6,
        verified_subscript=True,
    )
