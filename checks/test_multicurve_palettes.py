"""Resolved series inks, color vision, paper defaults and offline replay."""

from itertools import pairwise
from pathlib import Path

import pytest

from sciplot_core.current import accessibility_review as vision
from sciplot_core.current import color_review, figure, project, service
from sciplot_core.rendering_contract import palettes, contract_value
from sciplot_core.style_values import luminance
from test_preferences_recipes import accept, new_project, plot, propose, review, run, running

ORDERED = (
    "control_plus_cobalt",
    "control_plus_crimson",
    "macromolecules_ordered",
    "viridis_discrete_7",
)
NEW = ("refined_bright_8", *ORDERED)


def curves(root, count, marks="line", labels=None, **options):
    source = root / "series.csv"
    source.write_text(
        "Time (s),"
        + ",".join(f"Signal {i} (V)" for i in range(count))
        + "\n"
        + "".join(f"{x}," + ",".join(str(i * 3 + x) for i in range(count)) + "\n" for x in range(6))
    )
    return dict(
        name="Fig1a",
        rule_id="ordinary_xy",
        panel_size="120x55",
        marks=marks,
        series=[
            dict(
                source=str(source),
                x=0,
                y=i + 1,
                y_quantity="Signal",
                label=labels[i] if labels else f"S{i}",
            )
            for i in range(count)
        ],
        limits=dict(x=[0, 12], y=[0, 40]),
        **options,
    )


def test_bilingual_palette_catalog_and_white_paper():
    rows = {r["id"]: r for r in palettes.catalog()}
    assert rows.keys() == palettes.SWATCHES.keys() | palettes.LEGACY.keys()
    assert {k for k, v in rows.items() if v["kind"] == "ordered_series"} == set(ORDERED)
    for name, row in rows.items():
        assert row["zh"] and row["en"] and row["kind"] in {"ordered_series", "categorical"}
        assert row["colors"] == palettes.swatches(name)
        if name in NEW:
            assert len(set(row["colors"])) == (7 if name in ORDERED else 8)
            ratios = [1.05 / (0.05 + luminance(bytes.fromhex(c[1:]))) for c in row["colors"]]
            assert min(ratios) > 1.5 and min(ratios[:5]) > 2.2
            assert row["white_contrast"] == [round(v, 2) for v in ratios]
    assert min(rows["refined_bright_8"]["white_contrast"]) > 2.9
    assert rows["refined_bright_8"]["white_contrast"][5] > 6
    for name in ORDERED[:3]:
        assert rows[name]["colors"][0] == "#1E2229"
    for name in ("control_plus_cobalt", "control_plus_crimson", "viridis_discrete_7"):
        colors = rows[name]["colors"][int(name.startswith("control")) :]
        steps = [vision._appearance(c)[0][0] for c in colors]
        assert all((a > b if name.endswith("crimson") else b > a) for a, b in pairwise(steps))
    from sciplot_core.policy.visual_identity import field_palette

    assert set(rows["viridis_discrete_7"]["colors"]) <= set(field_palette("viridis")["colors"])


@pytest.mark.parametrize("palette", NEW)
@pytest.mark.parametrize("marks", ["line", "point"])
def test_freeze_visible_encodings_and_reopen(tmp_path, palette, marks):
    doc = project.new()
    [fig], _, _ = service.assemble(
        doc, dict(paper=dict(palette=palette)), [curves(tmp_path, 10, marks, legend=False)]
    )
    resolved = figure.compile_plot(fig)
    styles = [layer["marks"][0]["style"] for layer in resolved["views"][0]["layers"]]
    colors = palettes.swatches(palette)
    key, cue = ("line_color", "line_style") if marks == "line" else ("marker_color", "marker")
    assert [st[key].upper() for st in styles] == (colors * 2)[:10]
    codes = {w["code"] for w in color_review.review(fig, doc)["soft_warnings"]}
    assert "off_palette_color" not in codes
    if marks == "line":
        assert {st[cue] for st in styles} == {"solid"}
        assert "cvd_indistinguishable_series" in codes
    else:
        assert len({(st[key], st[cue]) for st in styles}) == 10
        assert not codes.intersection(
            {"cvd_indistinguishable_series", "grayscale_indistinguishable_series"}
        )
    path = tmp_path / "paper.sciplot"
    project.save(path, doc, None)
    (tmp_path / "series.csv").unlink()
    replay, _ = project.read(path)
    assert figure.compile_plot(replay["figures"][0]) == resolved
    for layer in fig["spec"]["views"][0]["layers"]:
        layer["marks"][0]["style"][cue] = styles[0][cue]
    assert any(
        w["code"] == "cvd_indistinguishable_series"
        for w in color_review.review(fig, doc)["soft_warnings"]
    )


def test_palette_defaults_require_review_and_freeze_once(tmp_path, study_home):
    new_project(tmp_path)
    with running(tmp_path) as server:
        pending = propose(tmp_path, level="personal", set={"palette": "control_plus_cobalt"})
        assert not (Path.home() / ".sciplot/preferences.json").exists()
        review(server, pending)
    for i, (level, expected) in enumerate(
        [
            ("personal", "control_plus_cobalt"),
            ("paper", "nature_npg"),
            ("panel", "refined_bright_8"),
        ]
    ):
        root = tmp_path / str(i)
        root.mkdir()
        new_project(root)
        if i:
            with running(root) as server:
                review(server, propose(root, level="paper", set={"palette": "nature_npg"}))
        config = {"palette": expected} if i == 2 else {}
        doc = accept(
            root, run(root, "propose", kind="create", figures=[plot()], paper_config=config)
        )
        assert doc["paper"]["palette"] == expected
        [fig] = doc["figures"]
        assert fig["declaration"]["preference_origin"]["panel"]["palette"] == level
        assert contract_value("palette.id", fig["spec"]["rendering_contract"]) == expected
        with running(root) as server:
            review(server, propose(root, level="paper", set={"palette": "tol_bright"}))
        appended = accept(root, run(root, "propose", kind="create", figures=[plot("Fig1b")]))
        assert appended["figures"][0] == fig
        assert (
            appended["figures"][1]["spec"]["rendering_contract"]
            == fig["spec"]["rendering_contract"]
        )


@pytest.mark.parametrize("palette", NEW)
def test_ten_linked_measurements_report_reused_swatches(tmp_path, palette):
    from sciplot_core.current import linked

    source = tmp_path / "samples.csv"
    ids = [f"S{i}" for i in range(10)]
    source.write_text(
        "Sample,Strain (%),Tensile stress (MPa)\n"
        + "".join(f"{s},{x},{i * 4 + x}\n" for i, s in enumerate(ids) for x in range(4))
    )
    doc = project.new()
    paper = dict(
        palette=palette, tables=dict(t=dict(source=str(source), layout="records", samples=ids))
    )
    [fig], _, _ = service.assemble(
        doc,
        dict(paper=paper),
        [dict(name="Fig1a", rule_id="tensile_curve", table="t", legend=False)],
    )
    linked.preflight(doc)
    layers = figure.compile_plot(fig)["views"][0]["layers"]
    assert len(layers) == 10
    assert {layer["marks"][0]["style"]["line_style"] for layer in layers} == {"solid"}
    assert any(
        w["code"] == "cvd_indistinguishable_series"
        for w in color_review.review(fig, doc)["soft_warnings"]
    )
    # Distinct samples still cannot be assigned the same ink before the palette is exhausted.
    paper["samples"] = {sid: dict(color="#335577", marker="circle") for sid in ids[:2]}
    with pytest.raises(ValueError, match="indistinguishable") as conflict:
        service.assemble(
            project.new(),
            dict(paper=paper),
            [dict(name="Two", rule_id="tensile_curve", table="t", legend=False)],
        )
    assert {pair[0] for pair in conflict.value.issues[0]["actual"]} == set(ids[:2])


def test_cobalt_steps_on_white_paper():
    labs = [vision._appearance(c) for c in palettes.swatches("control_plus_cobalt")[:4]]
    for left, right in pairwise(labs):
        assert right[0][0] - left[0][0] >= 10
        assert vision.delta_e00(left[0], right[0]) >= 19
        assert min(vision.delta_e00(a, b) for a, b in zip(left, right, strict=True)) >= 10
