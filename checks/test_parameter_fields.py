"""Physical line and arrow color keys must use the bound observations only."""

import json
from pathlib import Path
import pytest
from sciplot_core.current import figure, public_data, project, service, scale_groups
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.study import mcp
from test_paper_ink import build, render
from test_scale_groups import colors


def curves(root, **opts):
    p = root / (opts.get("name", "Fig1a") + ".csv")
    p.write_text(
        "Time (s),Output (V),Temperature (°C)\n"
        + "".join(f"{i},{j + i},{25 * j}\n" for i in range(3) for j in range(1, 21))
    )
    return dict(
        dict(
            name="Fig1a",
            panel_size="120x55",
            rule_id="ordinary_xy",
            source=str(p),
            x=0,
            y=1,
            marks="line",
            parameter=2,
            field_palette="plasma",
        ),
        **opts,
    )


def line_nodes(ir):
    return [n["settings"] for n in drawing_plan(ir) if n.get("mark_id") and n["type"] == "xy"]


@pytest.mark.parametrize("mode", ["parameter", "cycle", "series", "headers"])
def test_twenty_shared(tmp_path, mode):
    req = curves(tmp_path)
    if mode == "cycle":
        req.update(cycle=req.pop("parameter"), color_by="cycle")
    if mode in ("series", "headers"):
        p = Path(req["source"])
        p.write_text(
            "Time (s),"
            + ",".join(f"{j * 25} °C" for j in range(1, 21))
            + "\n"
            + "".join(
                ",".join(map(str, [i, *[j + i for j in range(1, 21)]])) + "\n" for i in range(3)
            )
        )
        del req["parameter"], req["y"]
        req.update(
            color_quantity="Temperature",
            color_unit="°C",
            y_quantity="Output",
            y_unit="V",
            y_label="Output (V)",
        )
        if mode == "series":
            req.update(series=[dict(y=j, color_value=25 * j) for j in range(1, 21)])
        else:
            req.update(y=list(range(1, 21)))
    fig = build(req)
    ir = figure.compile_plot(fig)
    paths = line_nodes(ir)
    assert len(paths) == 20 and len({s["PlotLine/color"] for s in paths}) == 20
    assert all(s["xData"] == [0, 1, 2] for s in paths)
    assert not any(g.get("visible") for g in ir["guides"])
    assert ir["views"][0]["continuous"]["color_range"] == [25, 500]
    rows = list(public_data.sheet(fig).rows())
    if mode in ("parameter", "cycle"):
        assert len(rows[-60:]) == 60 and rows[-1] == [2, 22, 500]
        assert len(next(iter(fig["datasets"].values()))["columns"]) == 3
    else:
        assert 500 in rows[-1] and 25 in rows[-1]
    svg = render(fig, tmp_path)
    assert len(svg.findall(".//{*}linearGradient")) == 1
    assert "Temperature" in "".join(svg.itertext())


def test_parameter_groups(tmp_path):
    left, right = curves(tmp_path, name="A"), curves(tmp_path, name="B")
    p = Path(right["source"])
    p.write_text(p.read_text().replace(",500\n", ",1000\n"))
    doc = project.new()
    service.assemble(doc, {}, [left, right])
    scale_groups.synchronize(project.new(), doc, colors("A", "B", palette="inferno"))
    for f in doc["figures"]:
        v = figure.compile_plot(f)["views"][0]
        assert v["continuous"]["color_range"] == [25, 1000]
        assert v["continuous"]["field_palette"]["id"] == "inferno"


@pytest.mark.parametrize("mode", ["explicit", "log", "normal"])
def test_path_colors(tmp_path, mode):
    p = tmp_path / "loop.csv"
    p.write_text("X,Y,Time (s)\n1,1,1\n2,3,10\n3,2,100\n2,1,1000\n")
    settings = dict(
        field_palette=dict(id="mono", colors=["#000000", "#ffffff"]),
        color_scale="log" if mode == "log" else "linear",
    )
    if mode == "explicit":
        req = dict(
            bindings=dict(track=dict(source=str(p))),
            views=[
                dict(
                    id="main",
                    layers=[
                        dict(
                            binding_id="track",
                            mappings=dict(x=0, y=1, color=2),
                            marks=[dict(type="line", **settings)],
                        )
                    ],
                )
            ],
        )
    else:
        req = dict(
            rule_id="ordinary_xy", marks="line", source=str(p), x=0, y=1, color=2, **settings
        )
    fig = build(dict(req, panel_size="90x55"))
    ir = figure.compile_plot(fig)
    mark = ir["views"][0]["layers"][0]["marks"][0]
    assert (
        len(mark["parts"]) == 3 and "parts" not in fig["spec"]["views"][0]["layers"][0]["marks"][0]
    )
    nodes = line_nodes(ir)
    assert len({s["PlotLine/color"] for s in nodes}) == 3
    assert all(n["PlotLine/joinStyle"] == "round" for n in nodes)
    assert [n["xData"] for n in nodes] == [[1, 2], [2, 3], [3, 2]]
    assert list(public_data.sheet(fig).rows())[-4:] == [
        [1, 1, 1],
        [2, 3, 10],
        [3, 2, 100],
        [2, 1, 1000],
    ]
    svg = render(fig, tmp_path)
    assert len(svg.findall(".//{*}linearGradient")) == 1
    assert any(e.get("stroke-linecap") == "round" for e in svg.iter())


def vector_data(tmp_path, endpoints=False):
    p = tmp_path / "vector.csv"
    p.write_text(
        "X (mm),Y (mm),U (mm),V (mm),Speed (mm/s)\n"
        + (
            "0,0,2,0,1\n8,0,8,2,2\n0,6,2,7,3\n"
            if endpoints
            else "0,0,10,0,1\n8,0,0,10,2\n0,6,10,5,3\n"
        )
    )
    req = json.loads(mcp.rules(dict(archetype="quiver_field"))["template"])
    req.update(source=str(p), panel_size="120x55")
    if endpoints:
        req.update(
            x1=req.pop("dx"),
            y1=req.pop("dy"),
            vector_key=dict(length=2, label="2 mm", location="top-right"),
        )
    else:
        req.update(vector_scale=0.2)
    return req


@pytest.mark.parametrize("mode", ["components", "endpoints", "segment"])
def test_calibrated_arrows(tmp_path, mode):
    req = vector_data(tmp_path, mode != "components")
    if mode == "segment":
        req = dict(
            name="Fig1a",
            panel_size="120x55",
            bindings=dict(a=dict(source=req["source"])),
            views=[
                dict(
                    id="main",
                    layers=[
                        dict(
                            binding_id="a",
                            mappings=dict(x=0, y=1, x1=2, y1=3, color=4),
                            marks=[dict(type="segment", arrow="end")],
                        )
                    ],
                    vector_key=req["vector_key"],
                )
            ],
        )
    fig = build(req)
    ir = figure.compile_plot(fig)
    nodes = drawing_plan(ir)
    shafts = [n["settings"] for n in nodes if n.get("mark_id") and n["type"] == "line"]
    heads = [n["settings"] for n in nodes if n.get("mark_id") and n["type"] == "polygon"]
    assert [s["xPos2"] for s in shafts] == [[2], [8], [2]]
    assert [s["yPos2"] for s in shafts] == [[0], [2], [7]]
    assert len({s["Line/color"] for s in shafts}) == 3
    assert [s["Line/color"] for s in shafts] == [s["Fill/color"] for s in heads]
    (key,) = [
        n["settings"] for n in nodes if n.get("scale_guide") == "vector" and n["type"] == "line"
    ]
    a, b = ir["scales"][0]["domain"]
    mm = ir["layout"]["panels"][0]["plot_mm"][2] * 2 / (b - a)
    assert (key["xPos2"][0] - key["xPos"][0]) * 120 == pytest.approx(mm)
    assert list(public_data.sheet(fig).rows())[-1] == (
        [0, 6, 10, 5, 3] if mode == "components" else [0, 6, 2, 7, 3]
    )
    svg = render(fig, tmp_path)
    assert svg.find(".//*[@data-target='guide:vector-main']") is not None
    assert len(svg.findall(".//{*}linearGradient")) == 1


@pytest.mark.parametrize(
    "bad",
    [
        dict(vector_scale=0),
        dict(vector_key=dict(length=-1, label="bad")),
        dict(dx=None),
        dict(x1=2),
        dict(vector_key=dict(length=1)),
        dict(vector_scale=-1),
        dict(vector_key=dict(length=5, label="5", location="bad")),
    ],
)
def test_vector_policy(tmp_path, bad):
    with pytest.raises(ValueError):
        build(dict(vector_data(tmp_path), **bad))


@pytest.mark.parametrize(
    "bad",
    [
        dict(color_scale="sqrt"),
        dict(color_scale="log", color_range=[0, 500]),
        dict(color=2),
        dict(size=2),
    ],
)
def test_invalid_parameter(tmp_path, bad):
    with pytest.raises(ValueError):
        build(dict(curves(tmp_path), **bad))


def test_header_parameter_without_manual_legend(tmp_path):
    p = tmp_path / "columns.csv"
    p.write_text("Time (s),25 °C,50 °C\n0,2,4\n1,3,6\n2,5,10\n")
    req = dict(
        name="Fig1a",
        rule_id="ordinary_xy",
        source=str(p),
        x=0,
        y=[1, 2],
        color_quantity="Temperature",
        color_unit="°C",
    )
    fig = build(req)
    assert [layer["color_value"] for layer in fig["spec"]["views"][0]["layers"]] == [25, 50]
    assert fig["spec"]["views"][0]["axes"][1]["label"] == "Y"
    render(fig, tmp_path)


def test_zoom_keeps_shared_parameter_bar(tmp_path):
    p = tmp_path / "family.csv"
    p.write_text(
        "Time (s),Output (V),Temperature (°C)\n"
        + "".join(f"{x},{j + x * x},{25 * j}\n" for x in range(12) for j in range(1, 13))
    )
    req = dict(
        name="Fig1a",
        panel_size="120x55",
        bindings=dict(a=dict(source=str(p), x=0, y=1, parameter=2)),
        views=[
            dict(
                id="main",
                rule_id="ordinary_xy",
                bindings=["a"],
                marks="line",
                field_palette="inferno",
            ),
            dict(
                id="detail",
                zoom=dict(view="main", x=[1, 4], y=[1, 30], callout="corners"),
                placement=dict(parent_view="main", anchor="top-left", size_mm=[32, 18]),
            ),
        ],
    )
    f = build(req)
    ir = figure.compile_plot(f)
    assert len(line_nodes(ir)) == 24
    assert len(list(public_data.sheet(f).rows())) == 146
    svg = render(f, tmp_path)
    assert len(svg.findall(".//{*}linearGradient")) == 1
    assert svg.find(".//*[@data-kind='zoom_callout']") is not None


def test_study_fields_without_csv(tmp_path):
    from sciplot_core.study import Study, handle

    study = Study(tmp_path)
    study.init("Parameters")
    req = curves(tmp_path / "prepared")
    vector = vector_data(tmp_path / "prepared")
    vector["name"] = "Fig1b"
    for item in [req, vector]:
        item["source"] = "prepared/" + Path(item["source"]).name
    proposal = handle(tmp_path, dict(op="propose", kind="create", figures=[req, vector]))
    handle(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    assert handle(tmp_path, dict(op="rebuild"))["status"] == "current"
    for item in [req, vector]:
        (tmp_path / item["source"]).unlink()
    for panel in study.document()[0]["figures"]:
        assert figure.compile_plot(panel)["views"][0]["continuous"]["color_range"]
