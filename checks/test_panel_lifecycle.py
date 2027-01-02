"""Lifecycle proposals use a single transactional study and real sealed artwork."""

import pytest
from sciplot_core.current import project
from sciplot_core.study import Study, composer, handle, previews
from sciplot_core.plot_backends.managed import Renderer
from test_workbench_3_0 import op, seed, PANELS

pytestmark = pytest.mark.usefixtures("study_home")


def accept(root, p):
    return op(root, "accept", proposal_id=p["proposal_id"])


def undo(root):
    key = op(root, "history")["history"][0]["id"]
    accept(root, op(root, "rollback", history_id=key))


@pytest.fixture
def root(tmp_path):
    accept(tmp_path, seed(tmp_path))
    group = Study(tmp_path).snapshot()[0]["grid"][0]["id"]
    accept(
        tmp_path,
        op(
            tmp_path,
            "propose",
            kind="compose",
            group=group,
            cells=[dict(kind="panel", row=0, col=2 * i, panel=n) for i, n in enumerate(PANELS)],
        ),
    )
    op(
        tmp_path,
        "context",
        selected_panel="Fig1b",
        note="revise",
        add_pin=dict(x=0.35, y=0.7, text="edit"),
    )
    return tmp_path


def test_remove_review_dependency_lock_and_empty(root):
    study = Study(root)
    with pytest.raises(ValueError, match="Fig1c"):
        op(root, "propose", kind="remove", panels=["Fig1a"])
    op(root, "context", lock="Fig1b")
    for data in [
        dict(kind="remove", panels=["Fig1b"]),
        dict(kind="replace", figures=[PANELS["Fig1b"]]),
        dict(kind="rename", renames={"Fig1b": "Fig2b"}),
    ]:
        with pytest.raises(ValueError) as e:
            op(root, "propose", **data)
        assert e.value.reason_code == "panel_locked"
    op(root, "context", unlock="Fig1b")
    path = root / "figures/Fig1b.pdf"
    pdf = path.read_bytes()
    req = dict(kind="remove", panels=["Fig1b"])
    p = op(root, "propose", **req)
    assert p["panels"]["Fig1b"]["before_png"] and path.exists()
    op(root, "reject", proposal_id=p["proposal_id"])
    assert path.read_bytes() == pdf
    accept(root, op(root, "propose", **req))
    state, ctx, doc, _ = study.snapshot()
    assert not path.exists() and not ctx["panel_notes"] and not ctx["panel_pins"]
    assert state["grid"][0]["plate"][1]["kind"] == "empty"
    assert list(previews.panels(doc)) == ["Fig1a", "Fig1c"]
    undo(root)
    assert path.read_bytes() == pdf
    restored = study.snapshot()[1]
    assert restored["panel_notes"]["Fig1b"] == "revise"
    assert restored["panel_pins"]["Fig1b"][0]["text"] == "edit"
    accept(root, op(root, "propose", kind="remove", panels=list(PANELS)))
    assert project.read(root / "Paper.sciplot")[0]["figures"] == []
    assert not list((root / "figures").glob("*.pdf"))
    assert not op(root, "brief")["figure_count"]
    undo(root)
    assert list(previews.panels(study.document()[0])) == list(PANELS)


def test_replace_preserves_identity(root):
    study = Study(root)
    prev = previews.panels(study.document()[0])["Fig1b"]
    for size in ("60x55", "90x55"):
        (root / "prepared/new.csv").write_text("X,Y\n1,1\n2,3\n3,4\n")
        raw = dict(source="prepared/new.csv", x=0, y=1)
        replacement = dict(name="Fig1b", rule_id="ordinary_xy", panel_size=size, **raw)
        p = op(root, "propose", kind="replace", figures=[replacement])
        if size == "90x55":
            assert any(w["code"] == "returned_to_tray" for w in p["warnings"])
        accept(root, p)
        state, ctx, doc, _ = study.snapshot()
        changed = doc["figures"][1]
        assert changed["plot_id"] == prev["plot_id"] and changed["revision"] == prev["revision"] + 1
        assert list(previews.panels(doc)) == state["grid"][0]["panels"] == list(PANELS)
        assert not ctx["panel_notes"] and not ctx["panel_pins"]
        assert state["grid"][0]["plate"][1]["kind"] == ("panel" if size == "60x55" else "empty")
        prev = changed
    undo(root)
    assert study.snapshot()[0]["grid"][0]["plate"][1]["panel"] == "Fig1b"


def test_rename_cycle_and_reuse(root, monkeypatch):
    study = Study(root)
    with pytest.raises(ValueError, match="unique|conflict"):
        op(root, "propose", kind="rename", renames={"Fig1b": "fig1A"})
    before = study.snapshot()[0]
    old = {p.stem: p.read_bytes() for p in (root / "figures").glob("*.pdf")}

    def no_paint(*args, **kwargs):
        pytest.fail("An audited rename must not request painting.")

    monkeypatch.setattr(Renderer, "paint", no_paint)
    moves = {"Fig1a": "Fig1b", "Fig1b": "Fig1a", "Fig1c": "Fig2c"}
    with Renderer() as engine:
        p = handle(root, dict(op="propose", kind="rename", renames=moves), renderer=engine)
        assert engine.panels == 0 and p["renames"] == moves
        accept(root, p)
    state, ctx, doc, _ = study.snapshot()
    assert ctx["selected_panel"] == "Fig1a" and ctx["panel_notes"] == {"Fig1a": "revise"}
    assert ctx["panel_pins"]["Fig1a"][0]["text"] == "edit"
    assert not (root / "figures/Fig1c.pdf").exists()
    assert [c["panel"] for c in state["grid"][0]["plate"][:3]] == list(moves.values())
    assert state["grid"][0]["panels"] == list(moves.values())
    for a, b in moves.items():
        assert (root / f"figures/{b}.pdf").read_bytes() == old[a]
        assert state["renders"][b]["svg_sha256"] == before["renders"][a]["svg_sha256"]
        previews.check_receipt(previews.panels(doc)[b], state["renders"][b])
    assert doc["figures"][2]["sources"][0]["link"]["review_panel"] == "Fig1b"
    undo(root)
    assert study.snapshot()[1]["panel_notes"] == {"Fig1b": "revise"}


@pytest.mark.parametrize("height,rows", [(112.5, 2), (110, 2), (170, 3)])
def test_exact_span(height, rows):
    dims = {"Tall": (120, height)}
    cells = composer.layout([dict(row=0, col=0, kind="panel", panel="Tall")], dims)
    c = cells[0]
    assert c["row_span"] == rows and composer.box(c, {})[3] == height
    if height != 110:
        bottom = composer.box(composer.cell(rows - 1, 4), {})
        assert composer.box(c, {})[3] == bottom[1] + bottom[3]


def test_adjust_releases_only_resized_slot_after_review(root):
    study = Study(root)
    before, _, doc, _ = study.snapshot()
    plate = before["grid"][0]["plate"]
    edit = dict(kind="adjust", panel="Fig1b", patch={"panel.size": "90x55"})
    assert op(root, "preflight", **edit)["status"] == "ready"
    proposal = op(root, "propose", **edit)
    proof = proposal["invariance_report"]["Fig1b"]["preserved"]
    assert proof["main_view_data"] and not proof["plate_position"]
    assert proposal["plates"][0]["before"] == plate
    revised = op(
        root,
        "propose",
        kind="adjust",
        proposal_id=proposal["proposal_id"],
        panel="Fig1b",
        patch={"axis:main:y.limits": [0, 80]},
    )
    assert [w["panel"] for w in revised["warnings"] if w["code"] == "returned_to_tray"] == ["Fig1b"]
    assert study.snapshot()[0]["grid"] == before["grid"]
    assert study.document()[0] == doc
    accept(root, revised)
    state, _, current, _ = study.snapshot()
    assert state["grid"][0]["plate"] == [plate[0], composer.cell(0, 2), *plate[2:]]
    assert current["figures"][::2] == doc["figures"][::2]
    assert current["figures"][1]["datasets"] == doc["figures"][1]["datasets"]
    assert composer.sizes(current)["Fig1b"] == (90, 55)
    undo(root)
    assert study.snapshot()[0]["grid"] == before["grid"]


def test_adjust_cannot_overwrite_later_plate_or_release_locked_panel(root):
    study = Study(root)
    req = dict(kind="adjust", panel="Fig1b", patch={"panel.size": "90x55"})
    candidate = op(root, "propose", **req)
    op(root, "context", lock="Fig1b")
    with pytest.raises(ValueError, match="Locked"):
        accept(root, candidate)
    op(root, "context", unlock="Fig1b")
    group = study.snapshot()[0]["grid"][0]["id"]
    cells = [dict(row=1, col=0, kind="panel", panel="Fig1b")]
    accept(root, op(root, "propose", kind="compose", group=group, cells=cells))
    latest = study.snapshot()[0]["grid"]
    with pytest.raises(project.Conflict):
        accept(root, candidate)
    assert study.snapshot()[0]["grid"] == latest
    assert composer.sizes(study.document()[0])["Fig1b"] == (60, 55)
