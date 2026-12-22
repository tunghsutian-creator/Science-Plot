"""Milestone checks against ordinary managed projects and real disk state."""

from copy import deepcopy
import pytest

from sciplot_core.current import service
from sciplot_core.study import lineage
from sciplot_core.study.state import Study


pytestmark = pytest.mark.usefixtures("study_home")


def setup(root):
    study = Study(root)
    study.init("Materials")
    (root / "raw/r.csv").write_text("raw")
    (root / "scripts/clean.py").write_text("# manual")
    (root / "prepared/curves.csv").write_text(
        "Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nA,1,5\nA,2,7\n"
    )
    return study


def register_args():
    return dict(
        raw=[dict(id="input", path="raw/r.csv", kind="tensile")],
        scripts=[
            dict(
                id="clean",
                path="scripts/clean.py",
                inputs=["input"],
                outputs=["prepared/curves.csv"],
            )
        ],
    )


def creation():
    return dict(
        paper=dict(
            tables=dict(curve=dict(source="prepared/curves.csv", samples=["A"], layout="records")),
            samples=dict(A=dict(marker="circle", color="#4477aa")),
        ),
        figures=[dict(name="Fig1a", table="curve", rule_id="tensile_curve")],
    )


def test_state_registration_and_drift(tmp_path):
    w = setup(tmp_path)
    args = creation()
    args["paper"]["tables"]["curve"]["source"] = str(tmp_path / "prepared/curves.csv")
    from sciplot_core.current import project
    from sciplot_core.study import handle

    with pytest.raises(project.Conflict, match="study proposal"):
        service.create(dict(args, project_file=w.file))
    proposal = handle(tmp_path, dict(op="propose", kind="create", **args))
    handle(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    state, _, doc, _ = w.snapshot()
    assert lineage.untracked(w, state, lineage.graph(state, doc)) == [
        "raw/r.csv",
        "scripts/clean.py",
    ]
    lineage.register(w, register_args())
    w.focus(
        dict(
            lock="Fig1a",
            selected_panel="Fig1a",
            note="change",
            decisions=[dict(text="Keep")],
        )
    )
    state, ctx, doc, _ = w.snapshot()
    assert ctx["panel_notes"] == {"Fig1a": "change"}
    links = lineage.graph(state, doc)
    assert not lineage.detect_drift(w, state, doc, links)
    for key, value in (
        ("raw_id", "input"),
        ("script_id", "clean"),
        ("table", "curve"),
        ("table", "prepared/curves.csv"),
        ("sample_id", "A"),
        ("panel", "Fig1a"),
    ):
        hit = lineage.impact(state, links, {key: value})
        assert hit["direct_panels"] == hit["locked_panels"] == ["Fig1a"]
    for name in ("raw/r.csv", "scripts/clean.py", "prepared/curves.csv"):
        (tmp_path / name).write_text("modified")
    assert [x["code"] for x in lineage.detect_drift(w, state, doc, links)] == [
        "raw_changed",
        "script_changed",
        "prepared_changed",
    ]


def test_unowned_files_and_links(tmp_path):
    guide = tmp_path / "AGENTS.md"
    guide.write_text("Personal")
    w = setup(tmp_path)
    assert guide.read_text() == "Personal"
    (tmp_path / "raw/linked").symlink_to(tmp_path / "raw/r.csv")
    old = w.state.read_bytes()
    for value in ("raw/linked", "raw/../scripts/clean.py", "/tmp/unknown"):
        args = deepcopy(register_args())
        args["raw"][0]["path"] = value
        with pytest.raises(ValueError):
            lineage.register(w, args)
        assert w.state.read_bytes() == old


def test_native_review_and_rollback(tmp_path, monkeypatch):
    import os
    import struct
    from sciplot_core.current import project
    from sciplot_core.plot_backends.managed import Renderer
    from sciplot_core.study import proposals as p, previews

    w = setup(tmp_path)
    with Renderer() as worker:

        def submit(**req):
            return p.propose(w, req, worker)["proposal_id"]

        first = submit(kind="create", **creation())
        assert not w.file.exists()
        p.accept(w, first)
        pdf, image = previews.sync(w, worker)["Fig1a"]
        assert pdf.startswith(b"%PDF") and struct.unpack(">II", image[16:24]) == (
            600,
            550,
        )
        next((w.meta / "cache").glob("*.png")).unlink()
        assert previews.sync(w, worker)["Fig1a"] == (pdf, image)
        assert worker.panels == 1
        old = w.file.read_bytes()
        edits = dict(Fig1a={"panel.size": "120x55"})
        a = submit(kind="adjust", edits=edits)
        b = submit(kind="adjust", edits=edits)
        assert p.artifact(w, p.load(w, a), "Fig1a", "before") == image
        w.focus(dict(lock="Fig1a"))
        with pytest.raises(ValueError, match="Locked"):
            p.accept(w, a)
        w.focus(dict(unlock="Fig1a"))
        original = os.replace

        def failed(source, dest):
            if dest == w.state:
                raise OSError("simulated")
            original(source, dest)

        with monkeypatch.context() as m:
            m.setattr(os, "replace", failed)
            with pytest.raises(OSError, match="simulated"):
                p.accept(w, a)
        assert old == w.file.read_bytes() and pdf == (tmp_path / "figures/Fig1a.pdf").read_bytes()
        p.accept(w, a)
        with pytest.raises(project.Conflict):
            p.accept(w, b)
        p.reject(w, b, "Please revise")
        assert w.snapshot()[1]["last_feedback"] == "Please revise"
        assert worker.stats() == dict(panels=3, worker_starts=1)
        grid = w.snapshot()[0]["grid"]
        grid[0]["title"] = "New"
        p.accept(w, submit(kind="grid", grid=grid))
        assert w.snapshot()[0]["grid"] == grid


def test_refuse_unreviewed_files(tmp_path):
    from sciplot_core.study import proposals as p

    w = setup(tmp_path)
    key = p.propose(w, dict(kind="create", **creation()))["proposal_id"]
    (w.proposals / key / "figures/Fig1a.pdf").write_bytes(b"new")
    with pytest.raises(ValueError, match="changed"):
        p.accept(w, key)
    assert not w.file.exists()


def test_cli_delivery_and_protocol(tmp_path):
    import json
    import os
    from pathlib import Path
    import subprocess
    from sciplot_core.study import handle

    w = setup(tmp_path)
    cmd = os.environ.get(
        "SCIPLOT_TEST_COMMAND", str(Path(__file__).resolve().parents[1] / "sciplot")
    )

    def cli(op, **kw):
        args = [
            cmd,
            "study",
            w.root,
            "--request",
            json.dumps(dict(op=op, **kw)),
            "--json",
        ]
        return json.loads(subprocess.check_output(args))

    cli("register", **register_args())
    first = cli("propose", kind="create", **creation())
    cli("accept", proposal_id=first["proposal_id"])
    view = cli("brief")
    assert view["grid"][0]["panels"][0]["status"] == "ok"
    assert view["samples"]["A"]["count"] == 1
    assert cli("deliver")["verified"] == 1
    assert handle(w.root, dict(op="deliver", tiff=True))["verified"] == 1

    def msg(i, method, **args):
        return json.dumps(dict(id=i, method=method, jsonrpc="2.0", params=args)).encode()

    raw = msg(1, "tools/list")
    frame = f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw
    body = msg(
        2,
        "tools/call",
        name="sciplot_panel_inspect",
        arguments=dict(panel="Fig1a", watch=dict(s1=[{"i": 1}])),
    )
    out = subprocess.check_output([cmd, "mcp", w.root], input=frame + body + b"\n")
    hdr, data = out.split(b"\r\n\r\n", 1)
    size = int(hdr.split(b":")[1])
    tools = json.loads(data[:size])["result"]["tools"]
    assert len(tools) == 13 and {"sciplot_study_rebuild", "sciplot_study_init"} <= {
        t["name"] for t in tools
    }
    assert [
        t["name"] for t in tools if t.get("_meta", {}).get("ui", {}).get("visibility") == ["app"]
    ] == ["sciplot_app"]
    assert json.loads(data[size:])["result"]["structuredContent"]["watch"]["s1"] == [[1, 1, 5]]


def test_revise_and_append(tmp_path):
    from sciplot_core.study import handle

    w = setup(tmp_path)

    def apply(kind, **kw):
        obj = handle(tmp_path, dict(op="propose", kind=kind, **kw))
        handle(tmp_path, dict(op="accept", proposal_id=obj["proposal_id"]))
        return obj["panels"]

    apply("create", **creation())
    args = creation()
    args["figures"][0]["name"] = "Fig1b"
    apply("create", **args, grid_target="SI")
    assert set(apply("revise", profiles=[dict(sample_id="A", color="#112233")])) == {
        "Fig1a",
        "Fig1b",
    }
    table = w.root / "prepared/curves.csv"
    table.write_text(table.read_text().replace("2,7", "2,6"))
    assert handle(tmp_path, {})["drift"][0]["code"] == "prepared_changed"
    assert "source" in apply("revise", refresh=[dict(table="curve")])["Fig1a"]["change_kinds"]
    assert not handle(tmp_path, {})["drift"]


def test_sidecar_grid_and_feedback(tmp_path):
    import json
    from threading import Thread
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    from sciplot_core.study.server import Sidecar

    setup(tmp_path)
    with Sidecar(tmp_path) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def api(route, data=None, **headers):
            req = Request(
                server.url + "/api/" + route,
                headers={"Content-Type": "application/json", **headers},
                data=None if data is None else json.dumps(data).encode(),
            )
            with urlopen(req, timeout=5) as res:
                return json.load(res)

        try:
            with urlopen(server.url, timeout=5) as page:
                assert b'type="module"' in page.read()
            with pytest.raises(HTTPError) as err:
                api("state", Host="other.example")
            assert err.value.code == 403
            current = api("state")
            grid = current["grid"]
            grid[0]["title"] = "Updated"
            with pytest.raises(HTTPError) as err:
                api("grid", dict(grid=grid))
            assert err.value.code == 409
            proposal = api("grid", dict(grid=grid, study_epoch=current["study_epoch"]))
            key = proposal["proposal_id"]
            assert api("state")["reviews"][0]["before_grid"][0]["title"] == "Figure 1"
            api(
                "proposal/" + key + "/reject",
                dict(reason="Keep", study_epoch=current["study_epoch"]),
            )
            assert api("state")["context"]["last_feedback"] == "Keep"
        finally:
            server.shutdown()
            thread.join()
