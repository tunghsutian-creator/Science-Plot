"""A completed task cannot make unverified inputs current."""

import pytest

from sciplot_core.study import handle
from test_study_local_redraw import _project
from test_study_plotdata import FULL, SPEC, commit, run, start, tables


def read(folder, op, **extra):
    return handle(folder, dict(op=op, topic="拉伸", **extra))


@pytest.mark.parametrize("op", ["resume", "handoff"])
@pytest.mark.parametrize("fault", ["missing", "short", "raw", "shared", "pins"])
def test_invalid_table_or_input_stops_handoff_and_recovery(tmp_path, op, fault):
    folder = tmp_path / "study"
    _project(folder)
    key = "收件箱/results.csv"
    (folder / key).write_text("original")
    if fault == "pins":
        run(
            folder,
            "paper",
            entries=[
                dict(
                    kind="figure",
                    number="5",
                    title="Test",
                    panels=[dict(label="c", text="strength")],
                    refs=[key],
                )
            ],
        )
    if fault in ("raw", "shared"):
        run(
            folder,
            "link",
            links={
                key: dict(figure="5" if fault == "shared" else "5C", category="处理表")
            },
        )
    path = folder / (
        tables(folder)[0]["path"] if fault in ("missing", "short") else key
    )
    old = path.read_bytes()
    base = read(folder, op)
    assert "summary" in base
    if fault == "missing":
        path.unlink()
    else:
        path.write_text("Specimen,Strength (MPa)\n1,22\n")
    result = read(folder, op)
    assert result["state"] == "review"
    assert result["sources"]["items"] == [str(path.relative_to(folder))]
    assert not set(result).intersection(("summary", "next", "decisions", "latest"))
    path.write_bytes(old)
    assert read(folder, op)["summary"] == base["summary"]


def test_all_current_tables_checked_before_display_limit_and_draft_preserved(tmp_path):
    folder = tmp_path / "study"
    _project(folder)
    draft = start(folder)
    specs = []
    for series in "BCDE":
        name = series + ".csv"
        draft.with_name(name).write_text(FULL.replace("22", str(ord(series))))
        specs.append(dict(SPEC, file=name, series=series))
    run(folder, "finish", status="done", summary="verified", plot_data=specs)
    key = tables(folder)[-1]["path"]
    work = start(folder)
    (folder / key).write_text("broken")
    result = read(folder, "resume")
    assert result["state"] == "review" and "summary" not in result
    assert result["sources"]["items"] == [key] and result["more_plot_data"] == 2
    assert (folder / result["draft"]).resolve() == work.parent.resolve()
    assert work.read_text() == FULL
    (folder / key).write_text(FULL)
    assert read(folder, "resume")["state"] == "draft"


def test_superseded_tables_do_not_block_current_evidence(tmp_path):
    folder = tmp_path / "study"
    _project(folder)
    old = tables(folder)[0]["path"]
    start(folder, FULL.replace("22", "24"))
    commit(folder)
    assert tables(folder)[0]["path"] != old
    (folder / old).write_text("invalid")
    assert read(folder, "resume")["state"] == "done"


def test_cross_topic_recovery_and_unrelated_sibling(tmp_path):
    folder = tmp_path / "study"
    _project(folder)
    key = "收件箱/other.csv"
    (folder / key).write_text("original")
    run(folder, "link", links={key: dict(figure="5b", category="处理表")})
    (folder / key).write_text("modified")
    assert read(folder, "resume")["state"] == "done"
    run(folder, "update", topic="other", summary="ok", sources=[key])
    (folder / tables(folder)[0]["path"]).write_text("short")
    assert handle(folder, dict(op="handoff", topic="other"))["state"] == "ready"
