"""A saved study generation does not include in-place edits to plot tables."""

import os
from urllib.parse import quote

import pytest

from sciplot_core.study import handle, local, panelart
from test_study_live import request, running
from test_study_local_redraw import _image, _png, _post, _project, _proposal
from test_study_plotdata import FULL


@pytest.fixture(autouse=True)
def renderer(monkeypatch):
    monkeypatch.setattr(panelart, "render", lambda *args: _png("red"))


@pytest.mark.parametrize("mode", ["edit", "remove"])
def test_sync_rejects_both_stale_ticket_images_but_not_original(tmp_path, mode):
    folder = tmp_path.resolve() / "study"
    payload = _project(folder, original=True, note="c 共 1 组，每组 2 点")
    table = folder / "绘图数据/5c.csv"
    with running(folder) as server:
        preview, accept = _proposal(server, payload)
        assert _image(server, preview) == _png("red")
        if mode == "edit":
            info = table.stat()
            table.write_text(FULL.replace("22", "24"))
            os.utime(table, ns=(info.st_atime_ns, info.st_mtime_ns))
        else:
            table.unlink()
        current = handle(folder, dict(op="sync"))
        assert local._index(folder)["table_status"] == [True]
        assert current["generation"] == preview["generation"]
        _image(server, preview, 409)
        _image(server, preview["alternate"], 409)
        assert _post(server, accept)[0] in (400, 409)
        with request(server, "preview/" + quote("收件箱/picture.png", safe="")) as r:
            assert r.status == 200
        table.write_text(FULL)
        handle(folder, dict(op="sync"))
        renewed, _ = _proposal(server, payload)
        assert _image(server, renewed)
        assert _image(server, renewed["alternate"])


def test_issue_time_pins_are_local_to_the_panel_and_switching_does_not_hash(
    tmp_path, monkeypatch
):
    from sciplot_core.study import plotdata
    from test_study_plotdata import SPEC, run, start

    folder = tmp_path.resolve() / "two-panels"
    payload = _project(folder)
    table = start(folder, FULL.replace("22", "33"))
    table.rename(table.with_name("5b.csv"))
    published = run(
        folder,
        "finish",
        status="done",
        summary="test",
        plot_data=[dict(SPEC, figure="5b", file="5b.csv")],
    )
    payload["generation"] = published["generation"]
    with running(folder) as server:
        b, _ = _proposal(server, dict(payload, label="b"))
        c, _ = _proposal(server, dict(payload, style="auto"))
        (folder / "绘图数据/5b.csv").write_text(FULL.replace("22", "45"))
        assert handle(folder, dict(op="sync"))["generation"] == payload["generation"]
        monkeypatch.setattr(plotdata, "intact", lambda *args: pytest.fail("re-read"))
        _image(server, b, 409)
        _image(server, b["alternate"], 409)
        assert _image(server, c) == _png("red")
        assert _image(server, c["alternate"]) == _png("red")


def test_registered_crosscheck_also_invalidates_paper_preview(tmp_path):
    from test_study_curve_http import _payload, _study
    from test_study_panelseries import _HEADER, group
    from test_study_plotdata import SPEC, run, start

    folder = _study(tmp_path, [["Fig. 5a Strength"], _HEADER, *group()])
    run(folder, "update", topic="拉伸", summary="test", sources=["收件箱/Figure.png"])
    start(folder, "Specimen,Strength (MPa)\n1,1\n3,3\n")
    run(
        folder,
        "finish",
        status="done",
        summary="test",
        plot_data=[dict(SPEC, figure="5a", series="F 35%")],
    )
    payload = _payload(folder, style="auto")
    with running(folder) as server:
        preview, _ = _proposal(server, payload)
        assert preview["source"] == "ExamplePlots表"
        assert _image(server, preview)
        (folder / "绘图数据/5c.csv").unlink()
        _image(server, preview, 409)
        _image(server, preview["alternate"], 409)
