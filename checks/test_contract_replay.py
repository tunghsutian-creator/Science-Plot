"""Stored bindings retain their own style resources and execution capabilities."""

import pytest
from jsonschema.exceptions import ValidationError

from sciplot_core.current.figure import compile_plot
from sciplot_core.current.linked import style_panel
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.rendering_contract import registry as styles
from test_scientific_modules import STYLES, make, series_styles
from test_visual_fixes import stats


def house(digest):
    return {"contract_id": "sciplot-house-style-v2", "content_hash": digest}


@pytest.mark.parametrize(
    "digest,count,width,palette",
    [
        (
            "3e8dc83b46fa84f6f836f18d6b6976770cb99592a2669f0b6fda37007686dfe9",
            89,
            1.2,
            "sciplot_cividis",
        ),
        (
            "fab5730974fff549bca38076828a384adb049d8b4a770fcb428cf775c5e03d47",
            89,
            1.2,
            "sciplot_cividis",
        ),
        (
            "cfa4b10e83756d86748cf5ebae1d1d7f0123933470e86b374bbaaa2c23aadf30",
            102,
            1,
            "sciplot_cividis",
        ),
        ("e3604c242daeca103e7ff32d929d4bcb6b01ed99820e64cbffa56bd12cc5327e", 113, 1, "viridis"),
        ("33916d495972f901a52da1ce121011c2ff2dee2d39052bacb9f57cc85c0864c1", 112, 1, "viridis"),
    ],
)
def test_snapshot_is_self_contained(monkeypatch, digest, count, width, palette):
    monkeypatch.setattr(styles, "_WRITERS", {})
    binding = house(digest)
    snapshot = styles.require_binding(binding)
    assert styles.content_hash(snapshot) == digest
    assert len(snapshot["properties"]) == count
    snapshot["properties"].clear()
    assert styles.contract_value("line.width_pt", binding) == width
    assert styles.capabilities(binding).field_palette == palette
    assert styles.render_value("box.lane_fraction", binding) > 0
    if count <= 102:
        with pytest.raises(KeyError):
            styles.contract_value("box.lane_fraction", binding)
        with pytest.raises(KeyError):
            styles.render_value("bar.single_tint", binding)


def test_strict_binding_identity():
    for wrong in (
        house("a" * 64),
        house(styles.contract_binding(styles.COMPOSITION_CONTRACT_ID)["content_hash"]),
    ):
        with pytest.raises(ValueError, match="pinned version"):
            styles.capabilities(wrong)
    with pytest.raises(ValidationError):
        styles.capabilities(dict(styles.writer_binding(), sample_fills=False))
    with pytest.raises(ValueError, match="house style"):
        styles.capabilities(styles.contract_binding(styles.COMPOSITION_CONTRACT_ID))


def test_replay_when_writer_changes(tmp_path, monkeypatch):
    grid = "Sample,Thickness position (mm),S (decades/mm)\n" + "".join(
        f"{s},{x},{x + 1}\n" for s in STYLES for x in (-2, -1.8, -1, -0.5, 0)
    )
    styles_by_sample = series_styles()
    _, figures = make(
        tmp_path,
        {
            "field": grid,
            "data": stats(),
            "bars": "Sample,Crystal mass fraction (%)\nA,4\nB,8\n",
        },
        [
            dict(
                name="Map",
                rule_id="slope_map",
                table="field",
                facet="horizontal",
                panel_size="180x55",
            ),
            dict(
                name="Means",
                rule_id="impact_metric",
                table="data",
                conditions=["dry", "wet"],
                connect=True,
                show_values=True,
                marks="point",
            ),
            dict(name="Bars", rule_id="crystal_mass_fraction", table="bars"),
        ],
        styles_by_sample,
    )

    def replay(fig):
        style_panel(fig, styles_by_sample)
        ir = compile_plot(fig)
        return ir, drawing_plan(ir)

    expected = [replay(f) for f in figures]
    saved = figures[0]["spec"]["rendering_contract"]
    monkeypatch.setitem(styles._WRITERS, saved["contract_id"], styles._V32)
    assert styles.writer_binding() != saved
    assert [replay(f) for f in figures] == expected
    monkeypatch.setattr(styles, "_WRITERS", {})
    assert [replay(f) for f in figures] == expected


@pytest.mark.parametrize("binding", [styles._V331, styles._V340, styles._V341])
def test_verified_bar_records_use_the_bound_schema(tmp_path, monkeypatch, binding):
    from hashlib import sha256
    from sciplot_core.current import figure, project, publication
    from sciplot_core.current.delivery_index import Panel

    with monkeypatch.context() as patch:
        patch.setitem(styles._WRITERS, styles.HOUSE_ID, binding)
        path, (fig,) = make(
            tmp_path,
            {"p": "Sample,Crystal mass fraction (%)\nA,12\nB,30\n"},
            [dict(name="Bars", rule_id="crystal_mass_fraction", table="p")],
        )
    panel = Panel.capture(*project.read(path), fig)
    info = figure.summary(fig)
    evidence = dict(scientific_hash=info["scientific_hash"])
    files = {"json": "bars.json"}
    record = publication.panel_data(panel, evidence)
    assert "rendered_width_mm" in info["series"][0]["marks"][0]
    assert ("rendered_width_mm" in record["series"][0]["marks"][0]) == (binding == styles._V341)

    def receipt(data):
        return {"bars.json": sha256(project.encode(data)).hexdigest()}

    assert publication.expected_hashes(panel, evidence, files) == receipt(record)
    extended = dict(record, series=info["series"])
    for version in (record, extended):
        stored = receipt(version)
        assert publication.expected_hashes(panel, evidence, files, recorded=stored) == stored
    extended["series"][0]["marks"][0]["rendered_width_mm"] += 0.001
    altered = receipt(extended)
    assert publication.expected_hashes(panel, evidence, files, recorded=altered) != altered
