"""Replay the current managed rendering contract without external inputs or cached output."""

import pytest
from jsonschema.exceptions import ValidationError

from sciplot_core import __version__
from sciplot_core.current import project, figure, publication
from sciplot_core.plot_backends import managed
from sciplot_core.rendering_contract import registry as styles
from test_scientific_modules import make


@pytest.mark.parametrize(
    "identity", [styles.HOUSE_ID, *styles.PRESETS, styles.COMPOSITION_CONTRACT_ID]
)
def test_snapshot_is_self_contained(identity):
    binding = styles.contract_binding(identity)
    snap = styles.require_binding(binding)
    assert styles.content_hash(snap) == binding["content_hash"]
    snap["properties"].clear()
    assert styles.require_binding(binding)["properties"]
    with pytest.raises(ValueError, match="版本不兼容"):
        styles.require_binding(dict(binding, content_hash="a" * 64))
    with pytest.raises(ValidationError):
        styles.require_binding(dict(binding, sample_fills=False))


@pytest.mark.parametrize(
    "header", [b"SciPlot\x00v1\n", b"SciPlot\x00v2\n", b"SciPlot\x00v3\n", b"invalid"]
)
def test_truncated_historical_envelope_is_rejected(header):
    with pytest.raises(ValueError) as failure:
        project.unpack(header)
    assert (
        str(failure.value)
        == f"Unsupported project version. Recreate the study with SciPlot {__version__}."
    )


@pytest.mark.parametrize(
    "layout", [{}, {"inset": {"x": [1, 2], "y": [2, 3], "position": "bottom-right"}}]
)
def test_reopen_without_source(tmp_path, monkeypatch, layout):
    source = tmp_path / "data.csv"
    source.write_text("Dose,A\n1,2\n2,3\n3,4\n4,5\n")
    doc = project.new()
    fig = figure.build(
        dict(
            name="Test",
            rule_id="composite_plot",
            source=str(source),
            x="Dose",
            y="A",
            layers=[dict(type="line")],
            panel_size="90x55",
            legend=False,
            **layout,
        ),
        doc,
        {},
    )
    doc["figures"].append(fig)

    def snapshot(fig, folder):
        folder.mkdir()
        monkeypatch.setattr(managed, "_CACHE", managed._RenderCache())
        with managed.Renderer() as worker:
            evidence = publication.render(fig, folder, False, worker, svg=True)
            assert worker.cache_hits == 0
            assert evidence["scientific_audit"] == evidence["publication_qa"] == "passed"
        return (
            figure.token(fig),
            figure.compile_plot(fig),
            evidence,
            (folder / "figure.pdf").read_bytes(),
            (folder / "figure.svg").read_bytes(),
        )

    first = snapshot(fig, tmp_path / "before")
    path = tmp_path / "Paper.sciplot"
    generation = project.save(path, doc)
    source.rename(tmp_path / "withdrawn.csv")
    replay, actual = project.read(path)
    assert actual == generation == project.generation(replay)
    assert first == snapshot(replay["figures"][0], tmp_path / "after")


def test_verified_bar_records_use_the_bound_schema(tmp_path):
    from hashlib import sha256
    from sciplot_core.current.publication import Panel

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
    assert "rendered_width_mm" in record["series"][0]["marks"][0]

    def receipt(data):
        return {"bars.json": sha256(project.encode(data)).hexdigest()}

    assert publication.expected_hashes(panel, evidence, files) == receipt(record)
    assert record["series"] == info["series"]
    record["series"][0]["marks"][0]["rendered_width_mm"] += 0.001
    assert publication.expected_hashes(panel, evidence, files) != receipt(record)


def test_warm_style_lookup_cannot_mask_a_changed_binding():
    from sciplot_core.rendering_contract.projection import style_provenance

    binding = styles.contract_binding()
    expected = style_provenance("bar", binding=binding)
    another = style_provenance("bar", binding=binding)
    another["fill_color"]["value"] = "#010203"
    assert style_provenance("bar", binding=binding) == expected
    assert expected["fill_color"]["value"] != "#010203"
    with pytest.raises(ValidationError):
        style_provenance("bar", binding=dict(binding, extra=1))
    with pytest.raises(ValueError, match="Only named"):
        style_provenance("bar", binding=dict(binding, snapshot={}))
    with pytest.raises(ValidationError):
        style_provenance("bar", binding=dict(binding, content_hash=[]))
    binding["content_hash"] = "f" * 64
    with pytest.raises(ValueError, match="版本不兼容"):
        style_provenance("bar", binding=binding)


def test_custom_style_cache_bound_to_complete_input(monkeypatch):
    from sciplot_core.rendering_contract.palettes import bind_palette

    binding = bind_palette(styles.contract_binding(), ["#123456", "#987654"])
    calls = []
    schema = styles.binding_schema
    monkeypatch.setattr(styles, "binding_schema", lambda: calls.append(1) or schema())
    styles.require_binding(binding)["properties"].clear()
    assert styles.contract_value("palette.colors", binding) == ["#123456", "#987654"]
    assert len(calls) <= 1
    with pytest.raises(ValidationError):
        styles.require_binding(dict(binding, extra=False))
    with pytest.raises(ValueError):
        styles.require_binding(dict(binding, contract_id="sciplot-custom-v4"))
    binding["snapshot"]["properties"]["palette.colors"][0] = "#000000"
    with pytest.raises(ValueError, match="digest"):
        styles.contract_value("palette.colors", binding)
