"""A general plot must not borrow a specialist's channel just because its ID matches."""

import pytest

from sciplot_core.current import contracts, figure, project, unit_review
from sciplot_core.current.statistical_binding import statistical_axis
from sciplot_core.rendering_contract.quantities import allowed_units, catalog, unit_suffix
from test_adaptive_statistics import independent
from test_current_contracts import compile_table
from test_table_inspect import inspect


pytestmark = pytest.mark.usefixtures("study_home")


def statistics(root, title, unit):
    req = independent(root)
    binding = req["bindings"]["stats"]
    binding["quantity"] = title
    del binding["unit"]
    if unit is not None:
        binding["unit"] = unit
    for path in (root / "wide.csv", root / "raw.csv"):
        path.write_text(path.read_text().replace(" (MPa)", ""))
    return req


def build(root, rule, title, unit):
    if rule == "statistics":
        return figure.build(statistics(root, title, unit), project.new(), {})
    x = "Time (s)" if rule == "ordinary_xy" else "Sample"
    y = title if unit is None else f"{title} ({unit})"
    return compile_table(root, rule, f"{x},{y}\n1,2\n2,3", x=0, y=1)


@pytest.mark.parametrize("rule", ["ordinary_xy", "categorical", "statistics"])
@pytest.mark.parametrize(
    "title,unit,label",
    [
        ("Modulus", "MPa", "Modulus (MPa)"),
        ("modulus", "GPa", "Modulus (GPa)"),
        ("模量", "MPa", "Modulus (MPa)"),
        ("Torque", "Nm", "Torque (N·m)"),
        ("扭矩", "N·m", "Torque (N·m)"),
        ("Distribution", None, "Distribution"),
        ("Distribution", "%", "Distribution (%)"),
        ("Norm", None, "Norm"),
        ("Tan", None, "Tan"),
        ("Elongation", "%", "Elongation (%)"),
        ("Elongation", "mm", "Elongation (mm)"),
        ("Tensile", "MPa", "Tensile (MPa)"),
        ("Flexural", "N", "Flexural (N)"),
        ("Compressive", "kPa", "Compressive (kPa)"),
        ("Intensity", "mV", "Intensity (mV)"),
        ("Intensity", "a.u.", "Intensity (a.u.)"),
        ("Intensity", "mAU", "Intensity (mAU)"),
        ("Phase", "%", "Phase (%)"),
        ("Phase", "deg", "Phase (°)"),
        ("Mass", "g", "Mass (g)"),
        ("Mass", "mg", "Mass (mg)"),
        ("Mass", "kg", "Mass (kg)"),
        ("Mass", "%", "Mass (%)"),
        ("Length", "um", "Length (µm)"),
        ("Strength", "MPa", "Strength (MPa)"),
        ("Toughness", "MJ/m3", "Toughness (MJ m⁻³)"),
        ("Specific heat", "J/kg/K", "Specific heat (J kg⁻¹ K⁻¹)"),
        ("Storage modulus", "MPa", "Storage modulus (MPa)"),
        ("Loss modulus", "MPa", "Loss modulus (MPa)"),
        ("Normalized modulus", None, "Normalized modulus"),
        ("Relaxation modulus", "kPa", "Relaxation modulus (kPa)"),
        ("Impact", "J", "Impact (J)"),
        ("Strain", "1", "Strain"),
        ("Complex modulus", "Pa", "|G*| (Pa)"),
        ("|G*|", "GPa", "|G*| (GPa)"),
        ("Screw torque", None, "Screw torque (N·m)"),
        ("Phase angle", None, "δ (°)"),
        ("Normalized stress", None, "σ/σ₀"),
        ("Break strain", None, "Elongation at break (%)"),
        ("Tensile stress", None, "Tensile stress (MPa)"),
        ("Tensile modulus", None, "Tensile modulus (MPa)"),
    ],
)
def test_general_and_specific_titles(tmp_path, rule, title, unit, label):
    fig = build(tmp_path, rule, title, unit)
    assert figure.compile_plot(fig)["views"][0]["axes"][1]["label"] == label
    if rule == "statistics":
        assert {r["quantity"] for r in fig["statistics"].values()} == {title}
        assert {s["y_quantity"] for s in fig["sources"]} == {title}


@pytest.mark.parametrize("rule", ["ordinary_xy", "categorical", "statistics"])
def test_ontology_titles_keep_all_declared_units(tmp_path, rule):
    # Check every controlled display title, including symbols and dimensionless quantities.
    binding = statistics(tmp_path, "Value", None)["bindings"]["stats"]
    cache = {}
    for group in ("definitions", "general_terms"):
        for key, definition in catalog()[group].items():
            title = definition["label"]
            for unit in allowed_units(key, general=group == "general_terms"):
                if rule == "statistics":
                    axis = statistical_axis(dict(binding, quantity=title, unit=unit), cache)
                else:
                    axis = contracts.resolve_axis(
                        rule, contracts.rule_for(rule)[1], "y", title, None, [unit], {}
                    )
                assert (axis["label"], axis["unit"]) == (title + unit_suffix(unit), unit), (
                    rule,
                    key,
                    unit,
                )


@pytest.mark.parametrize("rule", ["ordinary_xy", "categorical", "statistics"])
@pytest.mark.parametrize(
    "title,expected",
    [
        ("Temperature", "°C"),
        ("Density", "g cm⁻³"),
        ("Specific volume", "cm³ g⁻¹"),
        ("Wavenumber", "cm⁻¹"),
        ("Molar mass", "g mol⁻¹"),
        ("Strain", "%"),
        ("Tensile strength", "MPa"),
        ("Flexural strength", "MPa"),
        ("Compressive strength", "MPa"),
        ("Tensile modulus", "MPa"),
        ("Tensile toughness", "MJ m⁻³"),
        ("Impact strength", "kJ m⁻²"),
        ("Cell diameter", "µm"),
        ("Equivalent diameter", "µm"),
        ("Line length", "µm"),
    ],
)
def test_default_unit_stays_reviewable(tmp_path, rule, title, expected):
    fig = build(tmp_path, rule, title, None)
    assert fig["spec"]["views"][0]["axes"][1]["label"] == title + unit_suffix(expected)
    issues = unit_review.pending([fig])
    assert len(issues) == (3 if rule == "statistics" else 1)
    assert {(i["reason"], i["matched_unit"]) for i in issues} == {("inferred_default", expected)}


@pytest.mark.parametrize(
    "title,choices",
    [
        ("Mass", {"g", "mg", "kg", "%"}),
        ("Specific heat", {"J g⁻¹ K⁻¹", "J kg⁻¹ K⁻¹"}),
        ("Modulus", {"Pa", "GPa"}),
        ("模量", {"Pa", "GPa"}),
        ("Stress", {"kPa", "MPa"}),
        ("Strength", {"MPa", "GPa"}),
        ("Toughness", {"MJ m⁻³", "kJ m⁻²"}),
        ("Length", {"nm", "µm", "m"}),
        ("Phase", {"°", "%"}),
        ("Intensity", {"a.u.", "mV"}),
    ],
)
def test_no_scale_guess_in_inspection_or_binding(tmp_path, title, choices):
    folder = tmp_path / "prepared"
    folder.mkdir()
    (folder / "a.csv").write_text(f"Time (s),{title}\n1,2\n2,3")
    for opts in ({}, dict(rule_id="ordinary_xy", x=0, y=1)):
        result = inspect(tmp_path, **opts)
        assert choices <= set(result["columns"][1]["unit_candidates"])
        if opts:
            assert not result["mapping"]
            assert all(x in result["diagnostics"][0]["message"] for x in choices)
    for rule in ("ordinary_xy", "categorical", "statistics"):
        with pytest.raises(ValueError, match="unit") as exc:
            build(tmp_path, rule, title, None)
        assert all(x in str(exc.value) for x in choices)


@pytest.mark.parametrize("rule", ["ordinary_xy", "categorical", "statistics"])
def test_contradictory_units_still_rejected(tmp_path, rule):
    for title, unit in (("Temperature", "MPa"), ("Modulus", "K"), ("Length", "s"), ("Mass", "V")):
        with pytest.raises(ValueError, match="unit"):
            build(tmp_path, rule, title, unit)


@pytest.mark.parametrize(
    "name,headers,expected",
    [
        ("van_gurp_palmen", "Modulus,Phase", ["|G*| (Pa)", "δ (°)"]),
        ("tga_curve", "Temperature,Mass", ["Temperature (°C)", "Mass (%)"]),
        ("gpc_sec_chromatogram", "Molar mass,Distribution", ["Molar mass (g mol⁻¹)", "dW/dlog M"]),
        ("torque_curve", "Time,Torque", ["Time (s)", "Screw torque (N·m)"]),
        ("tensile_curve", "Strain,Stress", ["Strain (%)", "Tensile stress (MPa)"]),
        ("tensile_strength", "Sample,Strength", ["Sample", "Tensile strength (MPa)"]),
    ],
)
def test_specialist_rules_keep_their_axes(tmp_path, name, headers, expected):
    fig = compile_table(tmp_path, name, f"{headers}\n1,2\n2,3", x=0, y=1)
    assert [a["label"] for a in figure.compile_plot(fig)["views"][0]["axes"]] == expected


def test_explicit_quantities_and_unit_evidence(tmp_path):
    opts = dict(x=0, y=1, y_quantity="Modulus", y_unit="GPa")
    fig = compile_table(tmp_path, "ordinary_xy", "Step,Value\n1,2\n2,3", **opts)
    assert fig["spec"]["views"][0]["axes"][1]["label"] == "Modulus (GPa)"
    with pytest.raises(ValueError, match="Conflicting units"):
        compile_table(tmp_path, "ordinary_xy", "Step,Modulus (MPa)\n1,2\n2,3", **opts)
    req = independent(tmp_path)
    b = req["bindings"]["stats"]
    del b["unit"]
    b["quantity"] = "Modulus"
    fig = figure.build(req, project.new(), {})
    assert fig["spec"]["views"][0]["axes"][1]["label"] == "Modulus (MPa)"
    assert not unit_review.pending([fig])
    b["unit"] = "GPa"
    with pytest.raises(ValueError, match="Conflicting units"):
        figure.build(req, project.new(), {})


def test_category_inspection_uses_the_sample_as_x_and_preserves_row_one(tmp_path):
    (tmp_path / "prepared").mkdir()
    path = tmp_path / "prepared/a.csv"
    path.write_text("Sample,Mass\nA,1\nB,2")
    for opts in (
        {},
        dict(rule_id="categorical"),
        dict(rule_id="categorical", x="Sample", y="Mass"),
    ):
        result = inspect(tmp_path, **opts)
        assert result["unit_row"] is None and result["row_count"] == 2
        assert {"mg", "%"} <= set(result["columns"][1]["unit_candidates"])
        if opts:
            assert not result["mapping"] and "mg" in result["diagnostics"][0]["message"]
    path.write_text("Sample,Intensity (mV)\nA,1\nB,2")
    result = inspect(tmp_path, rule_id="categorical")
    assert result["mapping"] == {"x": 0, "y": 1}
    assert result["axes"]["y"]["label"] == "Intensity (mV)"
    for marks in ("bar", "point"):
        fig = compile_table(tmp_path, "categorical", path.read_text(), x=0, y=1, marks=marks)
        assert [v for d in fig["datasets"].values() for v in d["columns"]["y"]["values"]] == [1, 2]
    path.write_text("Sample,Mass\n,mg\nA,1\nB,2")
    result = inspect(tmp_path, rule_id="categorical")
    assert result["unit_row"] == 1 and result["row_count"] == 2
    assert result["axes"]["y"]["label"] == "Mass (mg)"


def test_linked_unit_pins_respect_rule_scope(tmp_path):
    from sciplot_core.current import linked, service

    path = tmp_path / "signals.csv"
    path.write_text("Time,Intensity\ns,mV\nA,A\n1,2\n2,3")
    file = tmp_path / "paper.sciplot"
    config = dict(
        samples=dict(A=dict(marker="circle", color="#112233")),
        units={"ordinary_xy.intensity": "mV", "categorical.phase": "%", "categorical.length": "mm"},
    )
    service.create(
        dict(
            project_file=file,
            paper=dict(config, tables=dict(detector=str(path))),
            figures=[
                dict(
                    name="Signal",
                    rule_id="ordinary_xy",
                    table="detector",
                    samples=["A"],
                    x="Time",
                    y="Intensity",
                )
            ],
        )
    )
    fig = project.read(file)[0]["figures"][0]
    assert figure.compile_plot(fig)["views"][0]["axes"][1]["label"] == "Intensity (mV)"
    for key, unit in [
        ("ordinary_xy.temperature", "MPa"),
        ("gpc_sec_chromatogram.intensity", "mV"),
        ("tga_curve.mass", "g"),
        ("van_gurp_palmen.phase", "%"),
    ]:
        with pytest.raises(ValueError, match="unit"):
            linked.profiles(dict(config, units={key: unit}))


def test_local_quantity_id_precedes_general_fallback(tmp_path):
    from sciplot_core.rendering_contract import domains

    pack = dict(
        domain_id="lab",
        quantities={"length": dict(dimension="length", unit="mm", label="Gauge length")},
        rules={"lab_size": dict(x="time", y="length")},
    )
    digest = domains.save(pack)["sha256"]
    fig = compile_table(tmp_path, "ordinary_xy", "Time (s),Length\n1,2\n2,3", x=0, y=1)
    assert fig["spec"]["views"][0]["axes"][1]["label"] == "Gauge length (mm)"
    assert digest in fig["domain_contracts"]


def test_preflight_uses_general_title_for_repairs_and_real_first_row(tmp_path):
    from test_entrypoint_parity import study, stdio

    study(tmp_path, op="init")
    (tmp_path / "prepared/a.csv").write_text("Sample,Modulus (MPa)\nA,1\nB,2")
    panel = dict(name="M", rule_id="categorical", x=0, y=1, source="prepared/a.csv")
    check, bad = stdio(
        tmp_path,
        [
            ("study_preflight", dict(kind="create", figures=[f]))
            for f in (panel, dict(panel, y_label="Temperature (MPa)"))
        ],
    )
    assert check["structuredContent"]["status"] == "ready"
    issue = bad["structuredContent"]["issues"][0]
    assert issue["expected"] == "Modulus (MPa)"
    assert not (tmp_path / "Paper.sciplot").exists()


@pytest.mark.parametrize(
    "quantity,label", [("Modulus (MPa)", "Modulus (MPa)"), ("Torque [Nm]", "Torque (N·m)")]
)
def test_inline_statistical_unit_printed_once(tmp_path, quantity, label):
    fig = build(tmp_path, "statistics", quantity, None)
    assert figure.compile_plot(fig)["views"][0]["axes"][1]["label"] == label
    assert {ds["columns"]["y"]["label"] for ds in fig["datasets"].values()} == {label}
    assert {g["quantity"] for g in fig["statistics"].values()} == {quantity}


def test_inline_units_consistent_across_statistical_outputs(tmp_path):
    from test_bivariate import joint
    from sciplot_core.current import public_data, service
    from sciplot_core.study import statistical_report

    req = joint(tmp_path)
    req["bindings"]["trade"].update(x_quantity="Elongation (%)", y_quantity="Strength (MPa)")
    [fig], _, _ = service.assemble(project.new(), {}, [req])
    assert [a["label"] for a in figure.compile_plot(fig)["views"][0]["axes"]] == [
        "Elongation (%)",
        "Strength (MPa)",
    ]
    cells = {v for row in public_data.sheet(fig).rows() for v in row}
    assert {"X Mean · Elongation (%)", "Y Mean · Strength (MPa)"} <= cells
    assert statistical_report.audit_panel(fig, "Fig 1a", []).units == [
        "Elongation (%)",
        "Strength (MPa)",
    ]


def test_inline_units_consistent_in_specimen_distributions(tmp_path):
    from test_distribution_display import distribution
    from sciplot_core.current import service

    req = distribution(tmp_path)
    req["bindings"]["force"]["quantity"] = "Force (N)"
    [fig], _, _ = service.assemble(project.new(), {}, [req])
    assert figure.compile_plot(fig)["views"][0]["axes"][1]["label"] == "Force (N)"
    req["bindings"]["force"]["quantity"] = "Force (MPa)"
    with pytest.raises(ValueError, match="unit"):
        service.assemble(project.new(), {}, [req])


def test_statistical_report_retains_canonical_unit_spelling(tmp_path):
    from sciplot_core.study import statistical_report

    fig = build(tmp_path, "statistics", "Viscosity (Pa s)", None)
    assert figure.compile_plot(fig)["views"][0]["axes"][1]["label"] == "Viscosity (Pa s)"
    assert set(statistical_report.audit_panel(fig, "Fig 1a", []).units) == {"Viscosity (Pa·s)"}


@pytest.mark.parametrize(
    "title,unit,relabel",
    [
        ("Molar mass", "g/mol", "Apparent molar mass"),
        ("Cell density", "cells/cm³", "Initial cell density N₀"),
        ("Cell density", "cells/cm³", "Initial cell density, N₀"),
        ("Thickness position", "mm", "Distance from mold wall"),
        ("Storage modulus", "Pa", "Apparent storage modulus"),
    ],
)
def test_qualified_titles_preserve_the_measured_family(tmp_path, title, unit, relabel):
    fig = compile_table(
        tmp_path, "ordinary_xy", f"Time (s),{title} ({unit})\n1,2\n3,4", x=0, y=1, y_label=relabel
    )
    axis = fig["spec"]["views"][0]["axes"][1]
    assert axis["label"] == relabel + unit_suffix(contracts.canonical_unit(unit))
    with pytest.raises(ValueError, match="Axis"):
        compile_table(
            tmp_path,
            "ordinary_xy",
            f"Time (s),{title} ({unit})\n1,2\n3,4",
            x=0,
            y=1,
            y_label=f"Initial loss modulus ({unit})",
        )


@pytest.mark.parametrize(
    "title,unit,wrong",
    [
        ("Specific impact strength", "kJ m⁻² cm³ g⁻¹", "kJ m⁻²"),
        ("Specific flexural strength", "MPa cm³ g⁻¹", "MPa"),
        ("Specific flexural modulus", "GPa cm³ g⁻¹", "GPa"),
        ("Initial cell density N₀", "cells cm⁻³", "g cm⁻³"),
        ("Apparent molar mass", "g mol⁻¹", "g"),
    ],
)
def test_scientific_headers_cannot_bypass_units(tmp_path, title, unit, wrong):
    with pytest.raises(ValueError, match="units"):
        build(tmp_path, "ordinary_xy", title, wrong)
    fig = compile_table(
        tmp_path, "ordinary_xy", f"Additive loading (phr),{title} ({unit})\n0,2\n3,4", x=0, y=1
    )
    assert [s["unit"] for s in fig["spec"]["scales"]] == ["phr", unit]
    assert fig["spec"]["views"][0]["axes"][1]["label"] == title + unit_suffix(unit)
    assert not unit_review.pending([fig])


def test_formulation_loading_cannot_be_displayed_as_time(tmp_path):
    with pytest.raises(ValueError, match="Axis"):
        compile_table(
            tmp_path,
            "ordinary_xy",
            "Additive loading in phr,Mass (g)\n1,2\n3,4",
            x=0,
            y=1,
            x_label="Time (phr)",
        )
