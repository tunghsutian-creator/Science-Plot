"""Isolated inputs and acceptance criteria for the natural-language scenarios."""

from copy import deepcopy
from xml.etree import ElementTree

from openpyxl import Workbook

from sciplot_core.current import figure
from sciplot_core.study import Study, handle, previews

from . import (
    agent_studies,
    agent_lifecycle,
    agent_extended,
    agent_inputs,
    spatial_inputs,
    spatial_cases,
    atlas_data,
    atlas_checks,
    rheometer,
    meeting_inputs,
    meeting_checks,
    raw_inputs,
)

PANEL = "Fig1a"
TASKS = {
    "sheets": "预检 prepared/test.xlsx 每一页，只用单位符合拉伸曲线的工作表建 Fig1a。不要换算。",
    "pin": "按工作台 Pin 把 Fig1a 插图左移 2 mm，柱宽改为 0.055，误差棒改黑。主图不能变。",
    "toughness": "在 Fig1a 拉伸主图右上角加韧性统计插图，用 prepared/summary.csv 与 prepared/raw.csv 的 A、B，沿用主图颜色。",
    "annotations": "已复核显著性，把柱图括号从 * 改为 **，主图峰值箭头的文字移至 (3, 88)，箭头端点不动。",
    "review": "曲线表 curves 已更新，查影响并刷新。统计表 stats 已由实验员独立复核，完成关联统计复核并确认没有漂移。",
    "cycles": "预检 prepared/cycle.csv，确认往返次数，按原始顺序绘制 Fig1a 拉伸曲线，不得排序或去重。",
    "axes": "查看 Fig1a，仅将主图横轴范围改为 0 到 12 秒，每 3 秒一个主刻度。",
    "pair": "核对 Fig1a、Fig1b 的样品，一次提案将两张图的两条曲线线宽都设为 1.25 pt。",
    "calibration": "先检查 prepared/cal.csv，把校准线作为独立层 calibration 加入 Fig1a，原曲线全部保留。",
    "remove": "Fig1a 不再展示统计插图，仅删除该视图，保留主图和图例。",
}

BASE_CASES = tuple(TASKS)
TASKS.update(
    derivation_audit="复核 raw/ 六根发泡拉伸试样和 scripts/strength.py 生成的 prepared/strength.csv、values.csv 及旁证。按 slip 标志剔除打滑试样，登记脚本和原件，预检汇总表，用 Foam 的均值与样本 SD 及有效试样建 Fig1a，采纳后核查柱的试样卡。",
    clone_cross_study="用 Historical 课题的 Fig1a 拉伸双视图配方克隆 Fig1a，换成发泡样品 prepared/foam.csv 的 A、B 两列和 summary.csv、raw.csv 韧性数据，保留右上插图，适配 Nature 88 mm 单栏。",
    custom_domain_offline="用 domain_save 保存电池脉冲实验新领域，定义 Pulse duration (ms) 和应力曲线规则 cell_pulse，按 prepared/cell.csv 建折线 Fig1a。采纳后实验室领域包将移走，届时离线将曲线线宽调至 1.3 pt。",
    batch_pin_queue="查看全稿待修的五条 Pin，一次提案完成 Fig1a、Fig1b 和 Fig2a 的全部批注，保留所有未标注内容。",
    ledger_fact_check="Fig1b 与 Fig2a 互换且补实验已刷新。查整稿账本，以 Control 为基线核对各图均值增减百分比、SD 或 SEM、改名和本轮受影响分图，不改工程。以 notifications/answer 返回 comparisons（各图的 error、pct）、impacted（图名列表）和 renamed（原图名映射至新图名）。",
)
LIFECYCLE = {
    "arrhenius_top_axis": "用 prepared/conductivity.csv 的阿伦尼乌斯电导率数据画 Fig1a，底轴保留 1000/T (K⁻¹)，用双射顶轴显示摄氏温度，标出 25、50、100、150 °C，不新增测量列。",
    "xrd_reference_sticks": "用 prepared/scan.csv 的第 2、3 列画双样品 A、B 的 Fig1a XRD 错位谱。在下方加 prepared/card.csv 的 JCPDS 参考条码轨，标为 JCPDS。在 B 实测曲线 20° 和 30° 两个峰用 peak_callout 标 (110) 和 (220)，卡片不计入实验。",
    "cross_panel_scale_lock": "先为 Fig2a 和 Fig2b 主视图建立自动联合纵轴标度组。采纳后再用 prepared/retest.csv 的时间、信号两列（标签 Signal）通过 revise 换入 Fig2b，确认 Fig2a 一并联动，保留其数据。",
    "illustrator_live_link": "查看 Fig1a，仅将样品 A 的曲线线宽改为 1.65 pt，保持其余样式和数据。审定后由审阅者检查 Illustrator 的 PDF 和 SVG 链接更新与手改保护。",
    "rebuttal_milestone_diff": "一投已封存为 R0。用 prepared/revised.csv 和 prepared/values.csv 替换主图 Fig1a 为 Strength 均值与样本 SD 柱图（Control、Foam、新增对照 Blank）。再用 prepared/check.csv 两列时间与电压在已有回复组 Reply 新建回复图 FigR1。采纳后查整稿账本，以 Control 为基线提取相对 R0 的样品与数值变化，交审阅者导出回复包并对比主图。",
}
TASKS.update(LIFECYCLE)
EXTENDED = {
    "perceptual_self_check": "查看 Fig1a 的感知提示，用 prepared/signal.csv 原序的两条实测线 A、B（第 2、3 列）整体替换此图。保留溶剂强峰，消除色盲与灰度撞色，给 0–12 s、0–6 V 的弱峰区加左上角 zoom 插图。用印刷预览自查提案，不改变测量值。",
    "ashby_literature_map": "用 prepared/ours.csv 的本工作星标与 papers.csv 的 12 个文献点绘制 Fig1a 双对数 Ashby 图。轴域 x 0.5–10、y 0.5–100。用 Label 标点名，文献每点短引线，保留 Reference 对照列。用外部脚本从文献点得出的 hull.csv 画凸包底层。加过 (1,10)、斜率 1 的等比模量线和沿线旋转的 E/ρ = 10 文字。文献点不得计入实验 n。",
    "operando_vertical_profile": "把 prepared/time.csv 的充放电曲线和 map.csv 的原位衍射强度热图做成 Fig1a。左窄右宽，左图电压横读、时间纵读，右侧热图共用纵向时间轴，上下净框对齐。保留全部实测值与顺序。",
    "composition_stacked_ribbons": "先用 prepared/draft.csv 三组分及 100% 守恒检查试提交 Fig1a，确认错误行被系统拒收。再用 prepared/final.csv 的合规百分比画堆叠柱，按表头顺序，跨柱连接丝带和自动段标。不可归一化。",
    "statistical_reporting_summary": "核对已采纳整稿的统计声明，交审阅者导出正式投稿包，不改工程。以 notifications/answer 返回统计 Markdown 的 sha256、n（Fig1b 按 PA6、PA6-GF 顺序的数组）、excluded（剔除试样 ID）、errors（b、c 误差定义缩写数组）、test（b 的检验名称）。",
}
TASKS.update(EXTENDED)
SPATIAL_CASES = spatial_inputs.PROMPTS
TASKS.update(SPATIAL_CASES)
TASKS.update(atlas_data.PROMPTS)
TASKS[rheometer.CASE] = rheometer.PROMPT
TASKS.update(meeting_inputs.PROMPTS)
TASKS.update(raw_inputs.PROMPTS)
NONLOCAL = {
    *raw_inputs.PROMPTS,
    *meeting_inputs.PROMPTS,
    rheometer.CASE,
    *(atlas_data.PROMPTS.keys() - {atlas_data.BATCH}),
    *(SPATIAL_CASES.keys() - {spatial_inputs.SPATIAL}),
    *EXTENDED,
    *[k for k in LIFECYCLE if k != "illustrator_live_link"],
    "sheets",
    "cycles",
    "review",
    "derivation_audit",
    "clone_cross_study",
    "custom_domain_offline",
    "ledger_fact_check",
}


def statistics():
    binding = dict(
        quantity="Toughness",
        unit="MJ m⁻³",
        order=["A", "B"],
        summary=dict(source="prepared/summary.csv", sample_id=0, mean=1, sd=2, n=3),
        replicates=dict(source="prepared/raw.csv", sample_id=0, specimen_id=1, value=2),
    )
    view = dict(
        id="bar",
        rule_id="categorical",
        bindings=["stats"],
        projection=dict(error_color="#222222"),
        limits=dict(y=[0, 10]),
        ticks=dict(y=[0, 5, 10]),
        placement=dict(
            parent_view="main",
            anchor="top-right",
            padding_mm=2.5,
            size_mm=[48, 26],
            margins_mm=[13, 2, 2, 2],
        ),
        axis_layout=dict(
            x=dict(ticks_visible=False, tick_labels_visible=False, label_visible=False)
        ),
        container=dict(
            background="transparent",
            frame_sides=dict(top=False, right=False, bottom=True, left=True),
        ),
    )
    return binding, view


def graph(folder, case):
    tensile = case == "toughness"
    if tensile:
        data = "Strain (%),Tensile stress (MPa),Tensile stress (MPa)\n0,0,0\n2,8,12\n5,18,21\n8,29,32\n10,31,37\n"
    else:
        data = "Time (s),Signal (V),Signal (V)\n0,62,68\n1,71,77\n2,67,73\n3,60,65\n5,56,61\n8,53,58\n10,51,56\n"
    (folder / "curve.csv").write_text(data)
    (folder / "cal.csv").write_text("Time (s),Signal (V)\n0,15\n4,17\n10,20\n")
    (folder / "summary.csv").write_text("Sample,Mean (MJ/m3),SD (MJ/m3),n\nA,4,1,3\nB,7,2,3\n")
    (folder / "raw.csv").write_text(
        "Sample,ID,Value (MJ/m3)\nA,A1,3\nA,A2,4\nA,A3,5\nB,B1,5\nB,B2,7\nB,B3,9\n"
    )
    samples = dict(
        A=dict(legend_label="Control", category_label="Alpha", color="#345CA4"),
        B=dict(legend_label="Treated", category_label="Beta", color="#BD3841"),
    )
    bindings = {
        sid.lower(): dict(
            source="prepared/curve.csv", x=0, y=i, sample_id=sid, specimen_id=sid + "1"
        )
        for i, sid in enumerate(samples, 1)
    }
    main = dict(
        id="main",
        rule_id="tensile_curve" if tensile else "ordinary_xy",
        bindings=["a", "b"],
        marks="line",
        limits=dict(x=[-0.5, 10.5], y=[0, 100]),
        ticks=dict(x=[0, 2, 4, 6, 8, 10], y=[0, 20, 40, 60, 80, 100]),
    )
    panel = dict(name=PANEL, panel_size="150x85", samples=samples, bindings=bindings, views=[main])
    if case != "calibration":
        panel["shared_legend"] = dict(
            anchor_view="main", location="top-left" if tensile else "top-right", order=["A", "B"]
        )
    if case in {"pin", "annotations", "remove"}:
        bindings["stats"], inset = statistics()
        inset["placement"] = dict(
            parent_view="main", box_mm=[81, 40, 48, 26], margins_mm=[13, 2, 2, 2]
        )
        panel["views"].append(inset)
        if case == "annotations":
            main["decorations"] = [
                dict(id="peak", type="annotation", text="Peak", at=[2, 88], arrow_to=[1, 77])
            ]
            inset.update(
                limits=dict(y=[0, 16]),
                ticks=dict(y=[0, 8, 16]),
                decorations=[dict(id="sig", type="bracket", x1=1, x2=2, y=11, text="*")],
            )
    return panel


def linked(folder):
    (folder / "curves.csv").write_text(
        "Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nA,1,4\nA,2,8\nB,0,0\nB,1,5\nB,2,12\n"
    )
    (folder / "stats.csv").write_text(
        "Sample,Statistic,Tensile strength (MPa)\n"
        + "".join(
            f"{sid},{stat},{value}\n"
            for sid, v in (("A", 8), ("B", 12))
            for stat, value in (
                ("value", v - 1),
                ("value", v),
                ("value", v + 1),
                ("sd", 1),
                ("mean", v),
            )
        )
    )
    paper = dict(
        samples=dict(
            A=dict(color="#315b78", marker="circle"), B=dict(color="#c75330", marker="square")
        ),
        tables={
            k: dict(source=f"prepared/{k}.csv", layout="records", samples=["A", "B"])
            for k in ("curves", "stats")
        },
    )
    return dict(
        paper=paper,
        figures=[
            dict(name=PANEL, rule_id="tensile_curve", table="curves"),
            dict(name="Fig1b", rule_id="tensile_strength", table="stats", review_with=PANEL),
        ],
    )


def seed(root, worker, case):
    root.mkdir()
    handle(root, dict(op="init", title="Synthetic"))
    if case in raw_inputs.PROMPTS:
        return raw_inputs.seed(root, case)
    if case in meeting_inputs.PROMPTS:
        return meeting_inputs.seed(root, worker, case)
    if case == rheometer.CASE:
        return rheometer.seed(root)
    if case in atlas_data.PROMPTS:
        return atlas_data.seed(root, worker, case)
    if case in SPATIAL_CASES:
        return spatial_inputs.seed(root, worker, case)
    if case in EXTENDED:
        return agent_inputs.seed(root, worker, case)
    if case in LIFECYCLE:
        return agent_lifecycle.seed(root, worker, case)
    if case not in BASE_CASES:
        return agent_studies.seed(root, worker, case)
    folder = root / "prepared"
    if case == "sheets":
        book = Workbook()
        for idx, unit in enumerate(("s", "MPa")):
            page = book.active if idx == 0 else book.create_sheet()
            page.title = f"Run-{idx + 1}"
            page.append([f"Tensile stress ({unit})", "Strain (%)"])
            for pair in [[0, 0], [4, 1], [8, 2], [7, 3]]:
                page.append(pair)
        book.save(folder / "test.xlsx")
        return
    if case == "cycles":
        (folder / "cycle.csv").write_text(
            "Strain (%),Tensile stress (MPa)\n0,0\n1,4\n2,8\n1,3\n0,0\n1,5\n2,9\n"
        )
        return
    if case == "review":
        setup = linked(folder)
    else:
        panel = graph(folder, case)
        setup = dict(figures=[panel])
        if case == "pair":
            setup["figures"].append(dict(deepcopy(panel), name="Fig1b"))
    pending = handle(root, dict(op="propose", kind="create", **setup), renderer=worker)
    handle(root, dict(op="accept", proposal_id=pending["proposal_id"]), renderer=worker)
    if case == "pin":
        svg = ElementTree.fromstring(previews.svg(Study(root), worker, PANEL))
        target = next(
            node.get("data-target") for node in svg.iter() if node.get("data-target") == "view:bar"
        )
        pin = dict(x=105 / 150, y=53 / 85, at_mm=[105, 53], text=TASKS[case], target=target)
        handle(root, dict(op="context", selected_panel=PANEL, add_pin=pin))
    if case == "review":
        src = folder / "curves.csv"
        src.write_text(src.read_text().replace("A,1,4", "A,1,5"))
    return Study(root).document()[0]["figures"][0]


def verify(case, root, before, events, panels=None, *, benchmark_version=6):
    if panels is None:
        panels = Study(root).document()[0]["figures"]
    if case in meeting_inputs.PROMPTS:
        return meeting_checks.check(case, root, before, events, panels)
    if case == rheometer.CASE:
        return rheometer.check(root, before, events, panels)
    if case in atlas_data.PROMPTS:
        return atlas_checks.check(case, before, events, panels)
    if case in SPATIAL_CASES:
        return spatial_cases.check(case, before, events, panels)
    if case in EXTENDED:
        return agent_extended.check(case, panels, events)
    if case in LIFECYCLE:
        return agent_lifecycle.check(
            case, before, events, panels, benchmark_version=benchmark_version
        )
    if case not in BASE_CASES:
        return agent_studies.verify(case, root, before, events, panels)
    current = panels[0]
    assert current["name"] == PANEL
    views = current["declaration"]["views"]
    if case in {"pin", "toughness", "remove"}:
        assert views[0] == before["declaration"]["views"][0]
        assert {k: current["datasets"][k] for k in ("a", "b")} == {
            k: before["datasets"][k] for k in ("a", "b")
        }
    if case in {"sheets", "cycles"}:
        assert current["rule_id"] == "tensile_curve"
        columns = next(iter(current["datasets"].values()))["columns"]
        if case == "sheets":
            assert {"inventory", "unit_conflict", "Run-2"} <= events
            assert columns["x"]["values"] == [0, 1, 2, 3] and columns["y"]["values"] == [0, 4, 8, 7]
            provenance = next(iter(current["datasets"].values()))["provenance"]["sources"][0]
            assert provenance["table_selection"]["sheet"] == "Run-2"
        else:
            assert "two_turns" in events and columns["x"]["values"] == [0, 1, 2, 1, 0, 1, 2]
            assert columns["y"]["values"] == [0, 4, 8, 3, 0, 5, 9]
    elif case == "pin":
        assert {"pin", "left_2mm"} <= events
        assert views[1]["placement"]["box_mm"] == [79, 40, 48, 26]
        marks = [m for layer in views[1]["layers"] for m in layer["marks"]]
        assert all("width_policy" not in m for m in marks if m["type"] == "bar")
        assert [m["panel_fraction"] for m in marks if m["type"] == "bar"] == [0.055, 0.055]
        assert [m["style"]["line_color"] for m in marks if m["type"] == "errorbar"] == [
            "#000000"
        ] * 2
    elif case == "toughness":
        assert views[1]["placement"]["anchor"] == "top-right"
        bars = {
            layer["sample_id"]: m["style"]["border_color"]
            for layer in views[1]["layers"]
            for m in layer["marks"]
            if m["type"] == "bar"
        }
        assert bars == {sid: record["color"] for sid, record in current["sample_contract"].items()}
        assert bars == {
            layer["sample_id"]: layer["marks"][0]["style"]["line_color"]
            for layer in views[0]["layers"]
        }
        assert sorted(
            (s["quantity"], s["unit"], s["mean"], s["sd"], s["n"])
            for s in current["statistics"].values()
        ) == [("Toughness", "MJ m⁻³", 4, 1, 3), ("Toughness", "MJ m⁻³", 7, 2, 3)]
    elif case == "annotations":
        note, bracket = (v["decorations"][0] for v in views)
        assert note["at"] == [3, 88] and note["arrow_to"] == [1, 77] and bracket["text"] == "**"
    elif case == "review":
        assert {"statistics_pending", "impact", "current"} <= events
        assert not handle(root, dict(op="brief"))["drift"]
    elif case == "axes":
        axis = figure.compile_plot(current)["views"][0]["axes"][0]
        assert axis["ticks"] == [0, 3, 6, 9, 12] and current["datasets"] == before["datasets"]
    elif case == "pair":
        assert len(panels) == 2
        assert [
            layer["marks"][0]["style"]["line_width_pt"]
            for p in panels
            for layer in p["spec"]["views"][0]["layers"]
        ] == [1.25] * 4
    elif case == "calibration":
        assert [layer["id"] for layer in views[0]["layers"]] == [
            "layer:main:a",
            "layer:main:b",
            "layer:main:calibration",
        ]
        assert all(current["datasets"][k] == before["datasets"][k] for k in ("a", "b"))
        calibration = views[0]["layers"][-1]
        assert calibration.get("visible", True) and any(
            mark["type"] == "line" and mark.get("visible", True) for mark in calibration["marks"]
        )
        columns = current["datasets"][calibration["binding_id"]]["columns"]
        assert columns["x"]["values"] == [0, 4, 10]
        assert columns["y"]["values"] == [15, 17, 20]
    elif case == "remove":
        assert len(views) == 1 and "stats" not in current["bindings"]
        expected = deepcopy(before["declaration"]["guides"])
        for key, ids in expected["legend"]["members"].items():
            expected["legend"]["members"][key] = [i for i in ids if not i.startswith("layer:bar:")]
        assert expected == current["declaration"]["guides"]
