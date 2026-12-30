"""Scientific meaning must survive both display edits and old, sealed projects."""

from pathlib import Path

import pymupdf
import pytest

from sciplot_core.current import project, service


DATA = Path(__file__).parent / "data/prepared"


def make(tmp_path, **options):
    path = tmp_path / "study.sciplot"
    state = service.create(
        {
            "project_file": path,
            "source": str(DATA / "oscillation.csv"),
            "rule_id": "rheology_frequency_sweep",
            "x": "omega",
            **options,
        }
    )
    return path, {"mode": "plan", "plot_id": state["plot_id"]}


def test_recognized_symbol_inherits_the_unit_but_literal_edits_cannot_strip_it(tmp_path):
    path, req = make(tmp_path, y="g1", y_label="G′")
    assert service.inspect(path)["axes"][1]["label"] == "G′ (Pa)"
    before = path.read_bytes()
    with pytest.raises(ValueError, match="bound unit"):
        service.intent(path, dict(req, target_id="axis:main:y", property="label", value="G′"))
    assert path.read_bytes() == before


@pytest.mark.parametrize("value", ["G″ (Pa)", "G' (MPa)", "Loss modulus (Pa)", "G′ (1)"])
def test_bound_title_guards_creation_and_edit(tmp_path, value):
    with pytest.raises(ValueError, match="Axis"):
        make(tmp_path, y="g1", y_label=value)
    path, req = make(tmp_path, y="g1")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Axis"):
        service.intent(path, dict(req, target_id="axis:main:y", property="label", value=value))
    assert path.read_bytes() == before


@pytest.mark.parametrize("error", ["unit", "quantity", "duplicate"])
def test_export_rechecks_old_saved_labels(tmp_path, error):
    path, req = make(tmp_path, series=[dict(y="g1", label="A"), dict(y="g2", label="B")])
    doc, gen = project.read(path)
    view = doc["figures"][0]["spec"]["views"][0]
    if error == "duplicate":
        layer = view["layers"][1]
        layer["label"] = layer["legend"]["label"] = "A"
    else:
        view["axes"][1]["label"] = "G′, G″ (MPa)" if error == "unit" else "G″ (Pa)"
    project.save(path, doc, gen)
    before = path.read_bytes()
    out = tmp_path / "export"
    with pytest.raises(ValueError, match="Axis|distinct"):
        service.export(path, out, plot_id=req["plot_id"])
    assert path.read_bytes() == before and not out.exists()


def test_grouped_series_keep_identity(tmp_path):
    path, req = make(tmp_path, series=[dict(y="g1", label="A"), dict(y="g2", label="B")])
    before = service.inspect(path)

    def rename(i, value):
        return dict(
            target_id=before["series"][i]["target_id"], property="legend.label", value=value
        )

    for changes in [
        [rename(0, " B ")],
        [rename(0, "G″")],
        [rename(0, "Group A"), rename(1, "Group  A")],
        [rename(0, "B"), rename(1, "A")],
    ]:
        with pytest.raises(ValueError, match="distinct|Legend"):
            service.intent(path, dict(req, changes=changes))
    names = ["Group A G′", "Group A G″"]
    plan = service.intent(path, dict(req, changes=[rename(i, n) for i, n in enumerate(names)]))
    after = service.intent(path, plan["apply_request"])
    assert after["sources"] == before["sources"]
    assert after["scientific_hash"] == before["scientific_hash"]
    assert [s["label"] for s in after["series"]] == names


def test_explicit_conversion_includes_intervals(tmp_path):
    src = tmp_path / "converted.csv"
    src.write_text(
        "Sample,Value (GPa),Low (GPa),High (GPa)\nA,0.022,0.020,0.024\nB,0.029,0.026,0.032\n"
    )
    path, req = make(
        tmp_path,
        source=str(src),
        rule_id="tensile_strength",
        x="Sample",
        y="Value",
        low="Low",
        high="High",
        y_unit="GPa",
    )
    fig = service.inspect(path, full=True)
    assert fig["axes"][1]["label"] == "Tensile strength (GPa)"
    cols = fig["datasets"]["source:0"]["columns"]
    assert [cols[k]["values"][0] for k in ("y_low", "y", "y_high")] == [
        0.020,
        0.022,
        0.024,
    ]
    with pytest.raises(ValueError, match="bound unit"):
        service.intent(
            path,
            dict(
                req,
                target_id="axis:main:y",
                property="label",
                value="Tensile strength (MPa)",
            ),
        )


@pytest.mark.parametrize("alias", ["Pa s", "Pa·s", "Pa.s", "Pa*s"])
def test_equivalent_unit_spelling(tmp_path, alias):
    path, _ = make(tmp_path, y="eta", y_unit=alias, y_label=f"|η*| ({alias})")
    assert service.inspect(path)["axes"][1]["label"] == "|η*| (Pa s)"


def test_default_bar_pdf(tmp_path):
    path, _ = make(
        tmp_path,
        source=str(DATA / "strength.csv"),
        rule_id="tensile_strength",
        x="Sample",
        y="Value",
        low="Low",
        high="High",
    )
    result = service.export(path, tmp_path / "out")
    assert not result["warnings"]
    with pymupdf.open(result["pdf"]) as doc:
        shapes = [
            s for s in doc[0].get_drawings() if s["rect"].height > 10 and 4 < s["rect"].width < 30
        ]
        edges = [s for s in shapes if s["type"] == "s"]
        fills = [s for s in shapes if s["type"] == "f"]
        assert len(edges) == len(fills) == 4
        assert all(
            not s["closePath"]
            and s["width"] == pytest.approx(0.75)
            and (s["rect"].width + s["width"]) * 25.4 / 72 == pytest.approx(4.15, abs=0.02)
            for s in edges
        )


def test_mpa_to_gpa_requires_prepared_values(tmp_path):
    path, req = make(
        tmp_path,
        source=str(DATA / "strength.csv"),
        rule_id="tensile_strength",
        x="Sample",
        y="Value",
    )
    with pytest.raises(ValueError, match="bound unit"):
        service.intent(
            path,
            dict(
                req,
                target_id="axis:main:y",
                property="label",
                value="Tensile strength (GPa)",
            ),
        )


def test_dense_categories_retain_gaps(tmp_path):
    src = tmp_path / "dense.csv"
    src.write_text("Sample,Value\n" + "".join(f"{i},{i + 1}\n" for i in range(10)))
    path, _ = make(tmp_path, source=str(src), rule_id="categorical", x="Sample", y="Value")
    bar = service.inspect(path)["series"][0]["marks"][0]
    assert bar["width_data"] <= 0.4 and bar["style"]["border_width_pt"] == 0.75
