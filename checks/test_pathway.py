"""Energy profiles. Check original rows, physical paths and rejection before publication."""

from copy import deepcopy
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import load_workbook
import pytest

from sciplot_core.current import figure, project
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.ir import validate_ir
from test_paper_ink import build, render
from test_portable import study

WIDE = """Reaction coordinate,StateKind,Pt (eV),Rh (eV)
A,state,0.1,0
*O2,state,0.34,-0.1479
TS1,ts,0.94,0.233
*OH,state,0.01,-0.37
B,state,-0.12,-0.63
"""
BARRIER = {"series": "Rh (eV)", "from": "*O2", "to": "TS1", "text": "ΔG‡ = 0.38 eV"}


def pathway(root, **opts):
    f = root / "energies.csv"
    f.write_text(WIDE)
    return dict(
        dict(
            name="Fig2c",
            rule_id="energy_pathway",
            source=str(f),
            x="Reaction coordinate",
            kind_column="StateKind",
            y=["Pt (eV)", "Rh (eV)"],
            energy_labels="auto",
            barriers=[BARRIER],
        ),
        **opts,
    )


def test_energy_geometry_and_freeze(tmp_path):
    fig = build(pathway(tmp_path))
    ir = figure.compile_plot(fig)
    ops = [n for n in drawing_plan(ir) if n["type"] == "scipath"]
    plateaus = [json.loads(n["settings"]["geometry"]) for n in ops if n["part"] == "state"]
    assert len(plateaus) == 8
    for item in plateaus:
        a, b = item["points"]
        assert b[0] - a[0] == pytest.approx(0.48 * ir["layout"]["panels"][0]["plot_mm"][2] / 5)
        assert a[1] == b[1] and item["width"] == 1.0
    svg = render(fig, tmp_path)
    assert len(svg.findall(".//*[@data-kind='transition']/{*}path")) == 2
    assert len(svg.findall(".//*[@data-kind='connector']/{*}path[@stroke-dasharray]")) == 4
    assert len(svg.findall(".//*[@data-kind='barrier-head']/{*}path")) == 2
    assert len(svg.findall(".//*[@data-kind='energy']")) == 10
    for path in svg.findall(".//*[@data-kind='transition']/{*}path"):
        assert "c" in path.get("d").lower()
    for node in ops:
        if node["part"] == "transition":
            a, b, c, d, e, f, g = json.loads(node["settings"]["geometry"])["points"]
            assert a[1] == b[1] and c[1] == d[1] == e[1] and f[1] == g[1]
            assert d[1] < min(a[1], g[1])
    assert "0.38" in "".join(svg.itertext())
    corrupt = deepcopy(ir)
    corrupt["datasets"]["main2"]["columns"]["y"]["values"][2] += 0.1
    with pytest.raises(ValueError, match="0.4809"):
        validate_ir(corrupt)


@pytest.mark.parametrize("bad", ["-0.38", "−0.38 eV", "+0.39", "ΔG‡=0.380 eV", "0.38 kJ/mol"])
def test_wrong_display(tmp_path, bad):
    with pytest.raises(ValueError, match="0.3809"):
        build(pathway(tmp_path, barriers=[dict(BARRIER, text=bad)]))


@pytest.mark.parametrize(
    "bad", ["0.34,0.1", "ts,0.94,-0.3", "ts,0.94,", "unknown,0.94,0.233", "ts,0.94,nan"]
)
def test_invalid_path(tmp_path, bad):
    req = pathway(tmp_path, barriers=[])
    Path(req["source"]).write_text(WIDE.replace("ts,0.94,0.233", bad))
    with pytest.raises(ValueError):
        build(req)


def test_records_and_reopen(tmp_path):
    study(tmp_path, "init")
    path = tmp_path / "prepared/r.csv"
    path.write_text(
        "Pathway,Step,Energy (eV),StateKind\nRh,A,0,state\nPt,A,0.1,state\nRh,B,0.4,TS\nPt,B,0.95,ts\nPt,C,0.2,state\nRh,C,-0.12,state\n"
    )
    req = dict(name="Fig2c", rule_id="energy_pathway", source="prepared/r.csv", records=True)
    prop = study(tmp_path, "propose", kind="create", figures=[req])
    study(tmp_path, "accept", proposal_id=prop["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    folder = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    with (folder / "figures/Fig2c.svg").open("rb") as stream:
        svg = ET.parse(stream).getroot()
    assert len(svg.findall(".//*[@data-kind='transition']")) == 2
    book = load_workbook(folder / "Source Data.xlsx")
    values = list(book.active.values)
    assert any(0.95 in r and 0.4 in r and "B" in r for r in values)
    book.close()
    path.unlink()
    doc, _ = project.read(tmp_path / "Paper.sciplot")
    assert len(figure.compile_plot(doc["figures"][0])["views"][0]["layers"]) == 2


def test_stale_barrier_rollback(tmp_path):
    from sciplot_core.current import view_graph

    req = pathway(tmp_path)
    fig = build(req)
    old = deepcopy(fig)
    path = Path(req["source"])
    path.write_text(WIDE.replace("0.233", "0.334"))
    with pytest.raises(ValueError, match="0.4819"):
        view_graph.rebind(fig, project.new(), dict(bindings=dict(main2=dict(source=str(path)))), {})
    assert fig == old


def test_invalid_proposal_has_no_side_effects(tmp_path):
    study(tmp_path, "init")
    req = pathway(
        tmp_path / "prepared",
        source="prepared/energies.csv",
        barriers=[dict(BARRIER, text="+0.3819")],
    )
    bad = study(tmp_path, "propose", failure="invalid_request", kind="create", figures=[req])
    assert "0.3809" in str(bad)
    assert not list(tmp_path.rglob("proposal.json"))


@pytest.mark.parametrize("text", ["ΔG‡", "−0.38 eV", "-3.81e-1"])
def test_signed_downhill_and_optional_labels(tmp_path, text):
    b = {"series": "Rh", "from": "TS1", "to": "*O2", "text": text}
    fig = build(pathway(tmp_path, barriers=[b], energy_labels="none"))
    svg = render(fig, tmp_path)
    assert not svg.findall(".//*[@data-kind='energy']")
    assert svg.findall(".//*[@data-kind='barrier-label']")
