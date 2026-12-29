"""M10. Exercise the same proposals and frozen bytes a reviewer sees."""

from copy import deepcopy

import pytest

from sciplot_core.current import project, figure, service, clearance, planning
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.rendering_contract import journals
from sciplot_core.study import Study, composer, handle, mcp, plate_labels
from test_panel_lifecycle import undo

pytestmark = pytest.mark.usefixtures("study_home")


def dense(path):
    path.write_text("Sample,Cold (MPa),Hot (MPa)\n" + "".join(f"{s},9.99,9.9\n" for s in "ABCDE"))
    return dict(
        name="B",
        rule_id="categorical",
        source=str(path),
        x=0,
        y=[1, 2],
        panel_size="88x55",
        y_label="Strength (MPa)",
        decorations=[dict(type="bracket", x1="A:Cold", x2="B:Hot", y=10, text="***")],
    )


def setup(root):
    handle(root, dict(op="init"))
    (root / "prepared/curve.csv").write_text("Time (s),Voltage (V)\n1,2\n2,1\n3,3\n")
    return dict(
        name="A", rule_id="ordinary_xy", source="prepared/curve.csv", x=0, y=1, panel_size="88x55"
    )


def compose(*names):
    return dict(
        kind="compose",
        group="Fig1",
        cells=[dict(kind="panel", row=0, col=3 * i, panel=n) for i, n in enumerate(names)],
    )


def review(root, **request):
    return handle(root, dict(op="propose", **request))


def accept(root, p):
    return handle(root, dict(op="accept", proposal_id=p["proposal_id"]))


def frozen(root):
    return {
        p.name: p.read_bytes()
        for p in [root / "Paper.sciplot", *sorted((root / "figures").glob("*"))]
        if p.is_file()
    }


def test_batch_retarget_history(tmp_path):
    a = setup(tmp_path)
    accept(tmp_path, review(tmp_path, kind="create", journal="nature", figures=[a]))
    b = dict(dense(tmp_path / "prepared/dense.csv"), source="prepared/dense.csv")
    old = frozen(tmp_path)
    req = dict(
        kind="batch",
        steps=[
            dict(kind="adjust", panel="A", patch={"layer:main:*.line_width_pt": 1.2}),
            dict(kind="create", figures=[b]),
            compose("A", "B"),
        ],
    )
    with Renderer() as r:
        out = mcp.call(tmp_path, r, dict(name="sciplot_study_propose", arguments=req))
    assert not out["isError"], out
    review_data = out["structuredContent"]
    assert len(review_data["steps"]) == 3 and frozen(tmp_path) == old
    study = Study(tmp_path)
    assert len(list(study.proposals.glob("*/proposal.json"))) == 1
    accept(tmp_path, review_data)
    state, _, doc, _ = study.snapshot()
    assert doc["figures"][1]["spec"]["scales"][1]["domain_rule"]["auto_headroom"]["maximum"] > 12.25
    assert len(handle(tmp_path, dict(op="history"))["history"]) == 1
    assert state["grid"][0]["tracks"]["columns_mm"] == [44, 44, 4, 44, 44]
    nature = frozen(tmp_path)
    p = review(tmp_path, kind="retarget", target_journal="wiley")
    assert p["retarget"]["verified_panels"] == 2 and not p["retarget"]["unexpected_drift"]
    assert frozen(tmp_path) == nature
    accept(tmp_path, p)
    state, _, after, _ = study.snapshot()
    assert composer.sizes(after) == {"A": (80, 55), "B": (80, 55)}
    assert state["grid"][0]["tracks"]["columns_mm"] == [40, 40, 10, 40, 40]
    assert plate_labels.style(after)["letter"] == "a)"
    assert [f["datasets"] for f in doc["figures"]] == [f["datasets"] for f in after["figures"]]
    undo(tmp_path)
    assert frozen(tmp_path) == nature
    entries = handle(tmp_path, dict(op="history"))["history"]
    accept(tmp_path, handle(tmp_path, dict(op="rollback", history_id=entries[-1]["id"])))
    assert frozen(tmp_path) == old


@pytest.mark.parametrize(
    ("target", "single", "double"),
    [("house", 60, 180), ("wiley", 80, 170), ("acs", 82.5, 178), ("elsevier", 90, 190)],
)
def test_width_class(target, single, double):
    assert journals.column_width("nature", target, 88) == single
    assert journals.column_width("nature", target, 180) == double
    assert journals.column_width(target, "nature", single) == 88
    assert journals.column_width(target, "nature", double) == 180
    assert (
        journals.column_width("nature", target, 120)
        == journals.profile(target)["retarget"]["one_half_mm"]
    )


def test_locked_retarget_and_subset(tmp_path):
    a = setup(tmp_path)
    accept(
        tmp_path,
        review(
            tmp_path,
            kind="batch",
            steps=[
                dict(
                    kind="create",
                    journal="nature",
                    figures=[a, dict(a, name="B"), dict(a, name="C")],
                ),
                compose("A", "B"),
            ],
        ),
    )
    handle(tmp_path, dict(op="context", lock="B"))
    old = frozen(tmp_path)
    with pytest.raises(ValueError, match="locked_retarget_conflict.*B") as exc:
        review(tmp_path, kind="retarget", target_journal="acs")
    assert exc.value.reason_code == "locked_retarget_conflict"
    assert frozen(tmp_path) == old
    p = review(tmp_path, kind="retarget", target_journal="elsevier", panels=["C"])
    assert list(p["panels"]) == ["C"]
    accept(tmp_path, p)
    assert composer.sizes(Study(tmp_path).snapshot()[2]) == {
        "A": (88, 55),
        "B": (88, 55),
        "C": (90, 55),
    }


def test_batch_identity_and_undo(tmp_path):
    a = setup(tmp_path)
    accept(tmp_path, review(tmp_path, kind="create", journal="nature", figures=[a]))
    handle(tmp_path, dict(op="context", selected_panel="A", add_pin=dict(text="pin", x=0.2, y=0.3)))
    old = frozen(tmp_path)
    steps = [
        dict(kind="rename", renames={"A": "New"}),
        dict(kind="create", figures=[dict(a, name="B")]),
        dict(kind="grid", grid=[dict(id="Fig1", title="Updated", panels=["B", "New"])]),
        compose("B", "New"),
    ]
    p = review(tmp_path, kind="batch", steps=steps)
    accept(tmp_path, p)
    study = Study(tmp_path)
    assert list(study.snapshot()[1]["panel_pins"]) == ["New"]
    undo(tmp_path)
    assert list(study.snapshot()[1]["panel_pins"]) == ["A"]
    assert frozen(tmp_path) == old


def test_batch_first_undo(tmp_path):
    a = setup(tmp_path)
    accept(
        tmp_path,
        review(
            tmp_path,
            kind="batch",
            steps=[dict(kind="create", journal="nature", figures=[a]), compose("A")],
        ),
    )
    undo(tmp_path)
    assert not Study(tmp_path).snapshot()[2]["figures"]
    assert not list((tmp_path / "figures").glob("*.svg"))


@pytest.mark.parametrize(
    "steps",
    [
        [],
        [dict(kind="create")],
        [dict(kind="adjust")] * 13,
        [dict(kind="batch")] * 2,
        [dict(kind="preference")] * 2,
        [dict(kind="accept")] * 2,
    ],
)
def test_bad_shape(tmp_path, steps):
    setup(tmp_path)
    with pytest.raises(ValueError):
        review(tmp_path, kind="batch", steps=steps)
    assert not list(Study(tmp_path).proposals.iterdir())


def test_invalid_final_step_and_input_change(tmp_path):
    a = setup(tmp_path)
    steps = [dict(kind="create", journal="nature", figures=[a])]
    with pytest.raises(ValueError):
        review(tmp_path, kind="batch", steps=[*steps, compose("missing")])
    assert not frozen(tmp_path) and not list(Study(tmp_path).proposals.iterdir())
    p = review(tmp_path, kind="batch", steps=[*steps, compose("A")])
    (tmp_path / "prepared/curve.csv").write_text("changed")
    with pytest.raises(project.Conflict):
        accept(tmp_path, p)
    assert not frozen(tmp_path)


def test_native_repair_and_repeat(tmp_path):
    req = dense(tmp_path / "d.csv")
    with Renderer() as r:
        plan = dict(op="plan", figures=[req])
        first = planning.prepare("-", plan, renderer=r)
        assert first["ready"], first
        record = first["figures"][0]["measurement"]
        assert 2 <= record["measurements"] <= 4
        assert record["auto_headroom"] and r.starts == 1
        assert first == planning.prepare("-", plan, renderer=r)
        for i in range(2):
            planning.prepare(
                "-",
                dict(op="draw", figures=[req], plan=first["plan"], out=str(tmp_path / str(i))),
                renderer=r,
            )
        assert (tmp_path / "0/01.pdf").read_bytes() == (tmp_path / "1/01.pdf").read_bytes()
        f = project.read(tmp_path / "0/Paper.sciplot")[0]["figures"][0]
        assert not r.measure(figure.compile_plot(f))["hard"]
        assert f["spec"]["scales"][1]["domain_rule"]["maximum"]["mode"] == "auto"


def test_clipping_correction_with_locked_domain(tmp_path):
    req = dict(dense(tmp_path / "d.csv"), limits={"y": [0, 12.25]})
    [f], _, _ = service.assemble(project.new(), {}, [req])
    ir = figure.compile_plot(f)
    old = deepcopy(f)
    assert not clearance.advance(
        f, ir, [dict(view_id="view:main", code="response_clearance", deficit_mm=4)]
    )
    assert f == old
    error = dict(
        code="tick_label_clipping",
        view_id="view:main",
        bounds_mm=[-1, 10, 5, 2],
        allowed_bounds_mm=[0, 0, 88, 55],
    )
    assert clearance.advance(f, ir, [error])
    current = figure.compile_plot(f)
    assert current["layout"]["panels"][0]["plot_mm"][0] - ir["layout"]["panels"][0]["plot_mm"][
        0
    ] == pytest.approx(1.45)
    assert current["scales"] == ir["scales"]


def test_native_margin_overflow_and_replay(tmp_path):
    p = tmp_path / "large.csv"
    p.write_text("x,y\n0,100000\n1,100001\n2,100002\n")
    request = dict(
        name="A",
        rule_id="ordinary_xy",
        source=str(p),
        x=0,
        y=1,
        panel_size="88x55",
        y_label="WWWWWWWW",
    )
    with Renderer() as r:
        data = planning.prepare("-", dict(op="plan", figures=[request]), renderer=r)
        assert data["ready"]
        m = data["figures"][0]["measurement"]
        left = m["resolved_margins_mm"]["view:main"][0]
        # Native Veusz clamps the rotated title at zero after fixing only
        # the first overflowing tick. Keep the original allowance and check
        # the full set of visible labels after the measured second pass.
        assert left >= 14.45 - m["attempts"][0]["initial_failures"][0]["bounds_mm"][0] - 1e-6
        labels = [row for row in m["labels"] if row["id"] == "axis:main:y"]
        assert min(row["bounds_mm"][0] for row in labels) >= 0.8
        assert len(labels) == 6
        planning.prepare(
            "-",
            dict(op="draw", out=str(tmp_path / "out"), plan=data["plan"], figures=[request]),
            renderer=r,
        )
        p.unlink()
        f = project.read(tmp_path / "out/Paper.sciplot")[0]["figures"][0]
        assert not r.measure(figure.compile_plot(f))["hard"]


def test_revise_replace_remove_and_interruption(tmp_path, monkeypatch):
    from sciplot_core.study import transaction

    a = setup(tmp_path)
    accept(tmp_path, review(tmp_path, kind="create", figures=[a, dict(a, name="B")]))
    old = frozen(tmp_path)
    state = Study(tmp_path).snapshot()
    steps = [
        dict(kind="remove", panels=["B"]),
        dict(kind="replace", figures=[dict(a, panel_size="90x55")]),
        dict(kind="revise", theme="minimal"),
        compose("A"),
    ]
    p = review(tmp_path, kind="batch", steps=steps)
    original = transaction.os.replace

    def fail(src, dest, *args, **kw):
        if str(dest).endswith("figures/A.svg"):
            monkeypatch.setattr(transaction.os, "replace", original)
            raise OSError("simulated interruption")
        return original(src, dest, *args, **kw)

    monkeypatch.setattr(transaction.os, "replace", fail)
    with pytest.raises(OSError, match="interruption"):
        accept(tmp_path, p)
    assert Study(tmp_path).snapshot() == state and frozen(tmp_path) == old
    accept(tmp_path, p)
    assert composer.sizes(Study(tmp_path).snapshot()[2]) == {"A": (90, 55)}
    undo(tmp_path)
    assert frozen(tmp_path) == old


def test_fifteen_panels_and_multiline_plate(tmp_path):
    a = setup(tmp_path)
    group = [
        dict(a, name=f"P{i}", panel_size="180x112.5" if i == 0 else "88x55") for i in range(15)
    ]
    cells = [dict(kind="panel", row=0, col=0, panel="P0")] + [
        dict(kind="panel", row=2 + i // 2, col=(i % 2) * 3, panel=f"P{i + 1}") for i in range(14)
    ]
    with Renderer() as r:
        r.workers = 4

        def propose(**kw):
            return handle(tmp_path, dict(op="propose", **kw), renderer=r)

        accept(
            tmp_path,
            propose(
                kind="batch",
                steps=[
                    dict(kind="create", journal="nature", figures=group),
                    dict(kind="compose", group="Fig1", cells=cells),
                ],
            ),
        )
        p = propose(kind="retarget", target_journal="acs")
        assert p["retarget"]["verified_panels"] == len(p["panels"]) == 15
        accept(tmp_path, p)
    state, _, doc, _ = Study(tmp_path).snapshot()
    grid = state["grid"][0]
    assert grid["tracks"]["columns_mm"] == [41.25, 41.25, 13, 41.25, 41.25]
    assert composer.sizes(doc)["P0"] == (178, 112.5)
    assert composer.items(grid)[0][1]["box_mm"] == (0, 0, 178, 112.5)
    assert composer.positions([grid])["P1"][3][-1][1] == 115
