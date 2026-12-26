from pathlib import Path

from benchmarks.sciplot_bench import showcase, verify
from sciplot_core.study import handle, Study
from sciplot_core.current.figure import token


def test_reference_sheet(tmp_path, study_home):
    root = tmp_path / "atlas"
    figures = showcase.build(root)
    public = tmp_path / "benchmark-assets"
    showcase.publish(root, figures, public)
    verify.geometry(root / "exports/submission")
    verify.geometry(public, published=True)
    for folder in (root / "exports/submission", public):
        verify.source_data(folder, root / "prepared")
    study = Study(root)

    def scientific():
        return [token(f)["scientific_hash"] for f in study.document()[0]["figures"]]

    original = scientific()
    styles = Path.home() / ".sciplot/styles"
    styles.mkdir(parents=True, exist_ok=True)
    (styles / "Print.json").write_text('{"extends":"enclosed","line.width_pt":1.1}')
    for style in ("enclosed", "minimal", "Print"):
        proposal = handle(root, dict(op="propose", kind="revise", theme=style))
        handle(root, dict(op="accept", proposal_id=proposal["proposal_id"]))
        assert scientific() == original
    source = root / "prepared/response.csv"
    source.write_text(source.read_text().replace("1,9.5", "1,9.7"))
    assert handle(root, dict(op="rebuild"))["status"] == "statistics_pending"


def test_distribution_overlay_uses_one_category_scale(tmp_path):
    from sciplot_core.current.composite import desugar_composite

    figure = next(showcase.examples(tmp_path))
    for reverse in (False, True):
        if reverse:
            figure["layers"][:2] = reversed(figure["layers"][:2])
            for layer in figure["layers"]:
                if "derived" in layer:
                    layer["derived"]["inputs"] = [1]
        graph = desugar_composite(figure)
        assert [b["x_quantity"] for b in graph["bindings"].values()] == ["category", "category"]
