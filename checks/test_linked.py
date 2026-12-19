"""Linked measurements should follow explicit identities, never position or a guessed name."""

import csv
import pytest

from sciplot_core.current import service, revision, project, paper


@pytest.fixture
def linked(tmp_path):
    source = tmp_path / "a.csv"
    source.write_text(
        "Angular frequency,Storage modulus,Loss modulus\nrad s⁻¹,Pa,Pa\nA,A,A\n1,14,28\n2,19,35\n"
    )
    path = tmp_path / "fig.sciplot"
    spec = dict(
        rule_id="rheology_frequency_sweep", table="frequency", samples=["A"], x="omega"
    )
    req = dict(
        project_file=path,
        paper=dict(
            tables=dict(frequency=str(source)),
            samples=dict(A=dict(color="#3568C0", marker="square")),
            units=dict(g1="Pa"),
        ),
        figures=[dict(**spec, y=k) for k in ["g1", "g2"]],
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
    base = paper.deliver(path, tmp_path / "base", study["generation"], all_plots=True)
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
    dest = tmp_path / "out"
    result = paper.deliver(
        path,
        dest,
        saved["generation"],
        changed=True,
        since=tmp_path / "base",
        baseline_sha256=base["manifest_sha256"],
    )
    assert len(result["panels"]) == 2
    with (dest / "replacements.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2 and all("source" in r["change"] for r in rows)
    assert paper.verify(path, dest)["verified"] == 2
    (dest / "replacements.csv").write_bytes(b"")
    with pytest.raises(paper.DeliveryError):
        paper.verify(path, dest)


def test_hand_edits_cannot_break_shared_profile(linked):
    path, _, req = linked
    f = service.create(req)["figures"][0]
    for target, prop, value in [
        ("axis:y", "label", "G″ (Pa)"),
        ("axis:x", "label", "ω (rad/s) BAD"),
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
            profiles=[
                dict(sample_id="A", marker="diamond", color="#125599", label="Blend")
            ],
        ),
    )
    assert len(plan["plots"]) == 2 and before == path.read_bytes()
    bind(path, plan["apply_request"])
    for old, new in zip(
        study["figures"], service.inspect(path)["figures"], strict=True
    ):
        assert old["scientific_hash"] == new["scientific_hash"]
        assert new["series"][0]["label"] == "Blend"
        assert new["series"][0]["marks"][1]["style"]["marker"] == "diamond"


def test_repeat_to_delivery_and_refresh(linked, tmp_path):
    from sciplot_core.current import manuscript, preferences
    import json

    path, source, req = linked
    req["figures"][0]["x_padding"] = [0.10, 0.20]
    first = service.create(req)
    ids = [s["plot_id"] for s in first["figures"]]
    plan = preferences.remember(
        path,
        dict(
            mode="plan",
            expected_generation=first["generation"],
            plot_id=ids[0],
            fields=["x_padding"],
        ),
    )
    saved = preferences.remember(path, plan["apply_request"])
    new = tmp_path / "new.sciplot"
    recipe = dict(
        file=path,
        panels=dict(Fig1a=ids[0], Fig1b=ids[1]),
        tables=dict(frequency=str(source)),
        expected_generation=first["generation"],
    )

    def create():
        return service.create(dict(project_file=new, repeat=recipe))

    with pytest.raises(project.Conflict):
        create()
    recipe["expected_generation"] = saved["generation"]
    original = source.read_text()
    source.write_text(original.replace("Pa,Pa", "MPa,Pa"))
    with pytest.raises(ValueError, match="Pa"):
        create()
    assert not new.exists()
    source.write_text(
        original.replace("1,14,28", "10,14,28").replace("2,19,35", "1000,19,35")
    )
    result = create()
    a, b = result["figures"]
    assert a["recipe_origin"]["plot_id"] == ids[0] and a["plot_id"] != ids[0]
    assert a["axes"][0]["scale"]["domain"] == pytest.approx([10**0.8, 10**3.4])
    assert "style_origin" not in b
    base = manuscript.run(new, output_dir=tmp_path / "base")
    source.write_text(source.read_text().replace("19,35", "21,35"))
    plan = revision.revise(
        new,
        dict(
            mode="plan",
            expected_generation=result["generation"],
            refresh=[dict(table="frequency", source=str(source))],
        ),
    )
    assert [v["plot_id"] for v in plan["plots"]] == [a["plot_id"]]
    revision.revise(new, plan["apply_request"])
    out = tmp_path / "updated"
    result = manuscript.run(
        new,
        output_dir=out,
        since=tmp_path / "base",
        manifest_sha256=base["manifest_sha256"],
    )
    assert result["actions"]["Fig1b"] == "reused"
    assert (out / "figures/Fig1b.pdf").read_bytes() == (
        tmp_path / "base/figures/Fig1b.pdf"
    ).read_bytes()
    assert (
        json.loads((out / "data/Fig1a.json").read_text())["recipe_origin"]
        == a["recipe_origin"]
    )
    assert (
        manuscript.run(new, verify=out, manifest_sha256=result["manifest_sha256"])[
            "verified"
        ]
        == 2
    )


def test_match_exact_insertions_only():
    def cols(xs):
        return {
            k: dict(unit="", values=v)
            for k, v in [("x", xs), ("y", [2 * x for x in xs])]
        }

    a, b = cols([5, 4, 2]), cols([6, 5, 4, 3, 2])
    assert revision.differences(a, b)["y"]["examples"] == [[1, None, 12], [4, None, 6]]
    assert revision.differences(b, a)["y"]["examples"] == [[1, 12, None], [4, 6, None]]
    for x in ([6, 5, 4, 4, 2], [6, 4, 5, 2]):
        assert revision.differences(a, cols(x))["x"]["examples"][0] == [1, 5, 6]
