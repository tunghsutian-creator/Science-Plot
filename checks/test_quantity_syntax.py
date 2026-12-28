"""A unit declaration, a mathematical argument and a printed title are separate facts."""

import pymupdf
import pytest

from sciplot_core.current import figure, project, service
from sciplot_core.plot_backends.scientific_labels import native_label
from sciplot_core.rendering_contract.quantities import header, normalize_label
from sciplot_core.study import Study, handle
from test_paper_ink import render


@pytest.mark.parametrize(
    "text", ["G(t)/G(t₀)", "I(q)", "E(T)", "g₁(τ)", "P(r)", "σ(t)/σ(0)", "G′(ω)", "χ2(q)"]
)
def test_function_arguments_belong_to_the_quantity(text):
    assert header(text) == (text, None)
    assert header(text + " [Pa]") == (text, "Pa")
    assert normalize_label(text + " (1)") == text
    assert header(text + " (unknown)") == (text, "unknown")


def test_suffix_precedence_and_type():
    assert header("G′(Pa)") == ("G′", "Pa")
    assert header("I[q]") == ("I", "q")
    assert header("Time(s)") == ("Time", "s")
    assert native_label("I(q)") == r"\italic{I}(\italic{q})"
    assert native_label("I(q) (s)") == r"\italic{I}(\italic{q}) (s)"
    assert native_label("G(t)/G(t₀)").endswith(r"(\italic{t}_{0})")


@pytest.mark.parametrize("unit", ["", "1", "-", "dimensionless"])
def test_explicit_quantity_preserves_formula_and_values(tmp_path, unit):
    file = tmp_path / "decay.csv"
    file.write_text("Time (s),G(t)/G(t₀)\n1,1\n2,0.5\n")
    title = "Normalized relaxation modulus, G(t)/G(t₀)"
    panel = figure.build(
        dict(
            rule_id="ordinary_xy", source=str(file), x=0, y=1, y_unit=unit, y_label=title + " (1)"
        ),
        project.new(),
        {},
    )
    assert panel["spec"]["views"][0]["axes"][1]["label"] == title
    col = panel["datasets"]["source:0"]["columns"]["y"]
    assert col["unit"] == "" and col["values"] == [1, 0.5]


def test_name_and_symbol_are_an_assertion_of_identity(tmp_path):
    file = tmp_path / "sweep.csv"
    file.write_text('ω (rad/s),"Storage modulus, G′ (Pa)"\n1,3\n2,6\n')
    item = dict(rule_id="rheology_frequency_sweep", source=str(file), x=0, y=1)
    label = "Storage modulus, G′ (Pa)"
    fig = figure.build(dict(item, y_label=label), project.new(), {})
    assert fig["spec"]["views"][0]["axes"][1]["label"] == label
    for bad in ("Storage modulus, G″ (Pa)", "G′, (Pa)", "Storage modulus, G′ (MPa)"):
        with pytest.raises(ValueError, match="Axis"):
            figure.build(dict(item, y_label=bad), project.new(), {})
    with pytest.raises(ValueError, match="Conflicting units"):
        figure.build(dict(item, y_unit="MPa"), project.new(), {})


def test_repeated_series_report_one_actionable_unit_error(tmp_path):
    file = tmp_path / "sweep.csv"
    file.write_text("ω (rad/s),G′ (psi)\n1,3\n2,6\n")
    with pytest.raises(ValueError, match="Unrecognized unit 'psi'") as exc:
        service.create(
            dict(
                project_file=tmp_path / "paper.sciplot",
                source=str(file),
                rule_id="rheology_frequency_sweep",
                x=0,
                y=1,
                y_unit="Pa",
                series=[dict(label=str(i)) for i in range(4)],
            )
        )
    assert str(exc.value).count("psi") == 1


@pytest.mark.parametrize("unit", ["", "1"])
def test_linked_study_create_and_adjust_keep_dimensionless_artwork_clean(
    tmp_path, study_home, unit
):
    handle(tmp_path, dict(op="init"))
    source = "prepared/sweep.csv"
    (tmp_path / source).write_text("Sample,ω (rad/s),tan δ\nA,1,0.1\nA,2,0.4\n")
    paper = dict(
        samples=dict(A=dict(color="#222222", marker="circle")),
        tables=dict(sweep=dict(source=source, layout="records", samples=["A"])),
    )
    item = dict(
        name="Fig1a",
        rule_id="rheology_frequency_sweep",
        table="sweep",
        x="omega",
        y="tan",
        y_unit=unit,
        y_label="Loss factor, tan δ (1)",
    )

    def simulate_review(**args):
        result = handle(tmp_path, dict(op="propose", **args))
        handle(tmp_path, dict(op="accept", proposal_id=result["proposal_id"]))
        return Study(tmp_path).document()[0]["figures"][0]

    original = simulate_review(kind="create", paper=paper, figures=[item])
    assert original["spec"]["views"][0]["axes"][1]["label"] == "Loss factor, tan δ"
    final = simulate_review(kind="adjust", panel="Fig1a", patch={"axis:main:y.label": "tan δ (1)"})
    assert final["datasets"] == original["datasets"]
    assert final["spec"]["views"][0]["axes"][1]["label"] == "tan δ"
    with pytest.raises(ValueError, match="bound unit"):
        simulate_review(kind="adjust", panel="Fig1a", patch={"axis:main:y.label": "tan δ (Pa)"})
    svg = render(final, tmp_path)
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        for content in (pdf[0].get_text(), "".join(svg.itertext())):
            assert "δ" in content and "(1)" not in content


def test_unknown_attached_argument_cannot_inherit_a_real_unit(tmp_path):
    file = tmp_path / "force.csv"
    file.write_text("Strain (%),Stress(psi)\n0,0\n1,1\n")
    assert header("Stress(psi)") == ("Stress(psi)", None)
    with pytest.raises(ValueError, match="Ambiguous unit"):
        figure.build(
            dict(source=str(file), rule_id="tensile_curve", x=0, y=1, y_unit="MPa"),
            project.new(),
            {},
        )
