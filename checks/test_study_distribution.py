"""GPC/SEC workbook coordinates must retain the chart contract through a round trip."""

import sys

import pytest

from sciplot_core.current import project
from sciplot_core.study import handle
from test_editable_xy_panels import _save
from test_study_curve_http import _rows, _study

MASS = "Molar mass (g mol⁻¹)"
DISTRIBUTION = "dW/dlog M"


def _distribution(x=MASS, y=DISTRIBUTION, end=3000, tail=0.001):
    return [
        ["Fig. 5a Molar mass distribution"],
        ["A", None, "B"],
        [x, y] * 2,
        [30000, 0.0001, 21000, 0.1],
        [9000, 1.25, 8000, 0.2],
        [9000, 0.025, end, tail],
        *_rows()[9:],
    ]


@pytest.mark.parametrize("tail", [0.001, 0])
def test_trace_distribution_uses_declared_scales(tmp_path, tail):
    folder = _study(tmp_path, _distribution(tail=tail))
    trace = handle(folder, dict(op="trace", number="5", panel="a", values=True))
    assert trace["status"] == "可重绘" and trace["kind"] == "curve"
    assert (trace["xheading"], trace["heading"]) == (MASS, DISTRIBUTION)
    assert trace["xlog"] and not trace["ylog"]
    first, second = trace["groups"]
    assert first["preview"] == [[30000, 0.0001], [9000, 1.25], [9000, 0.025]]
    assert second["preview"][-1] == [3000, tail]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS PDF output")
@pytest.mark.parametrize("mass", [MASS, "Molar mass (g/mol)"])
def test_distribution_quantities_and_values_survive_reopening(tmp_path, mass):
    folder = _study(tmp_path, _distribution(x=mass, tail=0))
    req, path, _ = _save(folder, "a")
    moved = path.rename(tmp_path / "moved.sciplot")
    assert handle(folder, dict(req, check=str(moved)))["verified"]
    doc, _ = project.read(moved)
    (fig,) = doc["figures"]
    x, y = fig["spec"]["scales"]
    assert (x["quantity"], x["unit"], x["transform"]) == (
        "molar_mass",
        "g mol⁻¹",
        "log",
    )
    assert (y["quantity"], y["unit"], y["transform"]) == ("distribution", "", "linear")
    first, second = [
        fig["datasets"][s["dataset_id"]]["columns"] for s in fig["sources"]
    ]
    assert first["x"]["values"] == [30000, 9000, 9000]
    assert first["y"]["values"] == [0.0001, 1.25, 0.025]
    assert second["y"]["values"] == [0.1, 0.2, 0]


@pytest.mark.parametrize(
    "changes",
    [
        dict(end=0),
        dict(end=-1),
        dict(x="Molar mass"),
        dict(x="Pressure (Pa)"),
        dict(y="dW/dlog"),
        dict(y="dW/dlog m"),
        dict(x="Molar mass (kg/mol)"),
        dict(x=DISTRIBUTION, y=MASS),
    ],
)
def test_distribution_refuses_unbound_or_nonpositive_mass(tmp_path, changes):
    folder = _study(tmp_path, _distribution(**changes))
    trace = handle(folder, dict(op="trace", number="5", panel="a"))
    assert trace["status"] == "待复核" and not trace["groups"]
    out = tmp_path / "rejected"
    req = dict(
        op="panel_project", number="5", label="a", generation=trace["generation"]
    )
    with pytest.raises(ValueError):
        handle(folder, dict(req, out=str(out)))
    assert not out.exists()
