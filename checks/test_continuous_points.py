"""Check measured color, physical area, and the independent publication path."""

from math import sqrt
import json
from pathlib import Path

import pytest

from sciplot_core.current import figure, project, service, public_data
from sciplot_core.current.declaration import color_fields
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.study import mcp
from test_paper_ink import build, render
from test_scale_groups import colors


def bubbles(path, **opts):
    p = path / (opts.get("name", "Fig1a") + ".csv")
    p.write_text("Strain (%),Stress (MPa),Power (W),Energy (J)\n1,6,2,10\n2,4,4,50\n3,2,6,100\n")
    return dict(
        dict(
            name="Fig1a",
            rule_id="ordinary_xy",
            marks="point",
            source=str(p),
            x=0,
            y=1,
            color=2,
            size=3,
            panel_size="120x55",
        ),
        **opts,
    )


def point_nodes(ir):
    return [n["settings"] for n in drawing_plan(ir) if n.get("mark_id") and n["type"] == "xy"]


@pytest.mark.parametrize("mode", ["ordinary", "composite", "explicit"])
def test_observations_calibrated_and_vector(tmp_path, mode):
    settings = dict(
        field_palette=dict(id="mono", colors=["#000000", "#ffffff"]),
        color_scale_id="energy",
        size_range_pt=[2, 10],
        size_ticks=[10, 50, 100],
    )
    req = bubbles(tmp_path, **settings)
    if mode == "composite":
        req = dict(
            name="Fig1a",
            rule_id="composite_plot",
            layers=[
                dict(type="scatter", source=req["source"], x=0, y=1, color=2, size=3, **settings)
            ],
        )
    elif mode == "explicit":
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
                            mappings=dict(x=0, y=1, color=2, size=3),
                            marks=[dict(type="point", **settings)],
                        )
                    ],
                )
            ],
        )
    fig = build(req)
    ir = figure.compile_plot(fig)
    view = ir["views"][0]
    (field,) = color_fields(view)
    assert field["color_range"] == [2, 6] and field["color_scale_id"] == "energy"
    pts = point_nodes(ir)
    assert [v["MarkerFill/color"].lower() for v in pts] == ["#000000", "#808080", "#ffffff"]
    assert [float(v["markerSize"][:-2]) * 2 for v in pts] == pytest.approx(
        [sqrt(4 + 0.1 * 96), sqrt(4 + 0.5 * 96), 10]
    )
    assert all(v["marker"] == "circle" and v["MarkerLine/hide"] for v in pts)
    assert list(public_data.sheet(fig).rows())[-3:] == [
        [1, 6, 2, 10],
        [2, 4, 4, 50],
        [3, 2, 6, 100],
    ]
    svg = render(fig, tmp_path)
    assert len(svg.findall(".//{*}linearGradient")) == 1
    assert svg.find(".//*[@data-target='guide:size-main']") is not None
    assert "Power" in "".join(svg.itertext()) and "Energy" in "".join(svg.itertext())
    assert any("#808080" in node.attrib.values() for node in svg.iter())
    assert svg.find(f".//*[@data-target='{view['layers'][0]['id']}']") is not None


@pytest.mark.parametrize(
    "option,lo,hi",
    [({}, 0, 100), ({"size_zero_based": False}, 10, 100), ({"size_domain": [20, 80]}, 20, 80)],
)
def test_area_zero_policy_and_clipping(tmp_path, option, lo, hi):
    req = bubbles(tmp_path, **option)
    del req["color"]
    fig = build(req)
    ir = figure.compile_plot(fig)
    assert ir["views"][0]["bubble"]["size_domain"] == [lo, hi]
    assert len(ir["views"][0]["bubble"]["size_ticks"]) == 3
    for v, s in zip(point_nodes(ir), [10, 50, 100], strict=True):
        assert (2 * float(v["markerSize"][:-2])) ** 2 == pytest.approx(
            2.4**2 + min(1, max(0, (s - lo) / (hi - lo))) * (8.8**2 - 2.4**2)
        )
    assert not render(fig, tmp_path).findall(".//{*}linearGradient")


def test_color_only_hidden_and_catalog(tmp_path):
    recipe = mcp.rules(dict(archetype="bubble_4d"))
    assert "requires" not in recipe
    req = json.loads(recipe["template"])
    req.update(source=bubbles(tmp_path)["source"], colorbar_visible=False, color_range=[0, 10])
    del req["size"]
    fig = build(req)
    assert not render(fig, tmp_path).findall(".//{*}linearGradient")
    assert len(point_nodes(figure.compile_plot(fig))) == 3


@pytest.mark.parametrize(
    "bad",
    [
        dict(size_domain=[0, 0]),
        dict(size_range_pt=[2, 1]),
        dict(size_domain=[-1, 4]),
        dict(size_ticks=[10, 100, 50]),
        dict(size_ticks=[-1, 5]),
        dict(size_zero_based="yes"),
        dict(color_range=[4, 4]),
        dict(colorbar_visible=0),
        dict(field_palette="bad"),
        dict(marks="line"),
    ],
)
def test_invalid(tmp_path, bad):
    with pytest.raises(ValueError):
        build(bubbles(tmp_path, **bad))


def test_negative_never_becomes_area(tmp_path):
    req = bubbles(tmp_path)
    p = Path(req["source"])
    p.write_text(p.read_text().replace(",10\n", ",-10\n"))
    with pytest.raises(ValueError, match="nonnegative.*external"):
        build(req)


def test_group_freeze(tmp_path):
    doc = project.new()
    a, b = [bubbles(tmp_path, name=k) for k in "AB"]
    p = Path(b["source"])
    p.write_text(p.read_text().replace("2,6,100", "2,9,100"))
    from sciplot_core.current import scale_groups

    service.assemble(doc, {}, [a, b])
    scale_groups.synchronize(project.new(), doc, colors("A", "B", palette="plasma"))
    path = tmp_path / "Paper.sciplot"
    project.save(path, doc, None)
    p.unlink()
    replay, _ = project.read(path)
    for f in replay["figures"]:
        (field,) = color_fields(figure.compile_plot(f)["views"][0])
        assert field["color_range"] == [2, 9] and field["field_palette"]["id"] == "plasma"


def test_signed_labels_and_measured_radius(tmp_path):
    req = bubbles(tmp_path, text=4, point_labels=dict(mode="auto"))
    p = Path(req["source"])
    p.write_text(
        "".join(
            line + "," + s + "\n"
            for line, s in zip(p.read_text().splitlines(), ["Label", "A", "B", "C"], strict=True)
        )
    )
    fig = build(req)
    render(fig, tmp_path)


def test_watch_printed_area_and_legend(tmp_path):
    import pymupdf
    from sciplot_core.current import publication

    req = bubbles(tmp_path, size_ticks=[10, 50, 100])
    p = Path(req["source"])
    p.write_text(
        p.read_text()
        .replace("Power (W)", "Filler content (wt%)")
        .replace("Energy (J)", "Specific energy (Wh kg⁻¹)")
    )
    fig = build(req)
    key = figure.compile_plot(fig)["views"][0]["layers"][0]["id"]
    with publication.worker() as worker:
        receipt = publication.render(fig, tmp_path, False, worker, svg=True, watch={key: [0, 1, 2]})
    observed = receipt["watched"][key]
    widths = [sqrt(2.4**2 + s * (8.8**2 - 2.4**2)) for s in (0.1, 0.5, 1)]
    for i, d in enumerate(widths):
        assert observed[str(i)]["status"] == "drawn"
        assert observed[str(i)]["radius_bound_mm"] == pytest.approx(d * 25.4 / 144, abs=0.001)
    with pymupdf.open(tmp_path / "figure.pdf") as doc:
        disks = [
            r["rect"]
            for r in doc[0].get_drawings()
            if r["fill"] and abs(r["rect"].width - r["rect"].height) < 0.001
        ]
        assert sorted(r.width for r in disks) == pytest.approx(sorted(widths * 2), abs=0.001)


def test_study_refresh(tmp_path):
    from sciplot_core.study import Study, handle

    study = Study(tmp_path)
    study.init("Variable measurements")
    req = bubbles(tmp_path / "prepared")
    p = Path(req["source"])
    req["source"] = "prepared/" + p.name

    def accept(**params):
        info = handle(tmp_path, params)
        handle(tmp_path, dict(op="accept", proposal_id=info["proposal_id"]))

    accept(op="propose", kind="create", figures=[req])
    p.write_text(p.read_text().replace("2,6,100", "2,9,200"))
    accept(op="rebuild")
    view = figure.compile_plot(study.document()[0]["figures"][0])["views"][0]
    assert view["continuous"]["color_range"] == [2, 9]
    assert view["bubble"]["size_domain"] == [0, 200]
