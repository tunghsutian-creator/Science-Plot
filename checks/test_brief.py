"""Exercise the pre-draw projection against sealed columns and style origins."""

from pathlib import Path

import pytest

from sciplot_core.current import preferences, project, service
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
    chosen = _report(
        tmp_path, text, x="omega", y=1, y_quantity="g2", x_unit="rad/s", y_unit="kPa"
    )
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


def test_saved_explicit_and_out_of_scope_are_distinct(tmp_path):
    src = tmp_path / "sweep.csv"
    src.write_text("omega (rad/s),G′ (Pa),G″ (Pa)\n1,8,3\n10,12,6\n")
    path = tmp_path / "old.sciplot"
    req = dict(rule_id=RULE, source=str(src), x=0, y=1)
    made = service.create(
        dict(req, project_file=path, line_width_pt=1.25, marker_size_pt=4)
    )
    plan = preferences.remember(
        path,
        dict(
            mode="plan",
            expected_generation=made["generation"],
            plot_id=made["plot_id"],
            fields=["line_width_pt", "marker_size_pt"],
        ),
    )
    preferences.remember(path, plan["apply_request"])
    doc, _ = project.read(path)
    changed = dict(req, marker_size_pt=2)
    out = brief(build(changed, doc, {}), changed, doc)
    assert out["applied"] == {"line_width_pt": 1.25}
    assert out["explicit"] == {"marker_size_pt": 2}
    assert out["ignored"] == [dict(field="marker_size_pt", value=4, reason="override")]
    other = dict(req, y=2)
    out = brief(build(other, doc, {}), other, doc)
    assert "applied" not in out
    assert [v["reason"] for v in out["ignored"]] == ["scope", "scope"]


def test_stored_padding_does_not_cross_log_and_linear_axes(tmp_path):
    src = tmp_path / "time.csv"
    src.write_text("time (s),norm (1)\n1,1\n10,0.7\n100,0.2\n")
    req = dict(
        rule_id="rheology_stress_relaxation",
        source=str(src),
        x=0,
        y=1,
        x_scale="linear",
    )
    key = preferences.scope(req["rule_id"], "time", ["norm"], "line")
    doc = project.new()
    doc["preferences"] = [
        dict(scope=key, field="x_padding", value=[0.1, 0.2], transform="log")
    ]
    out = brief(build(req, doc, {}), req, doc)
    assert "applied" not in out
    assert out["ignored"] == [
        dict(field="x_padding", value=[0.1, 0.2], reason="scale", saved="log")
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
    assert (
        out["z"]["label"] == compile_plot(fig)["scalar_grids"]["mark:scalar"]["z_label"]
    )
    assert out["z"]["quantity"] == "spatial_slope"
    assert "warnings" not in out
