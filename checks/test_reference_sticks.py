"""Public XRD workflow, physical stem geometry and measured display peak targets."""

from copy import deepcopy
from xml.etree import ElementTree as ET

from openpyxl import load_workbook
import pytest

from sciplot_core.current import figure, project, publication, samples
from sciplot_core.study import handle, source_data
from test_adjust_ast import accept, adjust
from test_view_graph import make, render
from test_workbench_3_0 import cli

pytestmark = pytest.mark.usefixtures("study_home")


def spectra(folder):
    (folder / "scan.csv").write_text(
        "2theta (°),Intensity (a.u.),B (a.u.)\n10,2,3\n19,3,3\n20,25,27\n20.5,4,4\n21,25,27\n23,3,3\n30,18,17\n40,2,3\n"
    )
    (folder / "card.csv").write_text(
        "2theta (°),Intensity (a.u.),hkl\n20,99,110\n21,50,200\n30,40,220\n"
    )
    return dict(
        name="Fig1a",
        panel_size="120x85",
        bindings=dict(
            A=dict(source=str(folder / "scan.csv"), x=0, y=1, sample_id="A", label="A"),
            B=dict(source=str(folder / "scan.csv"), x=0, y=2, sample_id="B", label="B"),
            Cu=dict(
                source=str(folder / "card.csv"),
                x=0,
                y=1,
                series_role="reference",
                label="PDF#04-0783 (Cu)",
            ),
        ),
        views=[
            dict(
                id="main",
                rule_id="xrd_pattern",
                bindings=["A", "B"],
                waterfall=dict(offset_fraction=0.8, labels="right"),
                reference_tracks=["Cu"],
                decorations=[
                    dict(
                        id="p110",
                        type="peak_callout",
                        x=20,
                        text="(110)",
                        target_layer="B",
                        guide="tick",
                        offset_mm=[0, 3.5],
                    ),
                    dict(
                        id="p200",
                        type="peak_callout",
                        x=21,
                        text="(200)",
                        target_layer="B",
                        guide="drop_dashed",
                    ),
                    dict(
                        id="p220",
                        type="peak_callout",
                        x=30,
                        text="(220)",
                        target_layer="B",
                        guide="arrow",
                    ),
                ],
            )
        ],
    )


def test_reference_track_roundtrip(tmp_path):
    cli(tmp_path, "init")
    req = spectra(tmp_path / "prepared")
    for binding in req["bindings"].values():
        binding["source"] = str(binding["source"]).split(str(tmp_path) + "/")[-1]
    entry = cli(tmp_path, "propose", kind="create", figures=[req])
    fig = accept(tmp_path, entry)
    ir = figure.compile_plot(fig)
    main, track = ir["views"]
    assert ir["layout"]["gap_y_mm"] == 0
    a, b = [p["plot_mm"] for p in ir["layout"]["panels"]]
    assert a[0] == b[0] and a[2] == b[2] and b[3] < a[3] / 2
    assert main["axes"][0]["scale_id"] == track["axes"][0]["scale_id"]
    assert not track["axes"][1]["tick_labels_visible"]
    layer = track["layers"][0]
    assert layer["marks"][0]["type"] == "stick"
    assert {s["sample_id"] for s in samples.panel_entries(fig)} == {"A", "B"}
    ledger = handle(tmp_path, dict(op="manuscript_ledger"))
    assert "PDF#04" not in str(ledger["quantitative_facts"]) + str(ledger["sample_dictionary"])
    out = tmp_path / "Source Data.xlsx"
    source_data.write(out, source_data.sheets({"Fig1a": fig}, {"Fig1a": "Fig 1a"}))
    book = load_workbook(out, read_only=True)
    cells = [v for sheet in book for row in sheet.values for v in row]
    book.close()
    assert 99 not in cells and "PDF#04" not in str(cells) and 27 in cells
    with publication.worker() as worker:
        report, svg, _ = render(fig, worker)
    assert report["scientific_audit"] == report["publication_qa"] == "passed"
    root = ET.fromstring(svg)
    assert "PDF#04-0783 (Cu)" in "".join(root.itertext())
    for k in ("p110", "p200", "p220"):
        assert root.findall(f".//*[@data-target='decoration:main:{k}']")
    callouts = main["peak_callouts"]
    assert callouts["p110"]["anchor"][1] == pytest.approx(47)
    assert abs(callouts["p110"]["label_mm"][1] - callouts["p200"]["label_mm"][1]) > 2
    pin = dict(x=0.4, y=0.25, text="Move peak", target="decoration:main:p110")
    handle(tmp_path, dict(op="context", selected_panel="Fig1a", add_pin=pin))
    changed = accept(
        tmp_path,
        adjust(
            tmp_path,
            ops=[
                dict(target=pin["target"], set=dict(offset_mm=[-2, 4])),
                dict(target=layer["id"], set={"line.width_pt": 0.9, "line.color": "#765234"}),
            ],
        ),
    )
    new = figure.compile_plot(changed)["views"]
    assert new[0]["peak_callouts"]["p110"]["label_mm"] != callouts["p110"]["label_mm"]
    assert new[1]["layers"][0]["marks"][0]["style"]["line_width_pt"] == 0.9
    assert changed["datasets"] == fig["datasets"]


@pytest.mark.parametrize("field", ["reference_tracks", "reference_sticks"])
def test_reference_shorthand(tmp_path, field):
    spectra(tmp_path)
    req = dict(
        name="XRD",
        rule_id="xrd_pattern",
        source=str(tmp_path / "scan.csv"),
        x=0,
        y=1,
        panel_size="90x55",
    )
    _, base = make(req)
    req[field] = [dict(source=str(tmp_path / "card.csv"), x=0, y=1, label="Cu")]
    _, fig = make(req)
    assert list(source_data.rows(fig)) == list(source_data.rows(base))
    with publication.worker() as worker:
        _, svg, _ = render(fig, worker)
    assert b"stick" in svg


def test_independent_stems(tmp_path):
    from sciplot_core.plot_backends.figure_marks import mark_nodes

    req = spectra(tmp_path)
    for key, raw in req["bindings"].items():
        if key != "B":
            raw.pop("x")
            raw.pop("y")
    req["bindings"].pop("B")
    req["views"] = [
        dict(
            id="main",
            layers=[
                dict(binding_id="A", mappings=dict(x=0, y=1), marks=["line"]),
                dict(
                    binding_id="Cu", mappings=dict(x=0, y=1), marks=[dict(type="stick", base=1.5)]
                ),
            ],
        )
    ]
    _, fig = make(req)
    ir = figure.compile_plot(fig)
    view = ir["views"][0]
    layer = view["layers"][1]
    mark = layer["marks"][0]
    nodes = mark_nodes(ir, view, layer, mark)
    assert len(nodes) == 3
    for node, x, y in zip(nodes, [20, 21, 30], [99, 50, 40], strict=True):
        s = node["settings"]
        assert node["type"] == "line" and s["xPos"] == s["xPos2"] == [x]
        assert s["yPos"] == [1.5] and s["yPos2"] == [y]
    with publication.worker() as worker:
        assert render(fig, worker)[0]["scientific_audit"] == "passed"


def test_peak_rejects_missing_and_colliding_targets(tmp_path):
    req = spectra(tmp_path)
    missing = deepcopy(req)
    missing["views"][0]["decorations"][0]["target_layer"] = "unknown"
    with pytest.raises(ValueError, match="unknown"):
        make(missing)
    req["views"][0]["decorations"][0]["offset_mm"] = [0, 0]
    with pytest.raises(ValueError, match="p110"):
        _, fig = make(req)
        with publication.worker() as worker:
            render(fig, worker)


def test_interpolated_waterfall_and_native_tiers(tmp_path):
    req = spectra(tmp_path)
    peaks = req["views"][0]["decorations"]
    peaks[1]["guide"] = "tick"
    peaks[2]["x"] = 26.5
    _, fig = make(req)
    ir = figure.compile_plot(fig)
    sealed = ir["views"][0]["peak_callouts"]
    assert sealed["p220"]["anchor"] == [26.5, 30.0]
    assert sealed["p200"]["label_mm"][1] < sealed["p110"]["label_mm"][1] - 3
    with publication.worker() as worker:
        qa = worker.paint(ir, tmp_path, False)["publication_qa"]
    assert qa["dpi"] == 720 and qa["status"] == "passed"
    pairs = qa["measurement"]["spectral_clearance"]
    assert all(p["gap_mm"] >= p["threshold_mm"] for p in pairs)
    assert any("p110" in p["semantic_id"] and "p200" in p["other_id"] for p in pairs)
    assert any("Cu" in p["semantic_id"] for p in pairs)


def test_native_collision_identifies_both_objects(tmp_path):
    req = spectra(tmp_path)
    req["views"][0]["decorations"] = [
        dict(
            id="near",
            type="peak_callout",
            text="(110)",
            x=20,
            guide="tick",
            offset_mm=[0, 1],
            target_layer="B",
        )
    ]
    with pytest.raises(ValueError, match=r"near.*B|B.*near"):
        _, fig = make(req)
        with publication.worker() as worker:
            render(fig, worker)


@pytest.mark.parametrize(
    ("rule", "x", "y"),
    [
        ("ftir_spectrum", "Wavenumber (cm^-1)", "Transmittance (%)"),
        ("raman_spectrum", "Raman shift (cm^-1)", "Intensity (a.u.)"),
        ("xps_spectrum", "Binding energy (eV)", "Intensity (a.u.)"),
    ],
)
def test_independent_reference_intensity(tmp_path, rule, x, y):
    (tmp_path / "scan.csv").write_text(f"{x},{y}\n100,3\n200,6\n300,9\n400,5\n")
    (tmp_path / "card.csv").write_text(f"{x},Intensity (a.u.)\n200,100\n300,50\n")
    request = dict(
        name="Test",
        rule_id=rule,
        source=str(tmp_path / "scan.csv"),
        x=0,
        y=1,
        panel_size="90x55",
        reference_tracks=[dict(source=str(tmp_path / "card.csv"), x=0, y=1, label="A")],
    )
    _, fig = make(request)
    with publication.worker() as worker:
        assert render(fig, worker)[0]["publication_qa"] == "passed"


def test_card_cannot_reclassify_measurements(tmp_path):
    req = spectra(tmp_path)
    req["views"][0]["reference_tracks"] = ["A", "Cu"]
    with pytest.raises(ValueError, match="reference binding"):
        make(req)


def test_dashed_guides_in_dense_spectra(tmp_path):
    req = spectra(tmp_path)
    for item in req["views"][0]["decorations"]:
        item["guide"] = "drop_dashed"
    _, fig = make(req)
    with publication.worker() as worker:
        assert render(fig, worker)[0]["publication_qa"] == "passed"


def test_spectral_layer_marks(tmp_path):
    req = spectra(tmp_path)
    req["bindings"].pop("B")
    req["views"] = [
        dict(
            id="main",
            rule_id="xrd_pattern",
            layers=[
                dict(binding_id="A", marks=["line"]),
                dict(binding_id="Cu", marks=[dict(type="stick", base=0.5)]),
            ],
        )
    ]
    _, fig = make(req)
    layers = figure.compile_plot(fig)["views"][0]["layers"]
    assert [layer["marks"][0]["type"] for layer in layers] == ["line", "stick"]
    assert layers[1]["marks"][0]["base"] == 0.5
    with publication.worker() as worker:
        assert render(fig, worker)[0]["scientific_audit"] == "passed"


@pytest.mark.parametrize("kind", ["line", "point", "stick"])
def test_general_reference_follows_requested_mark(tmp_path, kind):
    from test_adjust_ast import request

    handle(tmp_path, dict(op="init"))
    req, _, _ = request(tmp_path)
    req.pop("shared_legend")
    before = accept(tmp_path, handle(tmp_path, dict(op="propose", kind="create", figures=[req])))
    ops = [
        dict(
            op="add_binding",
            id="drift",
            binding=dict(
                source="prepared/sensor.csv",
                x=0,
                y=1,
                series_role="reference",
                label="Drift standard",
            ),
        ),
        dict(
            op="add_layer",
            target="view:main",
            layer=dict(id="standard", binding_id="drift", marks=kind),
        ),
    ]
    plan = handle(
        tmp_path, dict(op="preflight", kind="adjust", panel="Fig1a", measure=True, ops=ops)
    )
    assert plan["status"] == "ready"
    after = accept(tmp_path, adjust(tmp_path, ops=ops))
    layers = after["declaration"]["views"][0]["layers"]
    assert layers[:-1] == before["declaration"]["views"][0]["layers"]
    assert [m["type"] for m in layers[-1]["marks"]] == [kind]
    assert after["datasets"]["drift"]["columns"]["y"]["values"] == [1, 4, 3, 6, 5]
    assert {s["sample_id"] for s in samples.panel_entries(after)} == {"A", "B"}


def test_general_view_accepts_explicit_reference_trace(tmp_path):
    (tmp_path / "ramp.csv").write_text("Time (s),Pressure (Pa)\n0,18\n2,20\n4,17\n")
    req = dict(
        name="Ramp",
        panel_size="90x55",
        bindings=dict(
            standard=dict(
                source=str(tmp_path / "ramp.csv"),
                x=0,
                y=1,
                series_role="reference",
                label="Standard",
            )
        ),
        views=[
            dict(
                id="main",
                rule_id="ordinary_xy",
                layers=[dict(binding_id="standard", marks=["line"])],
            )
        ],
    )
    fig = figure.build(req, project.new(), {})
    [layer] = figure.compile_plot(fig)["views"][0]["layers"]
    assert layer["marks"][0]["type"] == "line"
