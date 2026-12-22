"""Cross the authoring, document, native rendering and manuscript boundaries."""

from contextlib import closing
from copy import deepcopy
import csv
import json
import os
from pathlib import Path
import subprocess
import sys

from openpyxl import Workbook
import pymupdf
import pytest

from sciplot_core.current import linked, manuscript, project, service
from sciplot_core.current.dialogue import handle
from sciplot_core.current.figure import build, compile_plot, fit, token
from sciplot_core.current.session import Session
from sciplot_core.plot_backends.managed import Renderer, RenderError
from sciplot_core.plot_backends.scientific_labels import native_label
from sciplot_core.plot_grammar.domain_values import linear_ticks, numeric_axis
from sciplot_core.rendering_contract.quantities import header
from sciplot_core.rendering_contract.registry import require_binding

SAMPLES = {"A": dict(marker="square", color="#3573ac")}
MM = 25.4 / 72


def table(root, name, text):
    source = root / f"{name}.csv"
    source.write_text(text, encoding="utf-8")
    return str(source)


def tensile(root, **options):
    path = table(root, "run", "Strain (%),Tensile stress (MPa)\n0,1\n1,4\n2,6\n")
    return dict(rule_id="tensile_curve", source=path, x=0, y=1, **options)


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_ragged_paired_lineage_and_interior_gap(tmp_path, suffix):
    path = tmp_path / ("pairs" + suffix)
    lengths = [15, 80, 240]
    rows = [["Strain", "Stress"] * 3, ["%", "MPa"] * 3, list("AABBCC")]
    for i in range(max(lengths)):
        rows.append([v for n in lengths for v in ((i, i + 1) if i < n else (None, " "))])

    def write():
        if suffix == ".csv":
            with path.open("w", newline="") as stream:
                csv.writer(stream).writerows(rows)
        else:
            book = Workbook()
            for row in rows:
                book.active.append(row)
            book.save(path)
            book.close()

    write()
    profiles = {
        k: dict(marker="circle", color=c)
        for k, c in zip("ABC", ("#123456", "#345678", "#56789a"), strict=True)
    }
    req = dict(
        paper=dict(samples=profiles, tables=dict(t=str(path))),
        rule_id="tensile_curve",
        samples=list("ABC"),
        table="t",
    )
    target = tmp_path / "work.sciplot"
    service.create(dict(req, project_file=target))
    result = service.inspect(target, full=True)
    assert [item["n"] for item in result["series"]] == lengths
    for i, n in enumerate(lengths):
        (source,) = result["datasets"][f"source:{i}"]["provenance"]["sources"]
        assert source["table_selection"]["data_end_row"] == n + 3
        assert source["rows"] == list(range(3, n + 3))
    rows[9][1] = None
    write()
    with pytest.raises(ValueError, match="finite measurement at row 10"):
        service.create(dict(req, project_file=tmp_path / "broken.sciplot"))


def test_paper_time_units_and_custom_raman(tmp_path):
    tables, figures = {}, []
    for letter, name, text in [
        (
            "a",
            "rheology_stress_relaxation",
            "Time (s),Normalized stress (1)\n1,1\n10,0.8\n100,0.6",
        ),
        ("b", "swelling_curve", "Time / h,Swelling ratio (1)\n1,2\n2,4\n3,4.5"),
        (
            "c",
            "steady_shear_viscosity",
            "Shear rate (1/s),Viscosity (Pa s)\n0.1,300\n1,165\n10,58",
        ),
        (
            "d",
            "ordinary_xy",
            "Raman shift (cm⁻¹),Intensity (a.u.)\n100,3\n200,6\n300,4",
        ),
    ]:
        rows = text.splitlines()
        data = "Sample," + rows[0] + "\n" + "".join("A," + r + "\n" for r in rows[1:])
        tables[letter] = dict(source=table(tmp_path, name, data), samples=["A"], layout="records")
        figures.append(dict(rule_id=name, name="Fig1" + letter, table=letter))
    path = tmp_path / "Paper.sciplot"
    paper = dict(samples=SAMPLES, tables=tables, units={"swelling_curve.time": "h"})
    service.create(dict(project_file=path, paper=paper, figures=figures))
    doc, generation = project.read(path)
    assert len(linked.preflight(doc)["linked_plots"]) == 4
    assert [f["spec"]["scales"][0]["unit"] for f in doc["figures"]] == [
        "s",
        "h",
        "s⁻¹",
        "cm⁻¹",
    ]
    output = tmp_path / "submission"
    saved = manuscript.run(path, output_dir=output, expected_generation=generation)
    assert (
        manuscript.run(path, verify=output, manifest_sha256=saved["manifest_sha256"])["verified"]
        == 4
    )
    doc["paper"]["units"] = {"time": "s"}
    with pytest.raises(ValueError, match="requires"):
        linked.preflight(doc)
    doc["paper"]["units"] = {"swelling_curve.time": "min"}
    with pytest.raises(ValueError, match="requires"):
        linked.preflight(doc)
    tables["e"] = dict(
        source=table(tmp_path, "other", "Sample,Time (d),Swelling ratio (1)\nA,1,3\nA,2,7\n"),
        layout="records",
        samples=["A"],
    )
    figures.append(dict(name="Fig1e", rule_id="swelling_curve", table="e"))
    with pytest.raises(ValueError, match="swelling_curve.time"):
        service.create(
            dict(
                project_file=tmp_path / "bad.sciplot",
                paper=dict(samples=SAMPLES, tables=tables),
                figures=figures,
            )
        )


@pytest.mark.parametrize("legend", [False, True])
def test_stack_uses_clear_right_side_or_legend(tmp_path, legend):
    raw = "Wavenumber,A,B\n"
    for i in range(110):
        peak = 5 if i % 4 == 0 and i < 22 else 0
        raw += f"{4000 - 30 * i},{1 + peak},{2 + peak}\n"
    req = dict(
        rule_id="ftir_spectrum",
        source=table(tmp_path, "spectra", raw),
        series=[dict(y=k, label=k) for k in "AB"],
        x=0,
        y_quantity="absorbance",
        panel_size="60x110",
        legend=legend,
    )
    fig = build(req, project.new(), {})
    ir = compile_plot(fig)
    assert ir["layout"]["panels"][0]["plot_mm"][2:] == pytest.approx([41.5, 93.5])
    assert ir["guides"][0]["visible"] is legend
    if legend:
        assert not ir["annotations"] and len(ir["guides"][0]["entries"]) == 2
    else:
        assert [item["style"]["align_h"] for item in ir["annotations"]] == [
            "right",
            "right",
        ]
    with Renderer() as renderer:
        result = renderer.paint(ir, tmp_path, False)
    assert result["publication_qa"]["status"] == "passed"


def test_in_place_exact_panel_size_and_guarded_edit(tmp_path):
    path = tmp_path / "work.sciplot"
    service.create(dict(tensile(tmp_path, panel_size="60x55", name="Fig1a"), project_file=path))
    ref = handle(path, dict(op="open", panel="Fig1a"))["ref"]
    edit = dict(op="adjust", ref=ref, edits={"panel.size": "120x55"})
    saved = handle(path, edit)
    assert saved["project"] == str(path) and saved["ref"] != ref
    fig = project.read(path)[0]["figures"][0]
    assert fig["min_width"] == fig["fixed_width_mm"] == 120
    assert compile_plot(fig)["layout"]["width_mm"] == 120
    assert Path(saved["pdf"]) == tmp_path / "figures/work/Fig1a.pdf"
    with pymupdf.open(saved["pdf"]) as pdf:
        assert [pdf[0].rect.width * MM, pdf[0].rect.height * MM] == pytest.approx(
            [120, 55], abs=0.0001
        )
    with pytest.raises(project.Conflict):
        handle(path, edit)
    for size in ("45x55", "90x55", "120x90", "60x111", 120):
        with pytest.raises(ValueError):
            service.edit_target(fig, dict(target_id="view:main", property="panel.size", value=size))


def test_band_and_reference_are_presentation_only(tmp_path):
    raw = "Temperature (°C),Heat flow (W/g),low,high\n" + "".join(
        f"{110 + i},{i + 1},{i},{i + 2}\n" for i in range(20)
    )
    req = dict(source=table(tmp_path, "dsc", raw), rule_id="dsc_curve", x=0, y=1, low=2, high=3)
    fig = build(req, project.new(), {})
    before = token(fig)

    def change(target, prop, value):
        service.edit_target(fig, dict(target_id=target, property=prop, value=value))
        fit(fig)

    change("layer:response:0", "style.line.color", "#267db9")
    change(
        "view:main",
        "reference_lines",
        [dict(axis="x", value=124.6), dict(axis="y", value=4)],
    )
    ir = compile_plot(fig)
    layer, vertical, horizontal = ir["views"][0]["layers"]
    assert [m["type"] for m in layer["marks"]] == ["band", "line"]
    assert (
        layer["marks"][0]["style"].items()
        >= dict(fill_color="#267db9", fill_opacity=0.2, border_width_pt=0.0).items()
    )
    assert vertical["role"] == horizontal["role"] == "guide"
    assert len(fig["sources"]) == len(fig["datasets"]) == 1
    assert token(fig)["scientific_hash"] == before["scientific_hash"]
    assert token(fig)["presentation_hash"] != before["presentation_hash"]
    with Renderer() as renderer:
        receipt = renderer.paint(ir, tmp_path, False)
    with pymupdf.open(receipt["pdf"]) as pdf:
        shapes = pdf[0].get_drawings()
        assert any(d["fill_opacity"] == pytest.approx(0.20) for d in shapes)
        left, top, width, height = ir["layout"]["panels"][0]["plot_mm"]
        low, high = ir["scales"][0]["domain"]
        x = left + (124.6 - low) / (high - low) * width
        assert any(
            d["dashes"]
            and d["dashes"] != "[] 0"
            and [v * MM for v in d["rect"]] == pytest.approx([x, top, x, top + height], abs=0.001)
            for d in shapes
        )
    change("layer:response:0", "style.band.color", "#ce7020")
    change("layer:response:0", "style.line.color", "#343434")
    assert (
        compile_plot(fig)["views"][0]["layers"][0]["marks"][0]["style"]["fill_color"] == "#ce7020"
    )
    change("view:main", "reference_lines", [])
    assert token(fig)["scientific_hash"] == before["scientific_hash"]
    forced = build(dict(req, interval_style="errorbar"), project.new(), {})
    assert forced["spec"]["views"][0]["layers"][0]["marks"][-1]["type"] == "errorbar"


def test_stream_sibling_handles_and_no_new_projects(tmp_path):
    path = tmp_path / "Paper.sciplot"
    service.create(
        dict(
            project_file=path,
            figures=[tensile(tmp_path, name=n) for n in ("Fig1a", "Fig1b")],
        )
    )
    with subprocess.Popen(
        [
            sys.executable,
            "-m",
            "sciplot_core.cli",
            "ai",
            str(path),
            "--stream",
            "--json",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:

        def send(**req):
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            result = json.loads(proc.stdout.readline())
            assert result["ok"], result
            return result

        try:
            a, b = [send(op="open", panel=n)["ref"] for n in ("Fig1a", "Fig1b")]
            send(op="adjust", ref=a, edits={"s1.width": 0.82})
            send(op="adjust", ref=b, edits={"s1.width": 1.05})
            assert send(op="get", ref=a, fields=["s1.width"])["fields"]["s1.width"] == 0.82
        finally:
            proc.stdin.close()
            proc.wait(timeout=15)
    state = service.inspect(path)
    assert [f["series"][0]["marks"][0]["style"]["line_width_pt"] for f in state["figures"]] == [
        0.82,
        1.05,
    ]
    assert {f.name for f in tmp_path.iterdir()} == {
        "run.csv",
        "Paper.sciplot",
        "figures",
    }
    assert {f.name for f in (tmp_path / "figures").iterdir()} == {path.stem}
    assert {f.name for f in (tmp_path / "figures" / path.stem).iterdir()} == {
        "Fig1a.pdf",
        "Fig1b.pdf",
    }


def test_tick_endpoints():
    assert linear_ticks([0.0, 0.3])[-1] == 0.3
    assert linear_ticks([-0.3, 0.0])[0] == -0.3
    assert str(linear_ticks([-0.3, 0.0])[-1]) == "0.0"
    _, ticks = numeric_axis([100, 1000], dimension="x", transform="log", minimum=10, maximum=100000)
    assert ticks == [10, 100, 1000, 10000, 100000]


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("2θ (°)", r"2\italic{θ} (°)"),
        ("ΔH (J g⁻¹)", r"Δ\italic{H} (J g^{−1})"),
        ("X-ray intensity (a.u.)", "X-ray intensity (a.u.)"),
        ("G′(ω) (Pa)", r"\italic{G}′(\italic{ω}) (Pa)"),
        ("tan δ", r"tan \italic{δ}"),
    ],
)
def test_scientific_symbols(label, expected):
    assert native_label(label) == expected


def test_stream_draw_then_commit_and_copy_keep_both_siblings(tmp_path):
    with closing(Session("-")) as stream:
        created = stream.request(
            dict(
                op="draw",
                figures=[tensile(tmp_path, name=n) for n in ("A", "B")],
                out=str(tmp_path / "initial"),
            )
        )
        a, b = [f["ref"] for f in created["figures"]]
        assert stream.request({"op": "open"})["panels"] == ["A", "B"]
        picked = stream.request(
            dict(
                op="try",
                ref=a,
                variants={"one": {"s1.width": 1.04}},
                out=str(tmp_path / "trial"),
            )
        )
        chosen = stream.request(dict(op="commit", proof=picked["proof"], pick="one"))
        assert (tmp_path / "trial/one.pdf").read_bytes() == Path(chosen["pdf"]).read_bytes()
        stream.request(
            dict(
                op="adjust",
                ref=b,
                edits={"s1.width": 0.7},
                out=str(tmp_path / "branch"),
            )
        )
        with pytest.raises(project.Conflict):
            stream.request(dict(op="open", ref=b, panel="A"))
        final = stream.request(dict(op="adjust", ref=a, edits={"panel.size": "120x55"}))
        assert (
            stream.current_project_path
            == tmp_path / "branch/Paper.sciplot"
            == Path(final["project"])
        )
        assert stream.renderer.starts == 1
    assert stream.renderer.process is None
    figures = service.inspect(final["project"])["figures"]
    assert [f["series"][0]["marks"][0]["style"]["line_width_pt"] for f in figures] == [
        1.04,
        0.7,
    ]
    assert [f["width_mm"] for f in figures] == [120, 60]


def test_failed_project_cas_restores_audited_pdf(tmp_path, monkeypatch):
    path = tmp_path / "saved.sciplot"
    with closing(Session("-")) as stream:
        ref = stream.request(
            dict(
                op="create",
                project_file=str(path),
                figures=[tensile(tmp_path, name="A")],
            )
        )["ref"]
        assert stream.request(dict(op="open"))["panels"] == ["A"]
        first = stream.request(dict(op="adjust", ref=ref, edits={"s1.width": 1.07}))
        pdf = Path(first["pdf"])
        before = (path.read_bytes(), pdf.read_bytes())
        original = os.replace

        def fail_project(src, dest):
            if dest == path:
                raise OSError("simulated failed rename")
            return original(src, dest)

        monkeypatch.setattr(os, "replace", fail_project)
        with pytest.raises(OSError, match="failed rename"):
            stream.request(dict(op="adjust", ref=first["ref"], edits={"s1.width": 0.9}))
        assert (path.read_bytes(), pdf.read_bytes()) == before


def test_native_cache_verifies_seal_and_isolates_receipts(tmp_path):
    ir = compile_plot(build(tensile(tmp_path, line_width_pt=1.003), project.new(), {}))
    with Renderer() as renderer:

        def render(name, drawing, **opts):
            dest = tmp_path / name
            dest.mkdir()
            return renderer.paint(drawing, dest, False, **opts)

        first = render("one", ir)
        first["scientific_audit"]["status"] = "mutated"
        again = render("two", ir)
        assert renderer.cache_hits == 1
        assert again["scientific_audit"]["status"] == "passed"
        assert Path(again["pdf"]).parent == tmp_path / "two"
        assert Path(again["pdf"]).read_bytes() == Path(first["pdf"]).read_bytes()
        assert "watched" in render("three", ir, watch={"layer:response:0": [0]})["publication_qa"]
        assert renderer.cache_hits == 1
        forged = deepcopy(ir)
        forged["datasets"]["source:0"]["columns"]["y"]["values"][0] = 999.0
        with pytest.raises(RenderError, match="hash"):
            render("stale", forged)


def test_custom_linked_fit_colour_hollow_point_and_shared_axes(tmp_path):
    tables = {
        k: dict(
            source=table(tmp_path, k, "Sample,Potential / V,Current / mA\nA,0,1\nA,1,2\nA,2,4\n"),
            layout="records",
            samples=["A"],
        )
        for k in ("values", "model")
    }
    groups = [dict(table="values"), dict(table="model", series_role="fit")]
    path = tmp_path / "custom.sciplot"
    request = dict(
        project_file=path,
        paper=dict(samples=SAMPLES, tables=tables),
        rule_id="performance_comparison",
        name="Fig1",
        groups=groups,
    )
    service.create(request)
    fig = project.read(path)[0]["figures"][0]
    service.edit_target(
        fig,
        dict(
            target_id="layer:response:0",
            property="style.point.fill_color",
            value="#ffffff",
        ),
    )
    fit(fig)
    a, b = compile_plot(fig)["views"][0]["layers"]
    assert a["marks"][0]["style"]["marker_fill_color"] == "#ffffff"
    assert (
        a["marks"][0]["style"]["marker_color"] == b["marks"][0]["style"]["line_color"] == "#3573ac"
    )
    assert [m["type"] for m in b["marks"]] == ["line"]
    assert (a["role"], b["role"]) == ("measurement", "fit")
    with Renderer() as renderer:
        report = renderer.paint(compile_plot(fig), tmp_path, False)
    assert report["scientific_audit"]["status"] == report["publication_qa"]["status"] == "passed"
    assert header("Potential / V") == ("Potential", "V")
    assert header("Time / min") == ("Time", "min")
    assert header("PC/ABS") == ("PC/ABS", None)
    assert header("Stress (N/mm2)") == ("Stress", "N/mm2")
    with pytest.raises(ValueError, match="distinct"):
        service.create(
            dict(
                request,
                project_file=tmp_path / "bad.sciplot",
                groups=[dict(table=k) for k in tables],
            )
        )


def test_legacy_binding_and_reduced_frequency_runs(tmp_path):
    old = {
        "contract_id": "sciplot-house-style-v2",
        "content_hash": "3e8dc83b46fa84f6f836f18d6b6976770cb99592a2669f0b6fda37007686dfe9",
    }
    assert require_binding(old)["properties"]["band.fill_opacity"]["value"] == 1.0
    src = table(tmp_path, "tts", "Sample,reduced_frequency (rad/s),G′ (Pa)\nA,1,2\nA,10,3\n")
    path = tmp_path / "tts.sciplot"
    service.create(
        dict(
            project_file=path,
            rule_id="rheology_tts",
            table="t",
            y="g1",
            paper=dict(
                samples=SAMPLES,
                tables={"t": dict(source=src, layout="records", samples=["A"])},
            ),
        )
    )
    doc = project.read(path)[0]
    fig = doc["figures"][0]
    axis = fig["spec"]["views"][0]["axes"][0]
    axis.pop("label_runs")
    service.edit_target(fig, dict(target_id="axis:x", property="label", value="a_T ω (rad/s)"))
    assert axis["label_runs"][1] == dict(text="T", italic=True, subscript=True)
    linked.preflight(doc)


def test_linked_custom_statistics_and_sample_map(tmp_path):
    samples = {**SAMPLES, "B": dict(color="#cb6523", marker="circle")}
    stats = table(
        tmp_path,
        "bars",
        "Sample,Statistic,Power\n"
        "A,mean,1\nA,sd,1\nA,value,0\nA,value,1\nA,value,2\n"
        "B,mean,2\nB,sd,1\nB,value,1\nB,value,2\nB,value,3\n",
    )
    grid = table(
        tmp_path,
        "map",
        "Sample,Temperature / K,Output / W\nA,200,8\nA,300,9\nB,200,10\nB,300,13\n",
    )
    tables = {
        k: dict(source=v, layout="records", samples=["A", "B"])
        for k, v in {"bar": stats, "map": grid}.items()
    }
    figures = [
        dict(
            rule_id="categorical",
            table="bar",
            name="Fig1a",
            y_label="Power",
            y_unit="W",
            interval_style="band",
        ),
        dict(
            rule_id="heatmap",
            table="map",
            name="Fig1b",
            reference_lines=[dict(axis="x", value=250)],
        ),
    ]
    path = tmp_path / "paper.sciplot"
    req = dict(project_file=path, figures=figures, paper=dict(samples=samples, tables=tables))
    service.create(req)
    doc, gen = project.read(path)
    bar, heat = doc["figures"]
    for src, layer in zip(bar["sources"], compile_plot(bar)["views"][0]["layers"], strict=True):
        key = src["sample_id"]
        assert src["statistics"][key]["unit"] == "W"
        assert [m["type"] for m in layer["marks"]] == ["bar", "errorbar"]
        # Single-condition surfaces use the publication tint. The paper
        # identity remains the original sample colour for other channels.
        assert layer["marks"][0]["style"]["fill_color"] == {"A": "#7ca4c9", "B": "#dd9b70"}[key]
        assert doc["paper"]["samples"][key]["color"] == samples[key]["color"]
    grid, guide = compile_plot(heat)["views"][0]["layers"]
    assert grid["marks"][0]["type"] == "scalar_grid"
    assert guide["role"] == "guide"
    assert heat["spec"]["views"][0]["axes"][1]["tick_labels"] == ["A", "B"]
    result = manuscript.run(path, output_dir=tmp_path / "submission", expected_generation=gen)
    verified = manuscript.run(
        path, verify=tmp_path / "submission", manifest_sha256=result["manifest_sha256"]
    )
    assert verified["verified"] == 2
    with pymupdf.open(tmp_path / "submission/figures/Fig1b.pdf") as pdf:
        # The measured cells are vector rectangles, only the scale is a raster.
        (bar_image,) = pdf[0].get_image_info()
        box = pymupdf.Rect(bar_image["bbox"])
        assert bar_image["width"] * 72 / box.width >= 300
        assert bar_image["height"] * 72 / box.height >= 300
    del figures[0]["y_unit"]
    with pytest.raises(ValueError, match="unit"):
        service.create(dict(req, project_file=tmp_path / "unbound.sciplot"))


@pytest.mark.parametrize("width", [60, 120, 180])
@pytest.mark.parametrize("height", [55, 110])
def test_exact_presets_and_native_page(tmp_path, width, height):
    size = f"{width}x{height}"
    fig = build(tensile(tmp_path, panel_size=size), project.new(), {})
    assert fig["fixed_width_mm"] == fig["min_width"] == width
    assert fig["height_mm"] == height
    with Renderer() as renderer:
        result = renderer.paint(compile_plot(fig), tmp_path, False)
    with pymupdf.open(result["pdf"]) as pdf:
        assert [pdf[0].rect.width * MM, pdf[0].rect.height * MM] == pytest.approx(
            [width, height], abs=0.0001
        )


def test_xrd_padding_dsc_orientation_and_auto_interval_threshold(tmp_path):
    xrd = table(
        tmp_path,
        "pattern",
        "Diffraction angle (°),Intensity (a.u.)\n10,2\n15,3\n20,2\n",
    )
    fig = build(dict(rule_id="xrd_pattern", source=xrd, x_padding=[0.1, 0.2]), project.new(), {})
    assert fig["spec"]["scales"][0]["domain"] == pytest.approx([9, 22])
    raw = "Temperature (°C),Offset heat flow (W/g),low,high\n" + "".join(
        f"{i},{i + 1},{i},{i + 2}\n" for i in range(19)
    )
    req = dict(
        rule_id="dsc_offset_curve",
        source=table(tmp_path, "dsc", raw),
        x=0,
        y=1,
        low=2,
        high=3,
        endotherm="up",
    )
    for mode, expected in [("auto", ["line", "errorbar"]), ("band", ["band", "line"])]:
        fig = build(dict(req, interval_style=mode), project.new(), {})
        view = fig["spec"]["views"][0]
        assert view["axes"][1]["label"].endswith("Endo ↑")
        assert [m["type"] for m in view["layers"][0]["marks"]] == expected


def test_previous_ticks_require_an_exact_sealed_projection(tmp_path):
    source = table(tmp_path, "old", "Strain,Tensile stress\n0,1\n.1,2\n.3,5\n")
    fig = build(
        dict(
            rule_id="tensile_curve", source=source, x_padding=[0.05, 0.05], y_padding=[0.05, 0.05]
        ),
        project.new(),
        {},
    )
    spec = fig["spec"]
    axis = spec["views"][0]["axes"][0]
    assert axis["ticks"][-1] == 0.3
    axis["ticks"] = [i * 0.05 for i in range(7)]
    with pytest.raises(ValueError, match="automatic ticks"):
        compile_plot(fig)
    spec["rendering_contract"]["content_hash"] = (
        "3e8dc83b46fa84f6f836f18d6b6976770cb99592a2669f0b6fda37007686dfe9"
    )
    old = deepcopy(fig)
    compile_plot(fig)
    assert old == fig
    axis["ticks"][2] = 0.11
    with pytest.raises(ValueError, match="automatic ticks"):
        compile_plot(fig)
    fit(old)
    assert old["spec"]["views"][0]["axes"][0]["ticks"][-1] == 0.3


def test_distinct_projects_preserve_same_named_outputs(tmp_path):
    outputs = {}
    for label, width in (("Dry", "120x55"), ("Wet", "60x110")):
        path = tmp_path / f"{label}.sciplot"
        service.create(dict(tensile(tmp_path, panel_size="60x55", name="Fig1a"), project_file=path))
        ref = handle(path, dict(op="open", panel="Fig1a"))["ref"]
        result = handle(path, dict(op="adjust", ref=ref, edits={"panel.size": width}, preview={}))
        for k in ("pdf", "preview"):
            file = Path(result[k])
            assert file not in outputs
            outputs[file] = file.read_bytes()
    assert all(p.read_bytes() == v for p, v in outputs.items())
