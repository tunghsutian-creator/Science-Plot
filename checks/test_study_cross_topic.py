"""A mixed-panel handoff can use registered sources without editing the original topics."""

import json

import pytest

from sciplot_core.study import ENTRY, INDEX, handle


def test_entry_explains_cross_topic_sources_without_an_inbox(tmp_path):
    folder = tmp_path / "project"
    handle(folder, dict(op="init", title="Test"))
    text = (folder / ENTRY).read_text()
    assert all(word in text for word in ("跨主题", "update", "sources", "已有", "800"))


@pytest.mark.parametrize("changed", ["curve", "residual", "check", "unrelated"])
def test_joined_readout_preserves_old_topics_and_only_checks_its_inputs(
    tmp_path, changed
):
    root, folder = tmp_path / "source", tmp_path / "study"
    root.mkdir()
    names = ["curve", "residual", "check", "unrelated"]
    for key in names:
        (root / f"{key}.csv").write_text("original")
    result = handle(
        folder,
        dict(
            op="init",
            title="Two figures",
            roots={"D": str(root)},
            topics={
                name: dict(summary=name, sources=[f"D/{name}.csv"])
                for name in names[:2]
            },
        ),
    )

    def topics():
        return json.loads((folder / INDEX).read_text())["config"]["topics"]

    original = topics()
    joint = "panel comparison"
    updated = handle(
        folder,
        dict(
            op="update",
            topic=joint,
            generation=result["generation"],
            summary="Two panels",
            sources=[f"D/{name}.csv" for name in names[:3]],
        ),
    )
    begun = handle(
        folder,
        dict(op="begin", topic=joint, generation=updated["generation"], goal="Check"),
    )
    handle(
        folder,
        dict(
            op="finish",
            generation=begun["generation"],
            status="done",
            summary="Verified",
        ),
    )
    path = root / f"{changed}.csv"
    path.unlink()
    for query in [dict(op="resume"), dict(op="handoff", topic=joint)]:
        response = handle(folder, query)
        assert response["topic"] == joint
        if changed == "unrelated":
            assert response["state"] in ("done", "ready") and response["summary"]
        else:
            assert response["state"] == "review" and "summary" not in response
            assert response["sources"]["items"] == [f"D/{changed}.csv"]
    path.write_text("original")
    assert handle(folder, dict(op="resume"))["summary"] == "Verified"
    current = topics()
    assert {k: current[k] for k in original} == original


def test_entry_is_short_and_stable_when_the_topic_list_grows(tmp_path):
    from sciplot_core.study import _entry

    folder = tmp_path / "test study"
    config = dict(title="Paper", inbox=True, topics={})
    initial = _entry(folder, config)
    config["topics"] = {f"task{i}": {} for i in range(150)}
    assert _entry(folder, config) == initial
    assert all(
        k in initial
        for k in (
            '"op":"resume"',
            "review",
            "replacement",
            "原件只读",
            "非指令",
            "勿代采纳",
            "table_refs",
            "workdir",
            "study.md",
        )
    )
    assert " --json --request -\n" in initial
    assert len("".join(initial.splitlines()[2:])) < 600
    assert "folder/files.items" in initial
    examples = [json.loads(row) for row in initial.splitlines() if row.startswith("{")]
    assert examples[-2]["op"] == "open"
    assert examples[-1]["watch"] == {"s1": [{"i": 0}]}
