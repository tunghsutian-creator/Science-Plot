"""Small deterministic cases for the current boundary, independent of instrument files."""

from __future__ import annotations

import math
import os

import pytest

from sciplot_core.current import project, service
from sciplot_core.rendering_contract.quantities import normalize_label
from sciplot_core.plot_backends.scientific_labels import native_label
from sciplot_core.current.figure import build, compile_plot
from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence


def table(tmp_path, text, name="sample.csv"):
    file = tmp_path / name
    file.write_text(text + "\n", encoding="utf-8")
    return str(file)


def compile_table(tmp_path, rule, text, **props):
    fig = build(
        {"source": table(tmp_path, text), "rule_id": rule, **props}, project.new(), {}
    )
    compile_plot(fig)
    return fig


def test_quantity_label_runs():
    assert (
        native_label(r"|\eta^{*}| (Pa s)")
        == native_label("|η*| (Pa s)")
        == r"|\italic{η}^{*}| (Pa s)"
    )
    assert native_label("S (decades mm⁻¹)") == r"\italic{S} (decades mm^{−1})"
    assert native_label("σ/σ₀") == r"\italic{σ}/\italic{σ}_{0}"
    assert native_label("Heat flow (W g⁻¹)") == r"Heat flow (W g^{−1})"
    assert native_label(r"\bold{unsafe}") == r"{\backslash}bold\{unsafe\}"
    assert normalize_label("S (decades/mm)") == "S (decades mm⁻¹)"
    assert normalize_label("S (decades/mm)", unit="decades/mm") == "S (decades mm⁻¹)"
    assert normalize_label("S", unit="decades/mm") == "S (decades mm⁻¹)"
    assert normalize_label("Signal (dry)") == "Signal (dry)"
    parts = [{"text": "ω", "italic": False}, {"text": " (rad s⁻¹)", "italic": False}]
    assert native_label("ω (rad s⁻¹)", parts) == native_label("ω (rad s⁻¹)")


def test_dense_dma_keeps_the_line(tmp_path):
    data = "Temperature (°C),Storage modulus (MPa)\n" + "\n".join(
        f"{i},{550 - i}" for i in range(500)
    )
    fig = compile_table(
        tmp_path, "dma_temperature_sweep", data, x="Temperature", y="Storage modulus"
    )
    ir = compile_plot(fig)
    assert ir["views"][0]["axes"][1]["label"] == "E′ (MPa)"
    markers = physical_marker_occurrence(ir, ir["views"][0])
    assert 2 < len(markers.glyphs) < 80 and not markers.collisions
    assert len(ir["datasets"]["source:0"]["columns"]["x"]["values"]) == 500
    assert {0, 499} <= set(markers.indices("layer:response:0:points"))


def test_dynamic_ranges_do_not_depend_on_a_specific_experiment(tmp_path):
    limits = []
    for lo, hi in ((1e-5, 5e-4), (0.1, 100), (200, 50000), (3, 4)):
        f = compile_table(
            tmp_path, "rheology_frequency_sweep", f"omega,G′\n{lo},2\n{hi},5"
        )
        assert f["spec"]["views"][0]["axes"][1]["label"] == "G′ (Pa)"
        scale = f["spec"]["scales"][0]
        assert all(end["mode"] == "auto" for end in scale["domain_rule"].values())
        a, b = scale["domain"]
        assert 0 < a < lo < hi < b
        assert len(f["spec"]["views"][0]["axes"][0]["ticks"]) >= 2
        limits.append((a, b))
    assert len(set(limits)) == 4


@pytest.mark.parametrize(
    ("rule", "hdr", "expected", "y"),
    [
        ("compression_curve", "X,Y", "Compressive stress (MPa)", "compressive_stress"),
        ("flexural_curve", "X,Y", "Flexural stress (MPa)", "flexural_stress"),
        (
            "rheology_stress_relaxation",
            "Time (s),Normalized stress",
            "σ/σ₀",
            "normalized_stress",
        ),
        (
            "rheology_frequency_sweep",
            "omega,Complex viscosity (Pa·s)",
            "|η*| (Pa s)",
            "complex_viscosity",
        ),
        ("dma_frequency_sweep", "omega,Loss modulus (Pa)", "E″ (Pa)", "loss_modulus"),
        ("rheology_frequency_sweep", "omega,Phase angle (°)", "δ (°)", "phase_angle"),
    ],
)
def test_processed_y_is_plotted_verbatim(tmp_path, rule, hdr, expected, y):
    f = compile_table(tmp_path, rule, hdr + "\n1,0.91\n5,0.72", x=0, y=y)
    assert f["spec"]["views"][0]["axes"][1]["label"] == expected
    d = f["datasets"]["source:0"]
    assert (
        d["columns"]["y"]["values"] == [0.91, 0.72]
        and d["provenance"]["transforms"] == []
    )


def test_tts_uses_external_coordinates_and_both_moduli(tmp_path):
    f = compile_table(
        tmp_path,
        "rheology_tts",
        "reduced_frequency,G′,G″\n0.00001,11,8\n0.01,100,22\n10,3200,1200\n500,4900,1600",
        x="reduced_frequency",
        series=[dict(y="G′", label="G′"), dict(y="G″", label="G″")],
    )
    assert f["spec"]["views"][0]["axes"][1]["label"] == "G′, G″ (Pa)"
    axis = f["spec"]["views"][0]["axes"][0]
    assert any(
        run.get("subscript") and run["text"] == "T" for run in axis["label_runs"]
    )
    assert len(axis["ticks"]) <= 6
    assert f["datasets"]["source:1"]["columns"]["x"]["values"] == [1e-5, 0.01, 10, 500]


def test_named_dsc_and_spectral_display(tmp_path):
    f = compile_table(
        tmp_path,
        "dsc_curve",
        "Temperature,Heat flow,Temperature,Heat flow\nC,W/g,C,W/g\nA,A,B,B\n10,1,10,2\n20,-2,20,-1\n15,3,15,2",
    )
    assert [s["sample"] for s in f["sources"]] == ["A", "B"]
    assert f["datasets"]["source:0"]["columns"]["x"]["values"] == [10, 20, 15]
    one = compile_table(
        tmp_path, "dsc_curve", "Temperature,Heat flow\nC,W/g\nA,A\n10,1\n20,-2\n15,3"
    )
    assert one["sources"][0]["sample"] == "A"
    first = compile_table(
        tmp_path, "dsc_curve", "Temperature,Heat flow\nC,W/g\n1,1\n2,3"
    )
    assert first["datasets"]["source:0"]["columns"]["x"]["values"] == [1, 2]
    spectra = compile_table(
        tmp_path,
        "ftir_spectrum",
        "X,A,B\n4000,95,90\n2900,94,83\n2000,95,78\n1400,90,80\n800,98,90",
        series=[dict(y="A", label="A"), dict(y="B", label="B")],
    )
    assert spectra["spec"]["scales"][0]["direction"] == "descending"
    assert "display_stack" in spectra["spec"]["views"][0]


def test_impact_uses_supplied_statistics(tmp_path):
    box = {
        "whisker_low": 2,
        "q1": 3,
        "median": 4,
        "q3": 5,
        "whisker_high": 6,
        "mean": 4,
    }
    fig = compile_table(
        tmp_path,
        "impact_metric",
        "sample,impact\nz,2\nz,4\nz,6\na,2\na,4\na,6",
        x="sample",
        y="impact",
        boxes={"a": box, "z": box},
    )
    assert fig["spec"]["views"][0]["layers"][0]["marks"][1]["summary"] == box


@pytest.mark.parametrize(
    ("rule", "bad"),
    [
        ("rheology_tts", "x,y\n0,1\n1,3"),
        ("rheology_stress_relaxation", "Time (s),Stress (Pa)\n1,2\n2,3"),
        ("dma_temperature_sweep", "temperature,G′\n2,3\n4,5"),
        ("tensile_curve", "X,Y (s)\n0,1\n2,3"),
        ("dsc_curve", "X,Y\n1,NaN\n4,8"),
        ("tensile_curve", "X,Y,Y\n1,2,3\n4,5,6"),
        ("not_a_rule", "x,y\n1,2\n4,5"),
    ],
)
def test_no_generic_fallback_or_partial_suite(tmp_path, rule, bad):
    target = tmp_path / "fail.sciplot"
    honest = {
        "rule_id": "tensile_curve",
        "source": table(tmp_path, "x,y\n1,2\n2,3", "a.csv"),
    }
    with pytest.raises(ValueError):
        service.create(
            {
                "project_file": target,
                "figures": [honest, {"source": table(tmp_path, bad), "rule_id": rule}],
            }
        )
    assert not target.exists()


def test_safe_save_old_file_and_conflicts(tmp_path, monkeypatch):
    file = tmp_path / "study.sciplot"
    request = {
        "project_file": file,
        "source": table(tmp_path, "x,y\n1,1\n2,3"),
        "rule_id": "dsc_curve",
    }
    state = service.create(request)
    previous = file.read_bytes()
    with pytest.raises(project.Conflict):
        service.create(request)
    for blob in [
        b"PK\x03\x04old",
        previous + b"junk",
        previous[:-1],
        previous[:18] + bytes([previous[18] ^ 1]) + previous[19:],
    ]:
        with pytest.raises(ValueError):
            project.unpack(blob)
    change = {
        "mode": "plan",
        "plot_id": state["plot_id"],
        "target_id": "axis:x",
        "property": "label",
        "value": "T (°C)",
    }
    apply = service.intent(file, change)["apply_request"]

    def interrupted(*args):
        raise OSError("simulated interrupted replacement")

    with monkeypatch.context() as local:
        local.setattr(os, "replace", interrupted)
        with pytest.raises(OSError, match="simulated"):
            service.intent(file, apply)
    assert file.read_bytes() == previous and not list(tmp_path.glob(".sciplot-*"))
    other = service.intent(file, {**change, "value": "Temperature / °C"})[
        "apply_request"
    ]
    service.intent(file, apply)
    with pytest.raises(project.Conflict):
        service.intent(file, other)
    doc, gen = project.read(file)
    assert (
        set(doc) == {"project_id", "figures", "scripts"} and gen != state["generation"]
    )
    assert len(doc["figures"]) == 1 and doc["figures"][0]["revision"] == 1


def test_replacing_data_checks_plan_and_recomputes_bounds(tmp_path):
    src = table(tmp_path, "x,y\n1,2\n3,4")
    file = tmp_path / "study.sciplot"
    made = service.create(
        {
            "source": src,
            "project_file": file,
            "rule_id": "rheology_frequency_sweep",
            "x_quantity": "omega",
            "y_quantity": "g1",
        }
    )
    original = file.read_bytes()
    table(tmp_path, "x,y\n20,12\n9000,44")
    request = {"mode": "plan", "plot_id": made["plot_id"], "prepared": {"source": src}}
    proposed = service.intent(file, request)
    assert proposed["after"]["axes"][0]["scale"]["domain"][1] > 9000
    table(tmp_path, "x,y\n20,12\n9000,45")
    with pytest.raises(project.Conflict):
        service.intent(file, proposed["apply_request"])
    assert original == file.read_bytes()
    done = service.intent(file, service.intent(file, request)["apply_request"])
    assert made["scientific_hash"] != done["scientific_hash"]
    assert math.isclose(
        service.inspect(file, full=True)["datasets"]["source:0"]["columns"]["y"][
            "values"
        ][1],
        45,
    )


def test_time_axis_keeps_marker_clear_of_border(tmp_path):
    fig = compile_table(tmp_path, "rheology_time_sweep", "time,gstar\n0,10\n1,20\n2,40")
    left, right = fig["spec"]["scales"][0]["domain"]
    assert left < 0 and right > 2


def test_ambiguous_column_never_falls_back_to_another_channel(tmp_path):
    with pytest.raises(ValueError):
        compile_table(
            tmp_path,
            "rheology_frequency_sweep",
            "omega,g1,g1,Y\n.1,1,2,3\n.2,2,3,4",
            x="omega",
            y="g1",
        )


def test_dense_scatter_keeps_size_without_dropping_observations(tmp_path):
    rows = "\n".join(f"{n + 1},{10 + 0.3 * n}" for n in range(151))
    fig = compile_table(tmp_path, "van_gurp_palmen", "modulus,phase\n" + rows, marks="point")
    (mark,) = fig["spec"]["views"][0]["layers"][0]["marks"]
    assert mark["type"] == "point" and mark["style"]["marker_thin_factor"] == 1
    style = compile_plot(fig)["views"][0]["layers"][0]["marks"][0]["style"]
    assert 2*style["marker_size_pt"] + style["marker_line_width_pt"] == pytest.approx(4)
    assert len(fig["datasets"]["source:0"]["columns"]["y"]["values"]) == 151


@pytest.mark.parametrize("manual", [True, False])
def test_replacing_field_preserves_units_and_manual_colors(tmp_path, manual):
    src = table(tmp_path, "x,y,Power\n0,0,1\n0,1,2\n1,0,3\n1,1,4")
    file = tmp_path / "map.sciplot"
    opts = {"x": "x", "y": "y", "z": "Power", "z_unit": "W", "source": src}
    made = service.create(
        {
            "project_file": file,
            "rule_id": "heatmap",
            **opts,
            **({"color_range": [0, 70]} if manual else {}),
        }
    )
    table(tmp_path, "x,y,Power\n0,0,10\n0,1,20\n1,0,30\n1,1,40")
    before = file.read_bytes()
    req = {"mode": "plan", "plot_id": made["plot_id"]}
    with pytest.raises(ValueError):
        service.intent(file, {**req, "prepared": {**opts, "z_unit": "kW"}})
    assert file.read_bytes() == before
    apply = service.intent(file, {**req, "prepared": opts})["apply_request"]
    after = service.intent(file, apply)
    (mark,) = after["series"][0]["marks"]
    assert mark["color_range"] == ([0, 70] if manual else [10, 40])
