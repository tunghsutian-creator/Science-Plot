"""A printed unit must be controlled and traceable to a particular input column."""

import pytest

from sciplot_core.current import figure, project, unit_review
from test_adaptive_statistics import independent
from test_current_contracts import compile_table
from test_entrypoint_parity import study
from test_table_inspect import inspect

pytestmark = pytest.mark.usefixtures("study_home")


@pytest.mark.parametrize(
    "unit",
    [
        "source units",
        "raw units",
        "source unit",
        "units",
        "unknown",
        "unreported",
        "TBD",
        "widgets",
    ],
)
@pytest.mark.parametrize("kind", ["ordinary_xy", "categorical", "point", "stat", "tensile_curve"])
def test_reject_uncontrolled_units(tmp_path, kind, unit):
    with pytest.raises(ValueError, match="MPa" if kind == "tensile_curve" else "g cm⁻³"):
        if kind == "stat":
            req = independent(tmp_path)
            req["bindings"]["stats"].update(unit=unit, quantity="Density")
            figure.build(req, project.new(), {})
        else:
            category = kind in {"categorical", "point"}
            x = "Sample" if category else "Strain" if kind == "tensile_curve" else "X"
            y = "Stress" if kind == "tensile_curve" else "Density"
            compile_table(
                tmp_path,
                "categorical" if category else kind,
                f"{x},{y}\n1,2\n2,3",
                x=0,
                y=1,
                y_unit=unit,
                **({"marks": "point"} if kind == "point" else {}),
            )


@pytest.mark.parametrize(
    "heading", ["Y (raw units)", "Y(source unit)", "Y / unknown", "Y[units]", "Y (widgets)"]
)
def test_unknown_measurement_rejects_pseudo_units(tmp_path, heading):
    with pytest.raises(ValueError, match="unit"):
        compile_table(tmp_path, "ordinary_xy", f"X,{heading}\n1,3\n2,4", x=0, y=1)


@pytest.mark.parametrize(
    "heading,expected",
    [
        ("Specific volume", "Specific volume (cm³ g⁻¹)"),
        ("比容 [m3/kg]", "Specific volume (m³ kg⁻¹)"),
        ("Density", "Density (g cm⁻³)"),
        ("密度 (kg/m3)", "Density (kg m⁻³)"),
        ("Break strain", "Elongation at break (%)"),
        ("Tensile modulus", "Tensile modulus (MPa)"),
        ("Tensile toughness", "Tensile toughness (MJ m⁻³)"),
        ("Line length", "Line length (µm)"),
        ("Equivalent diameter", "Equivalent diameter (µm)"),
        ("Cp (J/kg/K)", "Specific heat (J kg⁻¹ K⁻¹)"),
    ],
)
def test_ordinary_ontology(tmp_path, heading, expected):
    fig = compile_table(tmp_path, "ordinary_xy", f"Temperature,{heading}\n1,3\n2,4", x=0, y=1)
    assert [a["label"] for a in fig["spec"]["views"][0]["axes"]] == ["Temperature (°C)", expected]
    assert fig["datasets"]["source:0"]["columns"]["y"]["values"] == [3, 4]


@pytest.mark.parametrize("marks", ["point", "bar"])
def test_category_and_incomplete_unit_row(tmp_path, marks):
    fig = compile_table(
        tmp_path,
        "categorical",
        "Sample,Reading\n,\nA,1\nB,2",
        x=0,
        y=1,
        marks=marks,
        y_quantity="Density",
        unit_row=1,
    )
    assert fig["spec"]["views"][0]["axes"][1]["label"] == "Density (g cm⁻³)"
    (issue,) = unit_review.pending([fig])
    assert (issue["header"], issue["matched_unit"], issue["reason"]) == (
        "Reading",
        "g cm⁻³",
        "inferred_default",
    )


def test_incompatible_and_ambiguous_units(tmp_path):
    for fields in ({"y_unit": "s"}, {"y_unit": "kg/m3", "y_quantity": "Specific volume"}):
        with pytest.raises(ValueError):
            compile_table(tmp_path, "ordinary_xy", "X,Density\n1,2\n2,3", x=0, y=1, **fields)
    study(tmp_path, op="init")
    (tmp_path / "prepared/a.csv").write_text("Temperature,Heat capacity\n20,1.1\n40,1.2")
    opts = dict(rule_id="ordinary_xy", x=0, y=1)
    (diagnostic,) = inspect(tmp_path, **opts)["diagnostics"]
    assert "J kg⁻¹ K⁻¹" in diagnostic["message"] and "J g⁻¹ °C⁻¹" in diagnostic["message"]
    req = dict(name="Heat", source="prepared/a.csv", **opts)
    result = study(tmp_path, op="preflight", kind="create", figures=[req])
    assert result["status"] == "blocked" and "J kg⁻¹ K⁻¹" in str(result)


def test_inferred_evidence_reaches_all_receipts(tmp_path):
    study(tmp_path, op="init")
    (tmp_path / "prepared/a.csv").write_text(
        "Temperature,Density,Specific volume\n20,1,1\n40,0.9,1.1"
    )
    figs = [
        dict(name=name, rule_id="ordinary_xy", x=0, y=y, source="prepared/a.csv", **opts)
        for y, name, opts in [(1, "D", {}), (2, "V", dict(y_unit="cm3/g"))]
    ]
    check, proposal = [
        study(tmp_path, op=op, kind="create", figures=figs, **options)
        for op, options in [("preflight", dict(measure=True)), ("propose", {})]
    ]
    rows = check["unresolved_units"]
    assert [(r["header"], r["column"], r["matched_unit"]) for r in rows] == [
        ("Temperature", 0, "°C"),
        ("Density", 1, "g cm⁻³"),
        ("Specific volume", 2, "cm³ g⁻¹"),
    ]
    assert all(r["reason"] == "inferred_default" and r["table"] == "prepared/a.csv" for r in rows)
    assert proposal["unresolved_units"] == rows
    study(tmp_path, op="accept", proposal_id=proposal["proposal_id"])
    for op in ("statistical_summary", "manuscript_ledger"):
        assert study(tmp_path, op=op)["unresolved_units"] == rows


def test_joint_tables_remember_original_headers(tmp_path):
    req = independent(tmp_path)
    for file in tmp_path.glob("*.csv"):
        file.write_text(file.read_text().replace(" (MPa)", ""))
    binding = req["bindings"]["stats"]
    binding.update(quantity="Density")
    del binding["unit"]
    fig = figure.build(req, project.new(), {})
    assert fig["spec"]["views"][0]["axes"][1]["label"] == "Density (g cm⁻³)"
    assert {(r["header"], r["matched_unit"]) for r in unit_review.pending([fig])} == {
        ("Mean", "g cm⁻³"),
        ("SD", "g cm⁻³"),
        ("Value", "g cm⁻³"),
    }


def test_local_quantity_alias_is_scoped_and_frozen(tmp_path):
    from copy import deepcopy
    from sciplot_core.rendering_contract import domains
    from test_domains import PACK

    pack = deepcopy(PACK)
    pack["quantities"]["elapsed"]["aliases"] = ["Clock reading"]
    digest = domains.save(pack)["sha256"]
    fig = compile_table(tmp_path, "ordinary_xy", "Clock reading,Density\n1,1\n2,1.1", x=0, y=1)
    assert fig["spec"]["views"][0]["axes"][0]["label"] == "Elapsed (ms)"
    assert digest in fig["domain_contracts"]
    study(tmp_path, op="init")
    (tmp_path / "prepared/a.csv").write_text("Clock reading,Density\n1,1\n2,1.1")
    assert inspect(tmp_path, rule_id="ordinary_xy", x=0, y=1)["axes"]["x"]["unit"] == "ms"
    with pytest.raises(ValueError, match="ms"):
        compile_table(
            tmp_path,
            "ordinary_xy",
            "Clock reading,Density\n1,1\n2,1.1",
            x=0,
            y=1,
            x_unit="raw units",
        )


def test_explicit_units_and_unresolved_per_column(tmp_path):
    fig = compile_table(
        tmp_path,
        "ordinary_xy",
        "Temperature,Density\nK,\n297,1\n303,0.9",
        x=0,
        y=1,
        unit_row=1,
        y_unit="kg/m3",
    )
    (issue,) = unit_review.pending([fig])
    assert issue["header"] == "Density" and issue["matched_unit"] == "kg m⁻³"
    assert fig["spec"]["views"][0]["axes"][0]["label"] == "Temperature (K)"


def test_pseudo_unit_preflight_and_propose(tmp_path):
    study(tmp_path, op="init")
    (tmp_path / "prepared/a.csv").write_text("Temperature,Density (source units)\n23,1.1\n28,1.0")
    opts = dict(rule_id="ordinary_xy", x=0, y=1)
    result = inspect(tmp_path, **opts)
    assert not result["mapping"] and "kg m⁻³" in str(result["diagnostics"])
    req = dict(kind="create", figures=[dict(name="D", source="prepared/a.csv", **opts)])
    result = study(tmp_path, op="preflight", **req)
    assert result["status"] == "blocked" and "g cm⁻³" in str(result)
    from sciplot_core.study import handle

    with pytest.raises(ValueError, match="g cm⁻³"):
        handle(tmp_path, dict(op="propose", **req))
