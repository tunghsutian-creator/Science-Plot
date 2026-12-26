"""One native width correction on a fresh drawing, with no fallback menu."""

from copy import deepcopy

import pymupdf
import pytest

from sciplot_core.current import project, publication, width_repair
from sciplot_core.current.figure import build, compile_plot, fit, token
from sciplot_core.plot_backends.managed import NativeCategoryOmission, Renderer, RenderError


def bars(root, labels):
    source = root / "bars.csv"
    source.write_text(
        "Sample,Value (MPa)\n" + "".join(f"{s},{i + 3}\n" for i, s in enumerate(labels))
    )
    return build(dict(source=str(source), rule_id="tensile_strength", x=0, y=1), project.new(), {})


def test_native_omission_and_exact_pdf_recovery(tmp_path):
    labels = [f"WWW{i + 1}" for i in range(5)]
    fig = bars(tmp_path, labels)
    before = deepcopy(fig)
    assert fig["spec"]["layout"]["width_mm"] == 60
    original = tmp_path / "legacy"
    original.mkdir()
    with Renderer() as renderer:
        with pytest.raises(NativeCategoryOmission) as error:
            publication.render(fig, original, False, renderer)
        assert error.value.axis == "axis:main:x" and error.value.missing == ["WWW2", "WWW4"]
        assert error.value.ir_hash == compile_plot(fig)["ir_hash"]
        assert fig == before and not (original / "figure.pdf").exists()
        result = width_repair.render(fig, tmp_path, renderer)
    assert result["repair"] == dict(reason="native_category_labels_omitted", from_mm=60, to_mm=90)
    assert result["scientific_hash"] == token(before)["scientific_hash"] and not result["warnings"]
    before["spec"]["layout"]["width_mm"] = before["min_width"] = 90
    before["declaration"]["panel_size"] = "90x55"
    before["declaration"]["layout"]["width_mm"] = 90
    assert fig == before
    fit(fig)
    assert fig == before and compile_plot(fig)["ir_hash"] == result["ir_hash"]
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        text = pdf[0].get_text().splitlines()
        assert all(text.count(label) == 1 for label in labels)


@pytest.mark.parametrize("case", ["clean", "exhausted"])
def test_native_no_unnecessary_retry(tmp_path, case):
    labels = ["A", "B"] if case == "clean" else ["WWWW" + chr(i + 65) for i in range(15)]
    fig = bars(tmp_path, labels)
    before = deepcopy(fig)
    with Renderer() as renderer:
        if case == "clean":
            assert "repair" not in width_repair.render(fig, tmp_path, renderer)
        else:
            assert fig["spec"]["layout"]["width_mm"] == 180
            with pytest.raises(NativeCategoryOmission):
                width_repair.render(fig, tmp_path, renderer)
            assert not (tmp_path / "figure.pdf").exists()
        assert renderer.starts == 1
    assert fig == before


@pytest.mark.parametrize("case", ["untyped", "vertical", "repeat", "label", "science"])
def test_retry_guards(tmp_path, monkeypatch, case):
    fig = bars(tmp_path, ["A", "B"])
    before, calls = deepcopy(fig), []

    def render(candidate, folder, tiff, renderer, *, watch):
        assert watch == {} and not tiff
        calls.append(candidate["spec"]["layout"]["width_mm"])
        if case == "untyped":
            raise RenderError("axis:main:x: native output omitted category labels ['B'].")
        if len(calls) == 1 or case == "repeat":
            raise NativeCategoryOmission(
                "axis:main:y" if case == "vertical" else "axis:main:x", ["B"], "hash"
            )
        if case == "label":
            candidate["spec"]["views"][0]["axes"][0]["tick_labels"][0] = "changed"
        (folder / "figure.pdf").write_bytes(b"unverified")
        return dict(
            scientific_hash="changed" if case == "science" else token(fig)["scientific_hash"],
            scientific_audit="passed",
            publication_qa="passed",
        )

    monkeypatch.setattr(publication, "render", render)
    with pytest.raises(RenderError):
        width_repair.render(fig, tmp_path, None)
    assert calls == ([60] if case in {"untyped", "vertical"} else [60, 90])
    assert fig == before and not (tmp_path / "figure.pdf").exists()
