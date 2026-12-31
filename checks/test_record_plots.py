"""Native alluvial and parallel geometry retains the prepared table and its audit."""

import json
from copy import deepcopy

import pymupdf
import pytest

from sciplot_core.current import figure, project, public_data, view_graph
from sciplot_core.plot_backends.figure_plan import drawing_plan
from test_paper_ink import build, render


EDGES = """source_node,target_node,value,stage_from,stage_to,group
A,C,3,1,2,I
B,C,2,1,2,II
B,D,5,1,2,II
C,E,5,2,3,I
D,F,5,2,3,II
"""


def flow(root, text=EDGES, **opts):
    path = root / "flow.csv"
    path.write_text(text)
    return dict(dict(rule_id="alluvial_flow", name="Fig1a", source=str(path)), **opts)


def profiles(root, **opts):
    path = root / "samples.csv"
    path.write_text(
        "Sample,Force (N),Time (s),Power (W),Mass (g),Score\nA,10,1,5,20,6\nB,20,10,6,15,1\nC,30,100,7,10,9\n"
    )
    axes = [
        dict(column=1, name="Force", unit="N", limits=[10, 30]),
        dict(column=2, name="Time", unit="s", scale="log", direction="descending"),
        dict(column=3, name="Power", unit="W", limits="auto"),
        dict(column=4, name="Mass", unit="g"),
    ]
    return dict(
        dict(rule_id="parallel_coordinates", name="Fig1b", source=str(path), axes=axes), **opts
    )


def paths(f, part):
    nodes = drawing_plan(figure.compile_plot(f))
    return {n["row"]: json.loads(n["settings"]["geometry"]) for n in nodes if n.get("part") == part}


def test_flow(tmp_path):
    f = build(flow(tmp_path))
    streams = paths(f, "ribbon")
    assert len(streams) == 5
    for edge in streams.values():
        pts = edge["points"]
        assert 0 < edge["opacity"] <= 0.42 and edge["cubic"] and edge["fill"]
        assert pts[0][1] == pts[1][1] and pts[2][1] == pts[3][1]

    def height(i):
        return streams[i]["points"][-1][1] - streams[i]["points"][0][1]

    assert height(0) / height(1) == pytest.approx(1.5)
    assert height(3) == pytest.approx(height(0) + height(1))
    assert len(paths(f, "node")) == 6
    svg = render(f, tmp_path)
    assert len(svg.findall(".//*[@data-kind='ribbon']")) == 5
    assert all(
        "c" in p.get("d").lower() and p.get("d").endswith("z")
        for p in svg.findall(".//*[@data-kind='ribbon']/{*}path")
    )
    assert not svg.findall(".//{*}image")
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        assert not pdf[0].get_images()
        assert all(t in pdf[0].get_text() for t in "ABCDEF")
    assert list(public_data.sheet(f).rows())[-1] == ["D", "F", 5, "2", "3", "II"]


def test_conservation(tmp_path):
    changed = EDGES.replace("C,E,5", "C,E,4.75")
    with pytest.raises(ValueError, match="C.*0.25"):
        build(flow(tmp_path, changed))
    build(flow(tmp_path, changed, allow_unbalanced_nodes=True))
    build(flow(tmp_path, EDGES.replace("C,E,5", "C,E,5.00049")))
    with pytest.raises(ValueError, match="C.*0.00051"):
        build(flow(tmp_path, EDGES.replace("C,E,5", "C,E,5.00051")))


def test_parallel(tmp_path):
    f = build(profiles(tmp_path, highlight_samples=["B"]))
    traces = paths(f, "profile")
    assert set(traces) == {0, 1, 2}
    assert traces[0]["width"] < traces[1]["width"]
    assert traces[0]["ink"] == traces[2]["ink"] != traces[1]["ink"]
    a, b, c = (traces[k]["points"] for k in range(3))
    assert a[0][1] > b[0][1] > c[0][1] and a[1][1] < b[1][1] < c[1][1]
    assert b[1][1] == pytest.approx((a[1][1] + c[1][1]) / 2)
    assert len(paths(f, "ruler")) == 4
    svg = render(f, tmp_path)
    assert len(svg.findall(".//*[@data-kind='profile']")) == 3
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        text = pdf[0].get_text()
        assert all(t in text for t in ["Time", "Force", "Power", "Mass", "100", "20", "30", "B"])
    assert list(public_data.sheet(f).rows())[-1] == ["C", 30, 100, 7, 10, 9]


def test_parallel_color(tmp_path):
    f = build(profiles(tmp_path, color_by="Score", field_palette="plasma"))
    assert len({p["ink"] for p in paths(f, "profile").values()}) == 3
    svg = render(f, tmp_path)
    assert not svg.findall(".//{*}image")
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        assert "Score" in pdf[0].get_text() and not pdf[0].get_images()


@pytest.mark.parametrize(
    "text,diag",
    [
        ("A,B,1\nB,A,1\n", "cycle|DAG"),
        ("X,X,4\n", "cycle|DAG"),
        ("A,B,0\n", "positive"),
        ("A,B,-5\n", "positive"),
        ("A,B,nan\n", "finite"),
        ("A,B,1\nB,C,1\nC,D,1\nD,E,1\nE,F,1\n", "5"),
        ("A,B,.0001\nB,C,.00009\n", "B"),
    ],
)
def test_invalid_flow(tmp_path, text, diag):
    with pytest.raises(ValueError, match=diag):
        build(flow(tmp_path, "source_node,target_node,value\n" + text))


def test_atomic_flow_replacement(tmp_path):
    f = build(flow(tmp_path))
    original = deepcopy(f)
    replacement = flow(tmp_path, EDGES.replace("C,E,5", "C,E,4"))
    with pytest.raises(ValueError, match="C.*1"):
        view_graph.rebind(f, project.new(), dict(source=replacement["source"]), {})
    assert original == f


def complex_flow(root):
    return flow(
        root,
        """source_node,target_node,value
Heat,Steam,64
Heat,Return,16
Feed,Steam,12
Feed,Return,8
Steam,Export,31
Steam,Use,45
Return,Use,24
Export,Sale,31
Use,Service,45
Use,Loss,24
Sale,Product,31
Service,Product,45
Loss,Waste,24
""",
        node_labels="percent",
    )


def dense(root, n=12, **opts):
    units = ["N", "s", "MPa", "V", "A", "g", "m", "K", "W", "J", "Pa", "Hz"]
    names = [
        "Force",
        "Time",
        "Stress",
        "Voltage",
        "Current",
        "Mass",
        "Length",
        "Temperature",
        "Power",
        "Energy",
        "Pressure",
        "Frequency",
    ]
    axes = [
        dict(
            column=i + 1,
            name=names[i],
            unit=units[i],
            direction="descending" if i % 3 else "ascending",
        )
        for i in range(n)
    ]
    path = root / "data.csv"
    rows = [["Sample", *[f"{a['name']} ({a['unit']})" for a in axes]]]
    for i in range(15):
        rows.append(
            [f"S{i:02d}", *[str(0.01 * (j + 1) * ((i * j + 3 * i + 5) % 17 + 2)) for j in range(n)]]
        )
    path.write_text("".join(",".join(row) + "\n" for row in rows))
    return dict(
        dict(
            name="Fig1c",
            rule_id="parallel_coordinates",
            source=str(path),
            axes=axes,
            highlight_samples=["S07", "S12"],
        ),
        **opts,
    )


@pytest.mark.parametrize("n", [8, 12])
def test_dense(tmp_path, n):
    from sciplot_core.study import manuscript_ledger

    req = dense(tmp_path, n)
    f = build(req)
    assert len(paths(f, "profile")) == 15
    count_ticks = len(paths(f, "tick"))
    assert 2 * n <= count_ticks <= 7 * n
    facts = list(manuscript_ledger.panel_facts(f))
    assert len(facts) == n and all(
        fact["point_count"] == 15 and fact["n"] is None for fact in facts
    )
    svg = render(f, tmp_path)
    for kind, count in [
        ("ruler", n),
        ("unit", n),
        ("quantity", n),
        ("sample", 2),
        ("tick-value", count_ticks),
    ]:
        assert len(svg.findall(f".//*[@data-kind='{kind}']")) == count


def test_five_stages(tmp_path):
    f = build(complex_flow(tmp_path))
    bars = paths(f, "node")
    centers = sorted({p["points"][0][0] for p in bars.values()})
    assert len(centers) == 5
    assert all(
        b - a == pytest.approx(centers[1] - centers[0])
        for a, b in zip(centers[:-1], centers[1:], strict=True)
    )
    render(f, tmp_path)
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        assert "76.0%" in pdf[0].get_text()


@pytest.mark.parametrize(
    "name",
    "scatter_3d waterfall_3d surface_3d energy_pathway orientation_rose matrix_plot joint_plot facet_grid mirror_plot alluvial_flow parallel_coordinates".split(),
)
def test_recipe_builds(tmp_path, name, monkeypatch):
    from sciplot_core.study import mcp

    monkeypatch.chdir(tmp_path)
    root = tmp_path / "prepared"
    root.mkdir()
    examples = {
        "scatter_3d": "1,2,3\n2,3,1\n3,1,2",
        "waterfall_3d": "1,2,3\n2,2,1\n1,3,1\n2,3,4",
        "surface_3d": "1,2,3\n2,2,1\n1,3,1\n2,3,4",
        "energy_pathway": "S,state,1,2\nT,ts,4,5\nF,state,2,3",
        "orientation_rose": "15,1\n45,4\n75,9\n105,16\n135,10\n165,4",
        "matrix_plot": "A,A,1\nA,B,0.1\nB,A,-0.3\nB,B,1",
        "joint_plot": "0.1,1\n0.2,2\n0.3,3",
        "facet_grid": "A,20,1,4\nA,20,2,5\nB,20,1,3\nB,20,2,3\nA,40,1,3\nA,40,2,4\nB,40,1,6\nB,40,2,3",
        "mirror_plot": "1000,1,3\n1100,4,3\n1200,2,5",
        "alluvial_flow": "A,B,1\nA,C,2",
        "parallel_coordinates": "A,3,2,1,4\nB,1,2,3,4",
    }
    item = mcp.rules(dict(archetype=name))
    headers = item["columns"]
    if name == "joint_plot":
        assert "area_fill" in " ".join(item["switches"])
        headers = headers["data.csv"]
        (root / "bins.csv").write_text("Load (N),Count\n0.1,1\n0.2,1\n0.3,1\n")
        (root / "density.csv").write_text("Time (s),Density\n1,0.2\n2,0.5\n3,0.2\n")
    (root / "data.csv").write_text(",".join(headers) + "\n" + examples[name] + "\n")
    assert figure.compile_plot(build(json.loads(item["template"])))["views"]


@pytest.mark.parametrize(("value", "out"), [("100", "100.01"), ("0.0001", "0.000101")])
def test_inclusive_balance_tolerance(tmp_path, value, out):
    build(flow(tmp_path, f"source_node,target_node,value\nA,B,{value}\nB,C,{out}\n"))


@pytest.mark.parametrize(
    ("patch", "msg"),
    [
        ({"node_labels": "hidden"}, "node_labels"),
        ({"fill_opacity": 0.421}, "opacity"),
        ({"allow_unbalanced_nodes": "true"}, "boolean"),
        ({"text": EDGES.replace("C,E,5,2,3", "C,E,5,4,5")}, "stage"),
        ({"text": "source_node,target_node,value,stage_from,stage_to\nA,C,7,3,2\n"}, "forward"),
        (
            {
                "text": EDGES.replace(",stage_from", "")
                .replace(",1,2,", ",2,")
                .replace(",2,3,", ",3,")
            },
            "stage_from",
        ),
        ({"text": EDGES.replace("C,E,5,", "C,E,4,")}, "C.*1"),
    ],
)
def test_flow_policy(tmp_path, patch, msg):
    with pytest.raises(ValueError, match=msg):
        build(flow(tmp_path, **patch))


def test_skip_and_units(tmp_path):
    f = build(
        flow(
            tmp_path,
            "Source,Target,Heat (J)\nA,C,2\nA,B,3\nB,C,3\n",
            source_node=0,
            target_node=1,
            value="Heat",
        )
    )
    assert len(paths(f, "node")) == 3
    ribbons = paths(f, "ribbon")
    assert len(ribbons[0]["points"]) > len(ribbons[1]["points"])
    assert list(public_data.sheet(f).rows())[-3:] == [["A", "C", 2], ["A", "B", 3], ["B", "C", 3]]
    svg = render(f, tmp_path)
    assert any("5 J" in t for t in svg.itertext())


@pytest.mark.parametrize(
    ("patch", "diag"),
    [
        (dict(unit="m"), "unit"),
        (dict(direction="backward"), "descending"),
        (dict(scale="sqrt"), "linear"),
        (dict(limits=[20, 30]), "limits"),
        (dict(limits=[30, 10]), "limits"),
        (dict(limits=[0, 100], scale="log"), "limits"),
        (dict(column=2, name="Time", unit="s"), "distinct"),
        (dict(name=""), "axis name"),
    ],
)
def test_invalid_ruler(tmp_path, patch, diag):
    req = profiles(tmp_path)
    req["axes"][0].update(patch)
    with pytest.raises(ValueError, match=diag):
        build(req)


@pytest.mark.parametrize(
    ("key", "diag"),
    [
        ("negative", "positive"),
        ("missing", "finite"),
        ("samples", "distinct"),
        ("highlight", "Unknown"),
        ("few", "4 to 12"),
        ("many", "4 to 12"),
    ],
)
def test_invalid_profile(tmp_path, key, diag):
    from pathlib import Path

    req = profiles(tmp_path)
    path = Path(req["source"])
    if key in ("negative", "missing", "samples"):
        text = {"negative": "A,10,-1,", "missing": "A,10,,", "samples": "B,10,1,"}[key]
        path.write_text(path.read_text().replace("A,10,1,", text))
    elif key == "highlight":
        req["highlight_samples"] = ["absent"]
    elif key == "few":
        req["axes"].pop()
    else:
        req["axes"] *= 4
    with pytest.raises(ValueError, match=diag):
        build(req)


def test_named_profile_and_saved_project(tmp_path):
    from pathlib import Path
    from sciplot_core.current import service

    req = profiles(tmp_path, records=dict(table="design"), color_by="Time")
    path = Path(req.pop("source"))
    styles = {s: dict(color="#335588", marker="circle") for s in "ABC"}
    doc = project.new()
    [f], _, _ = service.assemble(
        doc, dict(paper=dict(samples=styles, tables=dict(design=str(path)))), [req]
    )
    assert f["sources"][0]["paper_table"] == "design"
    assert list(public_data.sheet(f).rows())[-3] == ["A", 10, 1, 5, 20, 6]
    file = tmp_path / "Paper.sciplot"
    project.save(file, doc, None)
    path.unlink()
    other = project.read(file)[0]["figures"][0]
    assert figure.compile_plot(f) == figure.compile_plot(other)
    assert len({v["ink"] for v in paths(other, "profile").values()}) == 3


def test_rebind_profiles_and_flow(tmp_path):
    from pathlib import Path

    req = profiles(tmp_path, color_by="Time")
    f = build(req)
    path = Path(req["source"])
    previous = paths(f, "profile")[1]["points"]
    path.write_text(path.read_text().replace("C,30,100", "C,30,1000"))
    view_graph.rebind(f, project.new(), dict(source=str(path)), {})
    figure.fit(f)
    assert f["spec"]["views"][0]["continuous"]["color_range"] == [1, 1000]
    assert paths(f, "profile")[1]["points"][1][1] < previous[1][1]
    before = deepcopy(f)
    path.write_text(path.read_text().replace("A,10,1", "A,10,0"))
    with pytest.raises(ValueError, match="positive"):
        view_graph.rebind(f, project.new(), dict(source=str(path)), {})
    assert before == f
    req = flow(tmp_path)
    f = build(req)
    new = flow(tmp_path, EDGES.replace("A,C,3", "A,C,8").replace("C,E,5", "C,E,10"))
    view_graph.rebind(f, project.new(), dict(source=new["source"]), {})
    assert list(public_data.sheet(f).rows())[-2][2] == 10


def test_record_study_workbooks(tmp_path):
    from pathlib import Path
    from openpyxl import load_workbook
    from pypdf import PdfReader
    from test_portable import study

    study(tmp_path, "init")
    root = tmp_path / "prepared"
    figs = [
        flow(root, source="prepared/flow.csv"),
        profiles(root, source="prepared/samples.csv", color_by="Score"),
    ]
    proposal = study(tmp_path, "propose", kind="create", figures=figs)
    study(tmp_path, "accept", proposal_id=proposal["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    folder = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    book = load_workbook(folder / "Source Data.xlsx")
    for sheet, req in zip(book, figs, strict=True):
        values = list(sheet.values)[1:]
        raw = (tmp_path / req["source"]).read_text().splitlines()
        expected = [tuple(raw[0].split(","))]
        for row in raw[1:]:
            cells = row.split(",")
            if req["rule_id"] == "alluvial_flow":
                cells[2] = float(cells[2])
            else:
                cells[1:] = map(float, cells[1:])
            expected.append(tuple(cells))
        assert values == expected
        pdf = folder / "figures" / (req["name"] + ".pdf")
        page = PdfReader(pdf, strict=True).pages[0]
        assert not list(page.images)
        assert not any(op == b"INLINE IMAGE" for _, op in page.get_contents().operations)
        if "color_by" in req:
            with pymupdf.open(pdf) as doc:
                assert any(
                    "/ShadingType 2" in doc.xref_object(i) for i in range(1, doc.xref_length())
                )


def test_replay_rechecks_record_integrity(tmp_path):
    from sciplot_core.plot_grammar.ir import validate_ir

    f = build(flow(tmp_path))
    ir = figure.compile_plot(f)
    ir["datasets"]["main"]["columns"]["y"]["values"][0] = 4
    with pytest.raises(ValueError, match="C.*1"):
        validate_ir(ir)
    f["spec"]["views"][0]["record_plot"]["allow_unbalanced_nodes"] = True
    with pytest.raises(ValueError, match="policy"):
        view_graph.validate_graph(f)
    ir = figure.compile_plot(build(profiles(tmp_path, color_by="Mass")))
    ir["datasets"]["main"]["columns"]["color"]["values"][1] += 1
    with pytest.raises(ValueError, match="color"):
        validate_ir(ir)


def test_plain_discrete_profile(tmp_path):
    f = build(dense(tmp_path, highlight_samples=[]))
    assert len({s["ink"] for s in paths(f, "profile").values()}) == 15
    svg = render(f, tmp_path)
    assert len(svg.findall(".//*[@data-kind='sample']")) == 15
    group = svg.find(".//*[@data-view-type='parallel_coordinates']")
    assert group is not None and "data-x-domain" not in group.attrib


def test_long_label_rejected(tmp_path):
    from sciplot_core.plot_backends.managed import Renderer

    req = profiles(tmp_path)
    req["axes"][2].update(name="Oversized quantity " * 12)
    with Renderer() as renderer:
        hard = renderer.measure(figure.compile_plot(build(req)))["hard"]
    assert any(
        issue["code"] in ("axis_label_clipping", "caption_overlap", "text_outside_canvas")
        for issue in hard
    )
