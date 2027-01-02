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
        b = submit(kind="adjust", edits=edits, base_generation=w.document()[1])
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
        arguments=dict(panel="Fig1a", watch={"layer:main:A": [{"i": 1}]}),
    )
    out = subprocess.check_output([cmd, "mcp", w.root], input=frame + body + b"\n")
    hdr, data = out.split(b"\r\n\r\n", 1)
    size = int(hdr.split(b":")[1])
    tools = json.loads(data[:size])["result"]["tools"]
    assert len(tools) == 23 and {
        "sciplot_study_preflight",
        "sciplot_study_discover",
        "sciplot_raw_inspect",
        "sciplot_study_milestone",
        "sciplot_study_rebuild",
        "sciplot_study_init",
        "sciplot_domain_save",
        "sciplot_manuscript_ledger",
        "sciplot_statistical_summary",
        "sciplot_panel_recipe",
        "sciplot_proposal_preview",
    } <= {t["name"] for t in tools}
    assert [
        t["name"] for t in tools if t.get("_meta", {}).get("ui", {}).get("visibility") == ["app"]
    ] == ["sciplot_app"]
    assert json.loads(data[size:])["result"]["structuredContent"]["watch"]["layer:main:A"] == [
        [1, 1, 5]
    ]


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


def test_create_tracks_upstream_files_and_owns_only_declared_outputs(tmp_path):
    from sciplot_core.current import project
    from sciplot_core.study import handle

    w = setup(tmp_path)
    guide = tmp_path / "AGENTS.md"
    guide.write_text(guide.read_text() + "\nLocal instructions.\n")
    external = tmp_path / "figures/diagram.svg"
    external.write_text("other")
    w.init()
    assert guide.read_text().endswith("Local instructions.\n")
    lineage.register(w, register_args())
    proposal = handle(tmp_path, dict(op="propose", kind="create", **creation()))
    raw = tmp_path / "raw/r.csv"
    raw.write_text("changed")
    with pytest.raises(project.Conflict, match="r.csv"):
        handle(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    raw.write_text("raw")
    handle(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    assert external.read_text() == "other"
    pdf = tmp_path / "figures/Fig1a.pdf"
    pdf.write_bytes(b"editor version")
    w.file.rename(tmp_path / "temporarily-unavailable")
    with pytest.raises(project.Conflict, match="missing"):
        handle(tmp_path, dict(op="sync"))
    assert pdf.read_bytes() == b"editor version"


def test_unpacked_project_roundtrips_nested_named_table_and_plate(tmp_path):
    from zipfile import ZipFile
    from sciplot_core.study import handle

    w = setup(tmp_path / "original")
    config = creation()
    folder = w.root / "prepared/run"
    folder.mkdir()
    (w.root / "prepared/curves.csv").rename(folder / "curves.csv")
    config["paper"]["tables"]["curve"]["source"] = "prepared/run/curves.csv"
    for req in (
        dict(kind="create", **config),
        dict(kind="compose", group="Fig1", cells=[dict(kind="panel", panel="Fig1a", row=1, col=2)]),
    ):
        proposal = handle(w.root, dict(op="propose", **req))
        handle(w.root, dict(op="accept", proposal_id=proposal["proposal_id"]))
    data = folder / "curves.csv"
    data.write_text(
        "\n".join(
            row + (",extra" if i == 0 else ",1")
            for i, row in enumerate(data.read_text().splitlines())
        )
        + "\n"
    )
    assert handle(w.root, dict(op="rebuild"))["status"] == "current"
    root = tmp_path / "collaboration"
    original = handle(w.root, dict(op="export", archive=True))
    with ZipFile(original["path"]) as package:
        package.extractall(root)
    handle(root, dict(op="init"))
    restored = Study(root).snapshot()[0]
    assert not handle(root, dict(op="brief"))["drift"]
    assert restored["grid"] == w.snapshot()[0]["grid"]
    assert restored["tables"] == w.snapshot()[0]["tables"]
    handle(root, dict(op="propose", kind="adjust", edits={"Fig1a": {"panel.size": "60x55"}}))
    copy = handle(root, dict(op="export", archive=True))
    assert copy["plates"] == 1
    with ZipFile(copy["path"]) as package:
        assert package.read("prepared/run/curves.csv") == (folder / "curves.csv").read_bytes()
        assert {"plates/Figure1.pdf", "plates/Figure1.svg"} <= set(package.namelist())
    extracted = root / "prepared/run/curves.csv"
    extracted.write_text(extracted.read_text().replace("A,2,7", "A,2,9"))
    assert handle(root, dict(op="brief"))["drift"][0]["code"] == "prepared_changed"
