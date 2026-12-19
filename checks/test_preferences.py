"""Approval is scoped and never replays the example's fitted geometry."""

import pytest

from sciplot_core.current import project, service
from sciplot_core.current.preferences import remember


def plan(path, plot, fields, **kwargs):
    return remember(
        path,
        dict(
            mode="plan",
            fields=fields,
            plot_id=plot["plot_id"],
            expected_generation=plot["generation"],
            **kwargs,
        ),
    )["apply_request"]


def test_transfer_reset_and_exceptions(tmp_path):
    path = tmp_path / "first.sciplot"
    csv = tmp_path / "bars.csv"
    csv.write_text("Sample,Strength\nA,5\nB,10\n")
    spec = dict(source=str(csv), x=0, y=1, rule_id="flexural_strength")
    first = service.create(dict(**spec, project_file=path, bar_panel_fraction=0.08))
    before = path.read_bytes()
    fields = ["bar_panel_fraction"]
    apply = plan(path, first, fields)
    with pytest.raises(project.Conflict):
        remember(path, dict(apply, mode="apply", planned_hash="wrong"))
    assert path.read_bytes() == before
    remember(path, apply)
    with pytest.raises(project.Conflict):
        remember(path, apply)
    assert service.inspect(path)["revision_token"] == first["revision_token"]
    csv.write_text("Sample,Strength\nX,5\nY,10\nZ,15\n")
    other = tmp_path / "other.sciplot"
    copied = service.create(
        dict(**spec, style_from=path, project_file=other, min_width_mm=120)
    )
    assert copied["style_origin"][0]["plot_id"] == first["plot_id"]
    assert copied["width_mm"] == 120

    def width(r):
        return r["series"][0]["marks"][0]["width_data"]

    assert width(copied) == pytest.approx(0.24)

    def add(**opts):
        return service.create(
            dict(
                **spec,
                append_to=other,
                expected_generation=project.read(other)[1],
                **opts,
            )
        )

    exception = add(bar_panel_fraction=0.05)
    assert "style_origin" not in exception and width(exception) == pytest.approx(0.15)
    inherited = add()
    assert width(inherited) == pytest.approx(0.24)
    remember(other, plan(other, inherited, fields, reset=True))
    assert width(add()) == pytest.approx(0.195)
    assert (
        service.inspect(other, copied["plot_id"])["style_origin"]
        == copied["style_origin"]
    )
    assert service.inspect(path)["preferences"] == copied["style_origin"]


def test_same_quantity_only_no_stride_or_fixed_limits(tmp_path):
    src = tmp_path / "source.csv"
    path = tmp_path / "dma.sciplot"
    src.write_text(
        "Temperature (°C),Storage modulus (MPa),Loss modulus (MPa)\n0,50,4\n1,45,3\n2,40,2\n"
    )
    spec = dict(source=str(src), rule_id="dma_temperature_sweep", x=0)
    v = service.create(
        dict(**spec, y=1, marker_every=3, marker_size_pt=4, project_file=path)
    )
    edit = service.intent(
        path,
        dict(
            plot_id=v["plot_id"],
            mode="plan",
            target_id="axis:x",
            property="maximum",
            value=10,
        ),
    )
    v = service.intent(path, edit["apply_request"])
    for field in ("maximum", "marker_every", "sample_id", "color"):
        with pytest.raises(ValueError, match="presentation fields"):
            plan(path, v, [field])
    q = remember(path, plan(path, v, ["marker_size_pt"]))
    src.write_text(
        "Temperature (°C),Storage modulus (MPa),Loss modulus (MPa)\n150,70,8\n160,60,7\n170,50,6\n"
    )
    out = service.create(
        dict(
            append_to=path,
            expected_generation=q["generation"],
            figures=[dict(**spec, y=y) for y in (1, 2)],
        )
    )
    new, loss = out["figures"]
    assert "style_origin" not in loss
    style = new["series"][0]["marks"][1]["style"]
    assert (
        style["marker_size_pt"] == 4
        and style["marker_density"] == "physical"
        and style["marker_thin_factor"] == 1
    )
    assert new["axes"][0]["scale"]["domain"][1] > 170
    assert service.inspect(path, v["plot_id"])["axes"][0]["scale"]["domain"][1] == 10


def test_phase_range_requires_declaration_and_rejects_clipping(tmp_path):
    src = tmp_path / "phase.csv"
    src.write_text("omega,phase\n1,10\n10,50\n100,80\n")
    path = tmp_path / "phase.sciplot"
    spec = dict(source=str(src), x=0, y=1, rule_id="rheology_frequency_sweep")
    first = service.create(dict(project_file=path, phase_range_deg=[0, 90], **spec))
    saved = remember(path, plan(path, first, ["phase_range_deg"]))
    append = dict(append_to=path, expected_generation=saved["generation"], **spec)
    src.write_text("omega,phase\n2,15\n20,38\n200,55\n")
    inherited = service.create(append)
    assert inherited["axes"][1]["scale"]["domain"] == [0, 90]
    src.write_text("omega,phase\n2,15\n20,38\n200,95\n")
    append["expected_generation"] = inherited["generation"]
    before = path.read_bytes()
    with pytest.raises(ValueError, match="excludes measurements"):
        service.create(append)
    with pytest.raises(ValueError, match="excludes measurements"):
        service.intent(
            path,
            dict(
                mode="plan",
                plot_id=first["plot_id"],
                prepared=dict(source=str(src), x=0, y=1),
            ),
        )
    assert path.read_bytes() == before
    once = service.create(dict(**append, phase_range_deg="auto"))
    assert once["axes"][1]["scale"]["domain"][1] > 95 and "style_origin" not in once
    with pytest.raises(ValueError, match="explicit phase_range_deg"):
        plan(path, once, ["phase_range_deg"])


def test_linear_padding_is_explicit_and_not_a_frozen_window(tmp_path):
    src = tmp_path / "stress.csv"
    src.write_text("Strain,Tensile stress\n0,10\n1,30\n2,50\n")
    path = tmp_path / "mech.sciplot"
    v = service.create(
        dict(
            project_file=path,
            rule_id="tensile_curve",
            source=str(src),
            x=0,
            y=1,
            y_padding=[0.1, 0.2],
        )
    )
    assert v["axes"][1]["scale"]["domain"] == [6, 58]
    edit = service.intent(
        path,
        dict(
            mode="plan",
            plot_id=v["plot_id"],
            target_id="axis:y",
            property="maximum",
            value=80,
        ),
    )
    v = service.intent(path, edit["apply_request"])
    with pytest.raises(ValueError, match="fully automatic"):
        plan(path, v, ["y_padding"])
