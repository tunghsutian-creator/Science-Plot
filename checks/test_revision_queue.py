"""Cross-panel review order, immutable proposal scope and transactional annotation history."""

import pytest

from test_mcp_compact import call
from test_panel_lifecycle import accept, undo
from test_workbench_3_0 import ADJUST, op, seed

pytestmark = pytest.mark.usefixtures("study_home")


def queue(root):
    return call(root, None, "study_brief", scope="revision_queue")[0]["revision_queue"]


def test_revision_queue(tmp_path):
    root = tmp_path
    accept(root, seed(root))
    accept(
        root,
        op(
            root,
            "propose",
            kind="grid",
            grid=[
                dict(id="Fig2", title="Second", panels=["Fig1c", "Fig1b"]),
                dict(id="Fig1", title="First", panels=["Fig1a"]),
            ],
        ),
    )
    op(root, "context", selected_panel="Fig1a", lock="Fig1a", note="locked")
    op(root, "context", selected_panel="Fig1c", note="units")
    op(
        root,
        "context",
        selected_panel="Fig1b",
        add_pin=dict(
            x=0.5, y=0.2, text="width", target="view:main", data_at=dict(x=2, y=3, view_id="main")
        ),
    )
    op(
        root,
        "context",
        selected_panel="Fig1b",
        add_pin=dict(x=0.4, y=0.3, text="other", target="axis:main:y"),
    )
    op(root, "context", selected_panel="Fig1a")
    rejected = op(root, "propose", **ADJUST)
    op(root, "reject", proposal_id=rejected["proposal_id"], reason="larger")
    summary = call(root, None, "study_brief")[0]["revision_queue_summary"]
    assert summary == dict(panel_count=3, pin_count=2, panels=["Fig1c", "Fig1b", "Fig1a"])
    before = queue(root)
    assert op(root, "brief", scope="revision_queue")["revision_queue"] == before
    first, second, last = before
    assert first["panel_notes"] == "units" and last["locked"]
    assert second["last_feedback"] == "larger" and not last.get("last_feedback")
    p, q = second["pins"]
    assert p["at_mm"] == [30, 11] and p["data_at"]["y"] == 3 and q["data_at"] is None
    assert "layers" not in p["resolved_target"]["config"]
    assert "children" in p["resolved_target"]["config"]
    for invalid in ([p["id"], p["id"]], ["unknown"], [1], None, True):
        with pytest.raises(ValueError, match="resolve_pins"):
            op(root, "propose", **ADJUST, resolve_pins=invalid)
    pending = call(root, None, "study_propose", **ADJUST, resolve_pins=[p["id"]])[0]
    assert queue(root) == before
    accept(root, pending)
    assert [i["text"] for i in queue(root)[1]["pins"]] == ["other"]
    assert not queue(root)[1].get("last_feedback")
    undo(root)
    assert queue(root) == before
    pending = op(root, "propose", **ADJUST)
    op(
        root,
        "context",
        selected_panel="Fig1b",
        update_pin=dict(id=q["id"], text="newer"),
        note="late",
    )
    accept(root, pending)
    row = queue(root)[1]
    assert [pin["text"] for pin in row["pins"]] == ["newer"] and row["panel_notes"] == "late"
    undo(root)
    assert [pin["text"] for pin in queue(root)[1]["pins"]] == ["width", "newer"]
    accept(root, op(root, "propose", **ADJUST))
    assert queue(root) == [first, last]


@pytest.mark.parametrize("kind", ["revise", "replace"])
def test_rejected_revision_rename_renewal_and_history(tmp_path, kind):
    root = tmp_path
    accept(root, seed(root))
    op(
        root,
        "context",
        selected_panel="Fig1b",
        note="scale",
        add_pin=dict(x=0.25, y=0.5, at_mm=[15, 27.5], text="still open"),
    )
    if kind == "replace":
        (root / "prepared/new.csv").write_text("X,Y\n1,1\n2,3\n3,4\n")
        revision = dict(
            kind=kind,
            figures=[
                dict(name="Fig1b", rule_id="ordinary_xy", source="prepared/new.csv", x=0, y=1)
            ],
        )
    else:
        revision = dict(kind=kind, theme="minimal")
    before = queue(root)
    accept(root, op(root, "propose", **revision))
    assert not queue(root)
    undo(root)
    assert queue(root) == before
    retained = op(root, "propose", **ADJUST, resolve_pins=[])
    other = op(root, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}})
    assert accept(root, other)["renewed"] == [retained["proposal_id"]]
    accept(root, retained)
    (retained_row,) = queue(root)
    (pin,) = retained_row["pins"]
    assert pin["id"] == before[0]["pins"][0]["id"] and pin["text"] == "still open"
    assert pin["at_mm"] == [30, 27.5] and pin["resolved_target"]["config"]["panel_size"] == "120x55"
    assert not retained_row.get("panel_notes")
    declined = op(root, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "90x55"}})
    op(root, "reject", proposal_id=declined["proposal_id"], reason="units?")
    accept(root, op(root, "propose", kind="rename", renames={"Fig1a": "Fig1x"}))
    assert queue(root)[0]["panel"] == "Fig1x" and queue(root)[0]["last_feedback"] == "units?"
