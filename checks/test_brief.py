"""Exercise the pre-draw projection against sealed columns and style origins."""

from pathlib import Path

import pytest

from sciplot_core.current import project, service
from sciplot_core.current.brief import brief
from sciplot_core.current.figure import build, compile_plot

RULE = "rheology_frequency_sweep"


def _report(tmp_path, text, **options):
    table = tmp_path / "source.csv"
    table.write_text(text, encoding="utf-8")
    request = dict(rule_id=RULE, source=str(table), **options)
    doc = project.new()
    fig = build(request, doc, {})
    frozen = project.digest([fig, request, doc])
    table.write_text("replaced after binding")
    out = brief(fig, request, doc)
    assert frozen == project.digest([fig, request, doc])
    return out


@pytest.mark.parametrize(
    "heading,q,label,unit,scale",
    [
        ("G' (Pa)", "g1", "G′ (Pa)", "Pa", "log"),
        ("G″ (MPa)", "g2", "G″ (MPa)", "MPa", "log"),
        ("tan δ (1)", "tan", "tan δ", "", "linear"),
        ("phase (°)", "phase", "δ (°)", "°", "linear"),
    ],
)
def test_quantity_is_bound_before_drawing(tmp_path, heading, q, label, unit, scale):
    out = _report(tmp_path, f"omega (rad/s),{heading}\n1,2\n10,3\n100,5\n", x=0, y=1)
    assert out["y"] == dict(quantity=q, label=label, unit=unit, scale=scale)
    assert out["bindings"][0]["y"] == [1, heading]
    assert "warnings" not in out


def test_missing_semantics_are_separate_from_missing_units(tmp_path):
    text = "X,Y\n1,8\n10,4\n"
    out = _report(tmp_path, text, x=0, y=1)
    assert {w["need"] for w in out["warnings"] if w["code"] == "quantity_assumed"} == {
        "x_quantity",
        "y_quantity",
    }
    assert {w["axis"] for w in out["warnings"] if w["code"] == "unit_default"} == {
        "x",
        "y",
    }
    # Bound symbolic selectors on X/Y and explicit quantity declarations are authoritative.
    chosen = _report(tmp_path, text, x="omega", y=1, y_quantity="g2", x_unit="rad/s", y_unit="kPa")
    assert "warnings" not in chosen
    assert chosen["y"]["label"] == "G″ (kPa)"


def test_bind_each_shared_response_in_source_order(tmp_path):
    out = _report(
        tmp_path,
        "omega,G′,G″\nrad/s,Pa,Pa\n1,8,10\n10,4,20\n",
        x=0,
        series=[dict(y=2, label="B"), dict(y=1, label="A")],
    )
    assert out["y"]["quantity"] == ["g1", "g2"]
    assert out["y"]["label"] == "G′, G″ (Pa)"
    assert [(b["y_quantity"], b["y"][0]) for b in out["bindings"]] == [
        ("g2", 2),
        ("g1", 1),
    ]
    assert "warnings" not in out


def test_group_only_actual_defaults_without_echoing_choices(tmp_path):
    out = _report(
        tmp_path,
        "omega (rad/s),A,B,C\n1,1,2,3\n10,4,5,6\n",
        x=0,
        y_unit="Pa",
        series=[
            dict(y=1, label="A"),
            dict(y=2, label="B", y_quantity="g1"),
            dict(y=3, label="C"),
        ],
    )
    assert out["warnings"] == [
        dict(
            code="quantity_assumed",
            axis="y",
            quantity="g1",
            need="y_quantity",
            bindings=[1, 3],
        )
    ]


def test_equal_file_names_and_headers_do_not_merge_independent_bindings(tmp_path):
    series = []
    for i, label in enumerate(("A", "B")):
        folder = tmp_path / label
        folder.mkdir()
        src = folder / "table.csv"
        src.write_text(f"omega (rad/s),G′ (Pa)\n1,1\n10,{i + 2}\n")
        series.append(dict(source=str(src), x=0, y=1, label=label))
    req = dict(rule_id=RULE, series=series)
    doc = project.new()
    out = brief(build(req, doc, {}), req, doc)
    assert [b["series"] for b in out["bindings"]] == ["A", "B"]


def test_linked_grid_uses_original_column_indices_and_actual_colorbar(tmp_path):
    file = Path(__file__).parent / "data/prepared/study_map.csv"
    paper = dict(
        samples=dict(
            A=dict(color="#293B4A", marker="circle"),
            B=dict(color="#20658B", marker="square"),
        ),
        tables=dict(field=dict(source=str(file), samples=["A", "B"], layout="records")),
    )
    request = dict(rule_id="slope_map", table="field")
    path = tmp_path / "map.sciplot"
    service.create(dict(project_file=path, paper=paper, **request))
    doc, _ = project.read(path)
    (fig,) = doc["figures"]
    out = brief(fig, request, doc)
    assert out["marks"] == "grid" and out["y"]["quantity"] == "category"
    assert [out["bindings"][0][k][0] for k in "xyz"] == [1, 0, 2]
    assert out["z"]["label"] == next(iter(compile_plot(fig)["scalar_grids"].values()))["z_label"]
    assert out["z"]["quantity"] == "spatial_slope"
    assert "warnings" not in out
