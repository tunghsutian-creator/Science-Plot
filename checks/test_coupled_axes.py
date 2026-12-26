"""Physical axis values must survive binding, native reload and SVG export."""

from math import pi
from xml.etree import ElementTree as ET

import pytest

from sciplot_core.current import figure, publication
from sciplot_core.study import source_data
from test_view_graph import make, render


def panel(root, heading="1000/T (K⁻¹)", limits=(2, 4), **options):
    path = root / "curve.csv"
    lo, hi = limits
    path.write_text(f"{heading},Signal (V)\n{lo},2\n{(hi + lo) / 2},4\n{hi},3\n")
    return dict(
        name="Fig1a",
        rule_id="ordinary_xy",
        source=str(path),
        x=0,
        y=1,
        panel_size="120x55",
        limits=dict(x=list(limits)),
        **options,
    )


@pytest.mark.parametrize(
    "heading,limits,transform,forward",
    [
        ("1000/T (K⁻¹)", (2, 4), "arrhenius_celsius", lambda x: 1000 / x - 273.15),
        ("1/T (K⁻¹)", (0.002, 0.004), "arrhenius_kelvin", lambda x: 1 / x),
        ("q (nm⁻¹)", (1, 5), "scattering_d_spacing", lambda x: 2 * pi / x),
        ("q (Å⁻¹)", (1, 5), "scattering_d_spacing", lambda x: 2 * pi / x),
        ("Wavelength (nm)", (350, 800), "photon_energy_ev", lambda x: 1239.84193 / x),
        ("Wavenumber (cm⁻¹)", (500, 4000), "wavenumber_wavelength_um", lambda x: 10000 / x),
        ("Time (s)", (1, 10), "affine", lambda x: -2 * x + 10),
    ],
)
def test_coupled_axis_native(tmp_path, heading, limits, transform, forward):
    config = dict(transform=transform)
    if transform == "affine":
        config.update(scale=-2, offset=10, label="Shift (s)")
    req = panel(tmp_path, heading, limits)
    _, base = make(req)
    _, fig = make(dict(req, coupled_x=config))
    assert list(source_data.rows(base)) == list(source_data.rows(fig))
    assert figure.compile_plot(base)["layout"]["panels"][0]["plot_mm"][1] == 5.5
    ir = figure.compile_plot(fig)
    frame = ir["layout"]["panels"][0]["plot_mm"]
    assert frame[1] > 5.5
    bound = fig["declaration"]["views"][0]["axes"]
    assert set(bound) == {"x", "y", "top"}
    assert bound["top"]["scale_id"] == bound["x"]["scale_id"]
    axis = ir["views"][0]["axes"][-1]
    assert axis["id"] == "axis:main:top"
    assert 3 <= len(axis["ticks"]) <= 6
    assert bool(axis["minor_ticks"]) == (transform == "affine")
    for x, label in zip(axis["ticks"], axis["tick_labels"], strict=True):
        assert float(label) == pytest.approx(forward(x), rel=1e-5, abs=1e-9)
    for a, b in zip(axis["ticks"], axis["ticks"][1:], strict=False):
        assert (b - a) * frame[2] / (limits[1] - limits[0]) >= 8 - 1e-7
    with publication.worker() as worker:
        native = tmp_path / "native"
        native.mkdir()
        audit = worker.paint(ir, native, False)["scientific_audit"]["coupled_axes"][0]
        assert audit["max_relative_error"] < 1e-4 and audit["ticks"] == len(axis["ticks"])
        report, svg, _ = render(fig, worker)
    assert report["scientific_audit"] == report["publication_qa"] == "passed"
    groups = ET.fromstring(svg).findall(".//*[@data-target='axis:main:top']")
    labels = ["".join(t.itertext()) for g in groups for t in g.findall(".//{*}text")]
    assert axis["label"] in labels
    assert set(axis["tick_labels"]) <= set(labels)


def test_top_adjust_physical_ticks(tmp_path, study_home):
    from test_workbench_3_0 import cli
    from test_adjust_ast import accept, adjust

    cli(tmp_path, "init")
    req = panel(
        tmp_path / "prepared",
        coupled_x=dict(transform="arrhenius_celsius", ticks=[25, 50, 100, 150]),
    )
    req["source"] = "prepared/curve.csv"
    fig = accept(tmp_path, cli(tmp_path, "propose", kind="create", figures=[req]))
    before = fig["declaration"]["views"][0]["axes"]
    assert before["top"]["tick_labels"] == ["150", "100", "50", "25"]
    fig = accept(
        tmp_path,
        adjust(
            tmp_path, ops=[dict(op="set", target="axis:main:top", set=dict(ticks=[0, 50, 100]))]
        ),
    )
    after = fig["declaration"]["views"][0]["axes"]
    assert after["x"] == before["x"]
    assert after["top"]["tick_labels"] == ["100", "50", "0"]


@pytest.mark.parametrize(
    "config,heading,limits",
    [
        (dict(transform="arrhenius_kelvin"), "Time (s)", (2, 4)),
        (dict(transform="photon_energy_ev"), "Wavelength (µm)", (2, 4)),
        (dict(transform="scattering_d_spacing"), "q (nm⁻¹)", (0, 4)),
        (dict(transform="affine", scale=0, offset=1, label="Shift"), "Time (s)", (2, 4)),
        (dict(transform="arrhenius_celsius", ticks=[-273.15]), "1000/T (K⁻¹)", (2, 4)),
    ],
)
def test_invalid_projection(tmp_path, config, heading, limits):
    with pytest.raises(ValueError, match="coupled_x"):
        make(panel(tmp_path, heading, limits, coupled_x=config))


def test_descending_ftir_keeps_all_top_labels(tmp_path):
    path = tmp_path / "ftir.csv"
    path.write_text(
        "Wavenumber (cm⁻¹),Transmittance (%)\n500,40\n1000,50\n1500,30\n2000,70\n4000,45\n"
    )
    _, fig = make(
        dict(
            rule_id="ftir_spectrum",
            source=str(path),
            x=0,
            y=1,
            panel_size="90x55",
            coupled_x=dict(transform="wavenumber_wavelength_um"),
        )
    )
    ir = figure.compile_plot(fig)
    assert ir["scales"][0]["direction"] == "descending"
    with publication.worker() as worker:
        assert render(fig, worker)[0]["publication_qa"] == "passed"


def test_break_preserves_coupled_ticks(tmp_path):
    req = panel(
        tmp_path,
        coupled_x=dict(transform="arrhenius_kelvin", ticks=[270, 300, 400, 450]),
        axis_break=dict(axis="x", range=[2.7, 3.2]),
    )
    _, fig = make(req)
    with publication.worker() as worker:
        report, svg, _ = render(fig, worker)
    assert report["scientific_audit"] == "passed"
    assert b"axis:main:top" in svg


def test_dual_y_guidance(tmp_path):
    with pytest.raises(ValueError, match="two stacked views"):
        make(panel(tmp_path, axis_layout=dict(y_right={})))
