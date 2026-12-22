"""End-to-end checks with expected observations independent of the export implementation."""

from pathlib import Path

import pytest
from openpyxl import load_workbook

from sciplot_core.current import project
from sciplot_core.study import Study, handle

pytestmark = pytest.mark.usefixtures("study_home")

INITIAL = "X,Y,Z\n1,1,3\n2,2,4\n3,3,5\n"


@pytest.fixture
def paper(tmp_path):
    handle(tmp_path, {"op": "init"})
    (tmp_path / "prepared/in.csv").write_text(INITIAL)
    return Study(tmp_path)


def run(paper, op, **kw):
    return handle(paper.root, dict(op=op, **kw))


def accept(paper, proposal):
    return run(paper, "accept", proposal_id=proposal["proposal_id"])


def panel(name="Fig1a", y="Y", **kw):
    return (
        dict(
            name=name,
            rule_id="composite_plot",
            panel_size="60x55",
            source="prepared/in.csv",
            x="X",
            y=y,
            layers=[dict(type="line")],
        )
        | kw
    )


def create(paper, *figures):
    return run(paper, "propose", kind="create", figures=list(figures))


def rows(path):
    book = load_workbook(path, read_only=True)
    try:
        return [
            tuple(v for v in row if v is not None)
            for row in book.active.values
            if row[0] in ("A", "B")
        ]
    finally:
        book.close()


@pytest.mark.parametrize("waterfall", [False, True])
def test_reordered_measurements(paper, waterfall):
    layers = [dict(type="line", y=y, sample_id=s) for s, y in (("A", "Y"), ("B", "Z"))]
    f = panel(layers=layers)
    del f["y"]
    if waterfall:
        f["waterfall"] = {}
    accept(paper, create(paper, f))
    folder = Path(run(paper, "export")["path"])
    (paper.root / "prepared/in.csv").write_text("X,Z,Y\n1,3,1\n2,9,2\n3,5,3\n")
    accept(paper, run(paper, "rebuild"))
    assert run(paper, "deliver")["verified"] == 1
    expected = [("A", 1, 1), ("A", 2, 2), ("A", 3, 3), ("B", 1, 3), ("B", 2, 9), ("B", 3, 5)]
    for path in (folder / "Source Data.xlsx", paper.root / "delivery/source-data.xlsx"):
        assert rows(path) == expected


def test_pending_new_binding(paper):
    accept(paper, create(paper, panel()))
    proposal = create(paper, panel("Fig1b", "Z"))
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2,9"))
    assert run(paper, "rebuild")["status"] == "current"
    with pytest.raises(project.Conflict, match="in.csv"):
        accept(paper, proposal)


def test_restore_more_columns(paper):
    accept(paper, create(paper, panel()))
    accept(paper, create(paper, panel("Fig1b", "Z")))

    def restore():
        key = run(paper, "history")["history"][0]["id"]
        accept(paper, run(paper, "rollback", history_id=key))

    restore()
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2,9"))
    assert run(paper, "rebuild")["status"] == "current"
    restore()
    assert run(paper, "brief")["drift"]
    with pytest.raises(ValueError, match="drift"):
        run(paper, "export")
    update = run(paper, "rebuild")
    assert update["panels"] == ["Fig1b"]
    accept(paper, update)
    assert run(paper, "inspect", panel="Fig1b", watch={"s1": [{"i": 1}]})["watch"]["s1"][0][-1] == 9


def test_equivalent_adjust(paper):
    accept(paper, create(paper, panel()))
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2.00,4"))
    assert run(paper, "rebuild")["status"] == "current"
    accept(paper, run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}}))
    assert not run(paper, "brief")["drift"]


def test_resize_pending_manual_placement(paper):
    from sciplot_core.study import brief, composer

    accept(paper, create(paper, panel()))
    change = run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}})
    state = brief(paper, sidebar=True)
    composer.save(
        paper,
        dict(
            group="Fig1",
            base_generation=state["generation"],
            base_grid_hash=state["grid_hash"],
            cells=[dict(kind="panel", panel="Fig1a", row=0, col=0)],
        ),
    )
    with pytest.raises(project.Conflict):
        accept(paper, change)
    assert paper.document()[1] == state["generation"]
    assert run(paper, "export")["plates"] == 1


def test_mixed_rollback_in_app(paper):
    from sciplot_core.study.app_resource import view

    accept(paper, create(paper, panel()))

    def move(row):
        accept(
            paper,
            run(
                paper,
                "propose",
                kind="compose",
                group="Fig1",
                cells=[dict(kind="panel", row=row, col=0, panel="Fig1a")],
            ),
        )

    move(0)
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,8,4"))
    accept(paper, run(paper, "rebuild"))
    move(1)
    key = run(paper, "history")["history"][1]["id"]
    run(paper, "rollback", history_id=key)
    (review,) = view(paper)["reviews"]
    assert review["plates"] and "source" in review["panels"]["Fig1a"]["change_kinds"]
    assert review["warnings"][0]["code"] == "prepared_changed"
