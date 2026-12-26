"""Linked measurements should follow explicit identities, never position or a guessed name."""

import pytest

from sciplot_core.current import service, revision, project


@pytest.fixture
def linked(tmp_path):
    source = tmp_path / "a.csv"
    source.write_text(
        "Angular frequency,Storage modulus,Loss modulus\nrad s⁻¹,Pa,Pa\nA,A,A\n1,14,28\n2,19,35\n"
    )
    path = tmp_path / "fig.sciplot"
    spec = dict(rule_id="rheology_frequency_sweep", table="frequency", samples=["A"], x="omega")
    req = dict(
        project_file=path,
        paper=dict(
            tables=dict(frequency=str(source)),
            samples=dict(A=dict(color="#3568C0", marker="square")),
            units=dict(g1="Pa"),
        ),
        figures=[
            dict(**spec, y=k, name="Fig1" + letter)
            for k, letter in zip(["g1", "g2"], "ab", strict=True)
        ],
    )
    return path, source, req


@pytest.mark.parametrize(
    "old,new",
    [
        ("Storage modulus", "Loss modulus"),
        ("Storage modulus", "unknown"),
        ("Pa,Pa", "MPa,Pa"),
        ("Pa,Pa", ",Pa"),
        ("A,A,A", "A,B,A"),
        ("A,A,A", "A,A,A || wet"),
    ],
)
def test_conflicts_are_rejected_before_creation(linked, old, new):
    path, source, req = linked
    source.write_text(source.read_text().replace(old, new))
    with pytest.raises(ValueError):
        service.create(req)
    assert not path.exists()


def test_shared_coordinate_refresh_and_review(linked, tmp_path):
    path, source, req = linked
    study = service.create(req)

    unchanged = path.read_bytes()
    refresh = dict(
        mode="plan",
        expected_generation=study["generation"],
        refresh=[dict(table="frequency", source=str(source))],
    )
    with pytest.raises(ValueError, match="No linked"):
        revision.revise(path, refresh)
    source.write_text(
        "Loss modulus,Storage modulus,Angular frequency\nPa,Pa,rad s⁻¹\nA,A,A\n28,14,1.1\n35,19,2\n"
    )
    planned = revision.revise(path, refresh)
    assert len(planned["plots"]) == 2
    assert all(list(c["delta"]) == ["x"] for c in planned["changes"])
    source.write_text(source.read_text().replace("1.1", "1.3"))
    with pytest.raises(project.Conflict):
        revision.revise(path, planned["apply_request"])
    assert path.read_bytes() == unchanged
    saved = revision.revise(path, revision.revise(path, refresh)["apply_request"])
    source.unlink()
    from sciplot_core.study.exports import proof_panels

    doc, gen = project.read(path)
    assert gen == saved["generation"] and len(proof_panels(doc, gen)) == 2
    assert all("source" in x["change_kinds"] for x in planned["plots"])


def test_hand_edits_cannot_break_shared_profile(linked):
    path, _, req = linked
    f = service.create(req)["figures"][0]
    for target, prop, value in [
        ("axis:main:y", "label", "G″ (Pa)"),
        ("axis:main:x", "label", "ω (rad/s) BAD"),
        (f["series"][0]["target_id"], "style.point.marker", "circle"),
    ]:
        with pytest.raises(ValueError):
            service.intent(
                path,
                dict(
                    mode="plan",
                    plot_id=f["plot_id"],
                    target_id=target,
                    property=prop,
                    value=value,
                ),
            )


def test_profile_update_does_not_rewrite_data(linked):
    from sciplot_core.current.samples import bind

    path, _, req = linked
    study = service.create(req)
    before = path.read_bytes()
    plan = bind(
        path,
        dict(
            mode="plan",
            expected_generation=study["generation"],
            profiles=[dict(sample_id="A", marker="diamond", color="#125599", label="Blend")],
        ),
    )
    assert len(plan["plots"]) == 2 and before == path.read_bytes()
    bind(path, plan["apply_request"])
    for old, new in zip(study["figures"], service.inspect(path)["figures"], strict=True):
        assert old["scientific_hash"] == new["scientific_hash"]
        assert new["series"][0]["label"] == "Blend"
        assert new["series"][0]["marks"][1]["style"]["marker"] == "diamond"
