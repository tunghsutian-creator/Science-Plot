"""Independent measurement pairs, units and label expectations for the 12.1 catalog."""

import pytest
from sciplot_core.current import color_review, project, service
from sciplot_core.current.contracts import quantity
from sciplot_core.rendering_contract.quantities import catalog, canonical_unit
from sciplot_core.study import mcp
from test_paper_ink import render
from test_scientific_modules import make

RELAX = "rheology_stress_relaxation"


def build(tmp_path, rule, x, y, *, values="1,2\n2,3\n3,4\n", **options):
    f = tmp_path / "profile.csv"
    f.write_text(f'"{x}","{y}"\n' + values)
    doc = project.new()
    item = dict(rule_id=rule, source=str(f), x=0, y=1, panel_size="90x55", **options)
    (fig,), _, _ = service.assemble(doc, {}, [item])
    return fig


@pytest.mark.parametrize(
    "rule,x,y,qx,qy,unit",
    [
        (RELAX, "Time (s)", "Stress (Pa)", "time", "stress", "Pa"),
        (RELAX, "Time (ms)", "Tensile stress (MPa)", "time", "tensile", "MPa"),
        (RELAX, "t (s)", "Normalized relaxation modulus (1)", "time", "normalized_modulus", ""),
        (RELAX, "t (s)", "Relaxation modulus (kPa)", "time", "relaxation_modulus", "kPa"),
        (RELAX, "t (s)", "G′ (Pa)", "time", "g1", "Pa"),
        (RELAX, "t (s)", "E′ (MPa)", "time", "e1", "MPa"),
        ("rheology_creep", "Time (s)", "J(t) (1/Pa)", "time", "creep_compliance", "Pa⁻¹"),
        ("rheology_creep", "Time (s)", "Strain (%)", "time", "strain", "%"),
        (
            "steady_shear_viscosity",
            "Shear rate (1/s)",
            "Shear stress (Pa)",
            "shear_rate",
            "stress",
            "Pa",
        ),
        ("van_gurp_palmen", "Complex modulus (Pa)", "tan δ (1)", "gstar", "tan", ""),
        ("van_gurp_palmen", "|E*| (GPa)", "Phase angle (°)", "estar", "phase", "°"),
        (
            "uvvis_spectrum",
            "Photon energy (eV)",
            "Reflectance (%)",
            "photon_energy",
            "reflectance",
            "%",
        ),
        (
            "uvvis_spectrum",
            "Wavelength (nm)",
            "Transmittance (%)",
            "wavelength",
            "transmittance",
            "%",
        ),
        ("saxs_profile", "q (1/nm)", "I(q) (1/cm)", "q", "absolute_intensity", "cm⁻¹"),
        ("gpc_sec_chromatogram", "Time (min)", "Intensity (a.u.)", "time", "intensity", "a.u."),
        ("dsc_curve", "T (K)", "Heat flow (W/g)", "temperature", "heat_flow", "W g⁻¹"),
        ("dsc_curve", "t (min)", "Heat flow (W/g)", "time", "heat_flow", "W g⁻¹"),
        ("tga_curve", "Time (h)", "Mass (%)", "time", "mass", "%"),
        ("dtg_curve", "Time (s)", "Mass loss rate (%/min)", "time", "mass_loss_rate", "% min⁻¹"),
        ("cv_curve", "Voltage (V)", "Current (mA)", "voltage", "current", "mA"),
        ("gcd_curve", "Time (s)", "Potential (mV)", "time", "potential", "mV"),
        (
            "battery_cycling",
            "Time (s)",
            "Capacity retention (%)",
            "time",
            "capacity_retention",
            "%",
        ),
        ("battery_cycling", "Cycle number (1)", "Potential (V)", "cycle_number", "potential", "V"),
        (
            "xrd_pattern",
            "Diffraction angle (°)",
            "Intensity (counts)",
            "diffraction_angle",
            "intensity",
            "counts",
        ),
        (
            "xps_spectrum",
            "Binding energy (eV)",
            "Intensity (cps)",
            "binding_energy",
            "intensity",
            "cps",
        ),
        *[
            (r, "Displacement (mm)", "Load (kN)", "displacement", "force", "kN")
            for r in (
                "tensile_curve",
                "compression_curve",
                "compressive_curve",
                "flexural_curve",
                "cyclic_loading",
            )
        ],
    ],
)
def test_pair_preserves_measurements(tmp_path, rule, x, y, qx, qy, unit):
    fig = build(tmp_path, rule, x, y)
    scales = fig["spec"]["scales"]
    assert [s["quantity"] for s in scales] == [qx, qy]
    assert scales[1]["unit"] == unit
    data = fig["datasets"]["source:0"]
    assert data["columns"]["y"]["values"] == [2, 3, 4]
    assert data["provenance"]["transforms"] == []


@pytest.mark.parametrize(
    "title,key",
    [
        ("G(t)/G₀", "normalized_modulus"),
        ("G(t)/G0", "normalized_modulus"),
        ("G(t)/G(t0)", "normalized_modulus"),
        ("G(t)/G(t₀)", "normalized_modulus"),
        ("G(t)/G(0)", "normalized_modulus"),
        ("E(t)/E0", "normalized_modulus"),
        ("E(t)/E(t₀)", "normalized_modulus"),
        ("Relative modulus", "normalized_modulus"),
        ("σ(t)/σ₀", "norm"),
        ("σ(t)/σ(t₀)", "norm"),
        ("σ/σ0", "norm"),
        ("σ(t)/σ(0)", "norm"),
        ("G(t)", "relaxation_modulus"),
        ("E(t)", "relaxation_modulus"),
    ],
)
def test_relaxation_identity(tmp_path, title, key):
    assert quantity(RELAX, title) == key
    suffix = " (MPa)" if key == "relaxation_modulus" else ""
    fig = build(tmp_path, RELAX, "Time (s)", title + suffix, x_scale="linear", y_scale="log")
    assert [s["transform"] for s in fig["spec"]["scales"]] == ["linear", "log"]
    if "(" in title:
        assert fig["spec"]["views"][0]["axes"][1]["label"] == title + suffix
    assert quantity(RELAX, "E(T)") != "relaxation_modulus"


def test_dimensionless_name_reference_and_ink(tmp_path):
    title = "Normalized relaxation modulus, G(t)/G(t₀)"
    fig = build(
        tmp_path, RELAX, "Time (s)", title + " (1)", y_label=title, values="1,1\n2,0.5\n3,0\n"
    )
    assert fig["spec"]["views"][0]["axes"][1]["label"] == title
    svg = render(fig, tmp_path)
    axis = next(
        t for t in svg.findall(".//{*}text") if "".join(t.itertext()).startswith("Normalized")
    )
    assert "".join(axis.itertext()) == title.replace("₀", "0")
    sub = next(n for n in axis if n.text == "0")
    assert float(sub.get("font-size")) < float(axis.get("font-size")) and float(sub.get("y")) > 0


@pytest.mark.parametrize(
    "rule,x",
    [
        ("ftir_spectrum", "Wavenumber (1/cm)"),
        ("xrd_pattern", "Diffraction angle (°)"),
        ("xps_spectrum", "Binding energy (eV)"),
        ("nmr_spectrum", "Chemical shift (ppm)"),
        ("raman_spectrum", "Raman shift (cm^-1)"),
        ("uvvis_spectrum", "Photon energy (eV)"),
        ("saxs_profile", "q (1/nm)"),
        ("gpc_sec_chromatogram", "Time (s)"),
    ],
)
def test_normalized_spectra(tmp_path, rule, x):
    fig = build(tmp_path, rule, x, "Normalized intensity (1)", x_scale="log", y_scale="log")
    assert fig["spec"]["views"][0]["axes"][1]["label"] == "Normalized intensity"
    assert all(s["transform"] == "log" for s in fig["spec"]["scales"])


@pytest.mark.parametrize(
    "rule,x,y,options",
    [
        (RELAX, "Time (s)", "Normalized stress (Pa)", {}),
        (RELAX, "Time (s)", "G(t) (1)", {}),
        (RELAX, "Time (s)", "G(t)/G₀ (1)", {"y_label": "σ/σ₀"}),
        (RELAX, "Time (s)", "Stress (Pa)", {"y_scale": "log", "values": "1,-2\n2,0\n"}),
        ("rheology_creep", "Time (s)", "J(t) (Pa)", {}),
        ("dsc_curve", "Temperature (K)", "Heat flow (W/g)", {"x_unit": "°C"}),
        ("tensile_curve", "Displacement (mm)", "Force (MPa)", {}),
        ("uvvis_spectrum", "Wavelength (eV)", "Reflectance (%)", {}),
        ("uvvis_spectrum", "Wavelength (nm)", "Absorbance (cps)", {}),
        ("xps_spectrum", "Binding energy (eV)", "Normalized intensity (cps)", {}),
        ("xps_spectrum", "Binding energy (eV)", "Intensity (counts)", {"y_unit": "cps"}),
        ("nyquist_plot", "Z′ (Ω)", "−Z″ (kΩ)", {}),
    ],
)
def test_dimensions_and_log_safety(tmp_path, rule, x, y, options):
    with pytest.raises(ValueError, match="unit|Axis|positive|impedance"):
        build(tmp_path, rule, x, y, **options)


def test_log_single_positive_pair_and_zero_remain_observations(tmp_path):
    from sciplot_core.current import figure
    from sciplot_core.plot_grammar.mark_geometry import coordinates

    fig = build(tmp_path, RELAX, "Time (s)", "Stress (Pa)", y_scale="log", values="1,2\n2,0\n")
    ir = figure.compile_plot(fig)
    (layer,) = ir["views"][0]["layers"]
    assert [m["type"] for m in layer["marks"]] == ["point"]
    assert coordinates(ir, layer)["y"] == [2, None]
    assert fig["datasets"]["source:0"]["columns"]["y"]["values"] == [2, 0]


def test_nyquist_explicit_zoom_and_raw_points(tmp_path):
    limits = {"x": [0.9, 3.1], "y": [1.9, 4.1]}
    fig = build(tmp_path, "nyquist_plot", "Z′ (Ω)", "−Z″ (Ω)", limits=limits)
    assert [s["domain"] for s in fig["spec"]["scales"]] == [limits["x"], limits["y"]]
    with pytest.raises(ValueError, match="exclude measurements"):
        build(tmp_path, "nyquist_plot", "Z′ (Ω)", "−Z″ (Ω)", limits={"x": [1, 2]})
    assert fig["spec"]["views"][0]["aspect"] == "equal"
    assert fig["datasets"]["source:0"]["columns"]["x"]["values"] == [1, 2, 3]


def test_catalog_unit_aliases():
    for u in ("Pa", "kPa", "MPa", "GPa"):
        assert canonical_unit("1/" + u) == canonical_unit(u + "^-1") == u + "⁻¹"
    assert "paper_config.palette" in catalog()["condition_colors_usage"]
    assert "condition_colors_usage" in mcp.rules({"domain": "mechanics"})


def test_only_automatic_condition_paint_is_exempt(tmp_path):
    text = "Sample,Component,Crystal mass fraction (%),Low (%),High (%)\nA,U,4,2,5\nA,V,3,2,7\nB,U,5,3,6\nB,V,3,1,4\n"
    spec = dict(name="Fig1", rule_id="crystal_mass_fraction", table="p", components=["V", "U"])
    file, fs = make(
        tmp_path,
        {"p": text},
        [spec, dict(spec, name="S1", marks="point", bounds=["Low", "High"], evidence_for="Fig1")],
    )
    doc, _ = project.read(file)
    result = color_review.review(fs[1], doc)
    assert any(
        ch["source"] == "condition_colors"
        for row in result["colors"]
        for ch in row["channels"].values()
    )
    assert not [w for w in result["soft_warnings"] if w["code"] == "off_palette_color"]
    doc = project.new()
    f = tmp_path / "manual.csv"
    f.write_text("Sample,Strain (%),Stress (Pa)\nA,1,1\nA,2,2\n")
    cfg = dict(
        paper=dict(
            samples={"A": dict(color="#3167bf", marker="circle")},
            tables=dict(t=dict(source=str(f), layout="records", samples=["A"])),
        )
    )
    (manual,), _, _ = service.assemble(
        doc, cfg, [dict(name="Fig2", rule_id="tensile_curve", table="t")]
    )
    warnings = color_review.review(manual, doc)["soft_warnings"]
    assert any(
        w["code"] == "off_palette_color" and "paper_config.palette" in w["message"]
        for w in warnings
    )


def test_preexisting_v4_quantity_cannot_redefine_builtin_mechanics():
    from sciplot_core.foundation.json_hashing import canonical_json_sha256
    from sciplot_core.rendering_contract import domains
    from sciplot_core.current.contracts import allowed_units

    pack = dict(
        domain_id="lab",
        quantities={
            "force": dict(
                dimension="dimensionless",
                label="Force ratio",
                unit="",
                scale="linear",
                direction="ascending",
            )
        },
        rules={"lab_force": dict(x="time", y="force", marks="line")},
    )
    with pytest.raises(ValueError, match="Reserved"):
        domains.normalize(pack)
    doc = dict(domain_contracts={canonical_json_sha256(pack): pack})
    with domains.using(doc) as scoped:
        assert allowed_units("force") == [""]
        assert quantity("lab_force", "Force ratio") == "force"
        assert "force" not in scoped["rules"]["tensile_curve"]["y_options"]
    assert allowed_units("force") == ["mN", "N", "kN"]
    assert "force" in catalog()["rules"]["tensile_curve"]["y_options"]


@pytest.mark.parametrize(
    "rule,x,y,key",
    [
        ("saxs_profile", "q (1/nm)", "I(q) (a.u.)", "intensity"),
        ("saxs_profile", "q (1/nm)", "I(q) (cm⁻¹)", "absolute_intensity"),
        ("dtg_curve", "Time (min)", "DTG (%/min)", "mass_loss_rate"),
        ("dtg_curve", "Temperature (K)", "DTG (%/K)", "derivative_mass"),
        (RELAX, "Time (s)", "σ(t) (kPa)", "stress"),
    ],
)
def test_symbols_keep_the_measured_dimension(tmp_path, rule, x, y, key):
    from sciplot_core.current.guide import guide

    fact = guide(dict(rule_id=rule, x=x, y=y))
    assert fact["y"]["quantity"] == key
    assert build(tmp_path, rule, x, y)["spec"]["scales"][1]["quantity"] == key
