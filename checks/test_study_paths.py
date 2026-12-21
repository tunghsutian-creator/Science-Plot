"""Real project regression tests for file identity and reviewed dependency snapshots."""

import json

import pytest

from sciplot_core.current import project
from sciplot_core.study import handle
from sciplot_core.study.state import Study

TABLE = "Strain (%),Tensile stress (MPa)\n0,0\n1,4\n2,7\n"


def request(root, op, **kw):
    return handle(root, dict(op=op, **kw))


def accept(root, **kw):
    candidate = request(root, "propose", **kw)
    return request(root, "accept", proposal_id=candidate["proposal_id"])


def seed(root, *, same=True, named=False, append=False):
    request(root, "init", title="Paths")
    rows, tables = [], {}
    for label in ("A", "B"):
        data = TABLE if same or label == "A" else TABLE.replace("2,7", "2,9")
        path = f"prepared/{label}/curves.csv"
        (root / path).parent.mkdir()
        (root / f"raw/{label}.txt").write_text(label)
        (root / f"scripts/{label}.py").write_text("# measurements")
        request(
            root,
            "register",
            raw=[dict(id=label, path=f"raw/{label}.txt")],
            scripts=[
                dict(
                    id=label, path=f"scripts/{label}.py", inputs=[label], outputs=[path]
                )
            ],
        )
        row = dict(
            name="Fig1" + label.lower(), rule_id="tensile_curve", panel_size="60x55"
        )
        if named:
            data = "Sample," + data.replace("\n", "\nX,")[:-2]
            tables[label] = dict(source=path, samples=["X"], layout="records")
            row.update(table=label)
        else:
            row.update(source=path, x=0, y=1, sample_id=label)
        (root / path).write_text(data)
        if append:
            accept(root, kind="create", figures=[row])
        else:
            rows.append(row)
    if rows:
        args = (
            dict(
                paper=dict(
                    samples={"X": dict(color="#193344", marker="circle")}, tables=tables
                )
            )
            if named
            else {}
        )
        accept(root, kind="create", figures=rows, **args)


@pytest.mark.parametrize(
    "same,named,append",
    [(True, False, False), (False, False, True), (True, True, False)],
)
def test_distinct_paths_survive_reopen(tmp_path, same, named, append):
    tmp_path = tmp_path / "initial"
    seed(tmp_path, same=same, named=named, append=append)
    root = tmp_path.rename(tmp_path.with_name(tmp_path.name + "-moved"))
    for label in ("A", "B"):
        name = "Fig1" + label.lower()
        path = f"prepared/{label}/curves.csv"
        for selector in (dict(raw_id=label), dict(table=path), dict(script_id=label)):
            assert request(root, "impact", **selector)["direct_panels"] == [name]
    table = root / "prepared/A/curves.csv"
    table.write_text(table.read_text().replace("2,7", "2,11"))
    (issue,) = request(root, "brief")["drift"]
    assert issue["direct_panels"] == ["Fig1a"]
    with pytest.raises(ValueError, match="drift"):
        request(root, "deliver")
    if not named:
        accept(
            root,
            kind="revise",
            panel="Fig1a",
            prepared=dict(source="prepared/A/curves.csv", x=0, y=1, sample_id="A"),
        )
        assert not request(root, "brief")["drift"]
        assert request(root, "deliver")["verified"] == 2


@pytest.mark.parametrize("path", ["prepared/A/curves.csv", "raw/A.txt", "scripts/A.py"])
def test_adjustment_checks_exact_inputs(tmp_path, path):
    seed(tmp_path)
    before = (tmp_path / "Paper.sciplot").read_bytes()
    p = request(
        tmp_path, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}}
    )
    data = (tmp_path / path).read_bytes()
    (tmp_path / path).write_bytes(data + b"\n")
    with pytest.raises(project.Conflict, match=path):
        request(tmp_path, "accept", proposal_id=p["proposal_id"])
    assert (tmp_path / "Paper.sciplot").read_bytes() == before
    (tmp_path / path).write_bytes(data)
    (tmp_path / "raw/B.txt").write_text("separate source")
    request(tmp_path, "accept", proposal_id=p["proposal_id"])


def test_legacy_collision_requires_explicit_rebinding(tmp_path):
    seed(tmp_path)
    w = Study(tmp_path)
    state, _, doc, _ = w.snapshot()
    for panel in doc["figures"]:
        panel["sources"][0].pop("relative_path", None)
    state["tables"] = {"prepared/curves.csv": next(iter(state["tables"].values()))}
    w.file.write_bytes(project.pack(doc)[0])
    w.state.write_text(json.dumps(state))
    assert any(
        d["code"] == "ambiguous_prepared" for d in request(tmp_path, "brief")["drift"]
    )
    with pytest.raises(ValueError, match="drift"):
        request(tmp_path, "deliver")
    accept(
        tmp_path,
        kind="revise",
        steps=[
            dict(
                panel="Fig1" + k.lower(),
                prepared=dict(source=f"prepared/{k}/curves.csv", x=0, y=1, sample_id=k),
            )
            for k in ("A", "B")
        ],
    )
    assert not request(tmp_path, "brief")["drift"]
