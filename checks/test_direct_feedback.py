"""Low-volume graph dialogue on real submitted measurements, PDF and readback."""

from copy import deepcopy
from pathlib import Path

from PyQt6.QtGui import QImage
import pytest

from sciplot_core.current import project, publication, width_repair
from sciplot_core.current.planning import prepare as handle


RULE = "rheology_frequency_sweep"


def curve(folder):
    source = folder / "osc.csv"
    source.write_text(
        "omega (rad/s),G′ (Pa),G″ / kPa,tan δ (1)\n1,8,0.02,0.1\n10,16,0.04,0.2\n100,30,0.05,0.3\n"
    )
    return dict(source=str(source), x=0, y=2)


def test_missing_rule_only_from_confirmed_plan(tmp_path):
    entry = curve(tmp_path)
    request = dict(op="plan", figures=[entry])
    before = deepcopy(request)
    result = handle("-", request)
    assert result["ready"] and request == before
    (row,) = result["figures"]
    assert row["rule"] == RULE and row["rule_from"] == "headers"
    assert row["y"]["label"] == "G″ (kPa)" and row["bindings"][0]["y"][0] == 2
    target = tmp_path / "out"
    draw = dict(request, op="draw", out=str(target))
    with pytest.raises(ValueError) as caught:
        handle("-", draw)
    assert caught.value.issues[0]["field"] == "rule_id" and not target.exists()
    receipt = handle("-", dict(draw, plan=result["plan"]))
    assert receipt["figures"][0]["axes"][-1] == "G″ (kPa)"
    assert (target / "01.pdf").is_file() and not list(target.glob("*.png"))


def test_discovery_can_use_complete_units_row_and_detect_stale_values(tmp_path):
    table = tmp_path / "two.csv"
    table.write_text("Frequency,G″\nHz,kPa\n1,3\n2,4\n")

    plan = handle("-", dict(op="plan", figures=[dict(source=str(table))]))
    (row,) = plan["figures"]
    assert row["bindings"][0]["unit_row"] == 1
    assert row["x"]["unit"] == "Hz" and row["y"]["unit"] == "kPa"
    table.write_text(table.read_text().replace("2,4", "2,5"))
    with pytest.raises(project.Conflict):
        handle(
            "-",
            dict(
                op="draw",
                figures=[dict(source=str(table))],
                plan=plan["plan"],
                out=str(tmp_path / "stale"),
            ),
        )
    assert not (tmp_path / "stale").exists()


def test_only_unique_experiments_are_issued_a_plan(tmp_path):
    fig = curve(tmp_path)
    r = handle("-", dict(op="plan", figures=[dict(source=fig["source"]), dict(fig, y=3)]))
    assert not r["ready"] and "plan" not in r
    first, second = r["issues"]
    assert first["count"] == 4 and first["fields"] == ["x", "y"]
    assert second["field"] == "rule_id" and second["headers"]["y"] == "tan δ (1)"


def test_first_draw_observes_only_requested_panels_and_never_rerenders(tmp_path, monkeypatch):
    fig = dict(curve(tmp_path), rule_id=RULE, name="same")
    single = dict(fig, watch={"layer:main:signal": [10]}, preview={"box": "watch", "width": 234})
    spec = [single, dict(fig, y=1)]
    before = deepcopy(spec)
    paints = []
    original = publication.render

    def counted(*args, **kwargs):
        paints.append(kwargs["watch"])
        return original(*args, **kwargs)

    monkeypatch.setattr(publication, "render", counted)

    p = handle("-", dict(op="plan", figures=spec))
    assert not paints and "plan" in p
    dest = tmp_path / "new"
    made = handle("-", dict(op="draw", figures=spec, plan=p["plan"], out=str(dest)))
    assert spec == before and len(paints) == 2 and paints[0] and not paints[1]
    a, b = made["figures"]
    assert a["ref"] != b["ref"] and "ref" not in made
    assert a["observed"]["samples"] == {"layer:main:signal": [[1, 10, 0.04]]}
    assert a["observed"]["points"]["layer:main:signal"] == ["drawn"]
    assert QImage(str(dest / a["preview"])).width() == 234
    assert "preview" not in b and "observed" not in b
    assert not list(dest.rglob("proof.json"))
    Path(fig["source"]).unlink()
    saved, _ = project.read(dest / "Paper.sciplot")
    assert [f["datasets"]["source:0"]["columns"]["y"]["values"][1] for f in saved["figures"]] == [
        0.04,
        16,
    ]


def test_unresolvable_checks_block_before_paint(tmp_path, monkeypatch):
    fig = dict(curve(tmp_path), rule_id=RULE)

    def forbidden(*args, **kwargs):
        pytest.fail("Checking selectors should not render any panels")

    monkeypatch.setattr(width_repair, "render", forbidden)
    rows = [
        fig,
        dict(fig, watch={"layer:main:signal": [10, 10]}),
        dict(fig, watch={"layer:main:signal": [{"i": 5}]}),
        dict(fig, watch={"layer:main:unknown": [1]}),
        dict(fig, preview={"box": "watch"}),
        dict(fig, preview={"width": 2049}),
        dict(fig, watch={"layer:main:signal": [1]}, preview={"box": "layer:main:signal.errorbar"}),
    ]
    check = handle("-", dict(op="plan", figures=rows))
    assert not check["ready"] and [x["panel"] for x in check["issues"]] == list(range(2, 8))
    with pytest.raises(ValueError) as caught:
        handle("-", dict(op="draw", figures=rows, out=str(tmp_path / "no")))
    assert caught.value.issues == check["issues"] and not (tmp_path / "no").exists()


def test_plan_stamp_also_pins_the_selected_ink(tmp_path):
    first = dict(curve(tmp_path), rule_id=RULE, watch={"layer:main:signal": [10]})
    p = handle("-", dict(op="plan", figures=[first]))
    with pytest.raises(project.Conflict):
        handle(
            "-",
            dict(
                op="draw",
                figures=[dict(first, watch={"layer:main:signal": [1]})],
                plan=p["plan"],
                out=str(tmp_path / "void"),
            ),
        )


def test_automatic_width_change_uses_only_final_mark_locations(tmp_path):
    table = tmp_path / "bar.csv"
    table.write_text("Sample,Value (MPa)\n" + "".join(f"WWW{i},{i + 2}\n" for i in range(1, 6)))
    fig = dict(
        source=str(table),
        x=0,
        y=1,
        rule_id="tensile_strength",
        watch={"layer:main:signal": [{"i": 1}, {"i": 3}]},
        preview={"box": "layer:main:signal.bar"},
    )
    dest = tmp_path / "fixed"
    (row,) = handle("-", dict(op="draw", figures=[fig], out=str(dest)))["figures"]
    assert row["repair"]["to_mm"] == 90 and row["marks"] == "bar"
    assert row["observed"]["marks"]["layer:main:signal.bar"] == ["visible", "visible"]
    assert (dest / row["preview"]).is_file()
    assert row["observed"]["samples"]["layer:main:signal"] == [[1, 2, 4], [3, 4, 6]]
