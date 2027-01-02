"""Study 3.0 acceptance on synthetic, independently prepared tensile measurements."""

from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pymupdf
import pytest

from sciplot_core.current import figure, project
from sciplot_core.study import Study, brief, handle, preflight
from sciplot_core.study.server import Sidecar

pytestmark = pytest.mark.usefixtures("study_home")

ROOT = Path(__file__).resolve().parents[1]
CLI = Path(os.environ.get("SCIPLOT_TEST_COMMAND", ROOT / "sciplot"))
NAMES = ["Fig1a", "Fig1b", "Fig1c"]
PANELS = {
    name: dict(name=name, rule_id="tensile_curve", table="curves", panel_size="60x55")
    for name in NAMES[:2]
}
PANELS["Fig1c"] = dict(
    name="Fig1c",
    table="stats",
    rule_id="tensile_strength",
    review_with="Fig1a",
    panel_size="60x55",
)
CREATE = dict(
    kind="create",
    title="Initial figures",
    agent="client",
    paper=dict(
        samples={
            "A": dict(color="#315b78", marker="circle"),
            "B": dict(color="#c75330", marker="square"),
        },
        tables={
            k: dict(source=f"prepared/{k}.csv", layout="records", samples=["A", "B"])
            for k in ("curves", "stats")
        },
    ),
    figures=list(PANELS.values()),
)
ADJUST = dict(
    kind="adjust",
    title="Review B",
    edits={
        "Fig1b": {
            "panel.size": "120x55",
            "panel.reference_lines": [dict(axis="x", value=1.5, line_style="dashed")],
        }
    },
)


def op(root, operation, **body):
    return handle(root, dict(op=operation, **body))


def command(root, operation, **body):
    return [
        CLI,
        "study",
        root,
        "--request",
        json.dumps(dict(op=operation, **body)),
        "--json",
    ]


def cli(root, operation, **body):
    return json.loads(subprocess.check_output(command(root, operation, **body), timeout=45))


def seed(root):
    op(root, "init", title="Tensile series")
    assert all(
        (root / name).is_dir() for name in ("raw", "scripts", "prepared", "figures", "delivery")
    )
    assert len((root / "AGENTS.md").read_text().splitlines()) < 40
    (root / "raw/tensile.csv").write_text("id,extension,value\nA,1,4\nB,1,5\n")
    (root / "scripts/clean.py").write_text("# verified offline\n")
    op(
        root,
        "register",
        raw=[dict(id="test", path="raw/tensile.csv", kind="tensile")],
        scripts=[
            dict(
                id="prep",
                path="scripts/clean.py",
                inputs=["test"],
                outputs=["prepared/curves.csv", "prepared/stats.csv"],
            )
        ],
    )
    (root / "prepared/curves.csv").write_text(
        "Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nA,1,4\nA,2,8\nB,0,0\nB,1,5\nB,2,12\n"
    )
    (root / "prepared/stats.csv").write_text(
        "Sample,Statistic,Tensile strength (MPa)\n"
        + "".join(
            f"{sid},{stat},{x}\n"
            for sid, v in (("A", 8), ("B", 12))
            for stat, x in (
                ("value", v - 1),
                ("value", v),
                ("value", v + 1),
                ("sd", 1),
                ("mean", v),
            )
        )
    )
    return op(root, "propose", **CREATE)


@pytest.fixture
def paper(tmp_path):
    entry = seed(tmp_path)
    op(tmp_path, "accept", proposal_id=entry["proposal_id"])
    return tmp_path


def fingerprint(root):
    files = [root / "Paper.sciplot", *sorted((root / "figures").glob("*.pdf"))]
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in files}


def change_curve(root):
    path = root / "prepared/curves.csv"
    path.write_text(path.read_text().replace("A,2,8", "A,2,7"))


def test_five_layers_and_native_audits(tmp_path):
    entry = seed(tmp_path)
    key = entry["proposal_id"]
    source = tmp_path / "Paper.sciplot"
    assert not source.exists() and not list((tmp_path / "figures").iterdir())
    assert op(tmp_path, "brief")["pending_proposals"][0]["proposal_id"] == key
    adopted = op(tmp_path, "accept", proposal_id=key)
    doc, gen = project.read(source)
    assert gen == entry["generation"] == adopted["generation"]
    assert [f["name"] for f in doc["figures"]] == NAMES
    assert [p for p in tmp_path.rglob("*.sciplot") if p.is_file()] == [source]
    for f in doc["figures"]:
        name = f["name"]
        receipt = entry["panels"][name]["receipt"]
        assert receipt["scientific_audit"] == receipt["publication_qa"] == "passed"
        assert receipt["ir_hash"] == figure.compile_plot(f)["ir_hash"]
        pdf = tmp_path / "figures" / (name + ".pdf")
        assert sha256(pdf.read_bytes()).hexdigest() == receipt["pdf_sha256"]
        png = tmp_path / ".sciplot/cache" / (receipt["pdf_sha256"] + ".png")
        assert struct.unpack(">II", png.read_bytes()[16:24]) == (600, 550)
    assert not op(tmp_path, "brief")["drift"]


def test_drift_impact_and_statistics(paper):
    raw, script = paper / "raw/tensile.csv", paper / "scripts/clean.py"
    for file, code, status in (
        (raw, "raw_changed", "stale_upstream"),
        (script, "script_changed", "stale_script"),
    ):
        old = file.read_bytes()
        file.write_bytes(old + b"\n")
        (issue,) = op(paper, "brief")["drift"]
        assert (
            issue["code"] == code
            and issue["status"] == status
            and issue["actual"] != issue["expected"]
        )
        assert issue["affected_scripts"] == ["prep"]
        assert issue["prepared_paths"] == ["prepared/curves.csv", "prepared/stats.csv"]
        assert issue["affected_tables"] == ["curves", "stats"]
        assert issue["direct_panels"] == NAMES and issue["review_panels"] == ["Fig1c"]
        file.write_bytes(old)
    hit = op(paper, "impact", table="curves")
    assert hit["direct_panels"] == NAMES[:2] and hit["review_panels"] == ["Fig1c"]
    change_curve(paper)
    assert op(paper, "brief")["drift"][0]["code"] == "prepared_changed"
    op(paper, "context", lock="Fig1c")
    with pytest.raises(ValueError, match="Fig1c") as err:
        op(paper, "propose", kind="revise", refresh=[dict(table="curves")])
    assert err.value.reason_code == "panel_locked"
    op(paper, "context", unlock="Fig1c")
    fresh = op(paper, "propose", kind="revise", refresh=[dict(table="curves")])
    assert fresh["review_panels"] == ["Fig1c"]
    op(paper, "accept", proposal_id=fresh["proposal_id"])
    (issue,) = op(paper, "brief")["drift"]
    assert (issue["code"], issue["name"]) == ("statistics_pending", "Fig1c")
    with pytest.raises(ValueError):
        op(paper, "deliver")
    checked = op(paper, "propose", kind="revise", refresh=[dict(table="stats", review=True)])
    op(paper, "accept", proposal_id=checked["proposal_id"])
    assert not op(paper, "brief")["drift"]


def test_locked_panels_block_refresh_and_edit(paper):
    op(paper, "context", lock="Fig1a")
    assert op(paper, "impact", raw_id="test")["locked_panels"] == ["Fig1a"]
    before = fingerprint(paper)
    change_curve(paper)
    for req in (
        dict(kind="adjust", edits={"Fig1a": {"s1.line_width_pt": 1.2}}),
        dict(kind="revise", refresh=[dict(table="curves")]),
        dict(kind="revise", profiles=[dict(sample_id="A", color="#000000")]),
    ):
        with pytest.raises(ValueError, match="Fig1a") as err:
            op(paper, "propose", **req)
        assert err.value.reason_code == "panel_locked"
    assert not op(paper, "brief")["pending_proposals"]
    proposal = op(paper, "propose", **ADJUST)
    assert list(proposal["panels"]) == ["Fig1b"]
    assert before == fingerprint(paper)


def test_concurrent_proposals_generation_conflict(paper):
    before = fingerprint(paper)
    gen = op(paper, "brief")["generation"]
    alt = dict(kind="adjust", base_generation=gen, edits={"Fig1b": {"panel.size": "60x110"}})
    with subprocess.Popen(
        command(paper, "propose", base_generation=gen, **ADJUST), stdout=subprocess.PIPE
    ) as proc:
        second = cli(paper, "propose", **alt)
        first = json.loads(proc.communicate(timeout=45)[0])
        assert proc.returncode == 0
    assert first["base_generation"] == second["base_generation"]
    assert len(op(paper, "brief")["pending_proposals"]) == 2
    assert before == fingerprint(paper)
    accepted = cli(paper, "accept", proposal_id=first["proposal_id"])
    assert accepted["generation"] != first["base_generation"]
    saved = fingerprint(paper)
    assert saved != before and saved["Fig1a.pdf"] == before["Fig1a.pdf"]
    failure = subprocess.run(
        command(paper, "accept", proposal_id=second["proposal_id"]),
        capture_output=True,
        timeout=30,
    )
    assert failure.returncode == 1
    assert json.loads(failure.stdout)["reason_code"] == "project_conflict"
    assert saved == fingerprint(paper)


def test_new_process_handoff_and_exact_resize(paper):
    note = "改成 120x55 并加 x=1.5 参考虚线"
    op(
        paper,
        "context",
        selected_panel="Fig1b",
        note=note,
        decisions=[dict(text="Keep palette")],
    )
    view = cli(paper, "brief")
    assert view["context"]["selected_panel"] == "Fig1b"
    assert view["context"]["panel_notes"] == {"Fig1b": note}
    assert view["pinned_decisions"][0]["text"] == "Keep palette"
    assert view["samples"]["A"]["count"] == 3 and "datasets" not in json.dumps(view)
    proposal = cli(paper, "propose", base_generation=view["generation"], **ADJUST)
    info = proposal["panels"]["Fig1b"]
    assert info["change_kinds"] == ["presentation"]
    assert {"panel.reference_lines", "panel.size"} <= {v["field"] for v in info["changes"]}
    cli(paper, "accept", proposal_id=proposal["proposal_id"])
    slot = cli(paper, "status")["grid"][0]["panels"][1]
    assert slot["span"] == 2 and slot["panel_size"] == "120x55"
    with pymupdf.open(paper / "figures/Fig1b.pdf") as pdf:
        rect = pdf[0].rect
        assert [s * 25.4 / 72 for s in [rect.width, rect.height]] == pytest.approx(
            [120, 55], abs=0.001
        )
    assert (
        project.read(paper / "Paper.sciplot")[0]["figures"][1]["spec"]["views"][0]["decorations"][
            0
        ]["value"]
        == 1.5
    )


def test_mcp_stdio_tools(paper):
    pins = op(
        paper,
        "context",
        selected_panel="Fig1a",
        note="note",
        add_pin=dict(x=0.5, y=0.4, text="tick"),
    )["context"]["panel_pins"]
    calls = [
        (
            "initialize",
            dict(
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo=dict(name="test", version="1"),
            ),
        ),
        ("tools/list", {}),
        ("ping", {}),
        ("tools/call", dict(name="sciplot_study_brief", arguments={})),
        ("tools/call", dict(name="sciplot_study_propose", arguments=ADJUST)),
        (
            "tools/call",
            dict(name="sciplot_study_impact", arguments=dict(raw_id="test")),
        ),
        ("tools/call", dict(name="sciplot_rules_catalog", arguments={})),
        (
            "tools/call",
            dict(
                name="sciplot_panel_inspect",
                arguments=dict(panel="Fig1b", watch={"layer:main:A": [{"i": 1}]}),
            ),
        ),
    ]
    items = [
        dict(jsonrpc="2.0", id=i, method=m, params=params) for i, (m, params) in enumerate(calls)
    ]
    items.insert(1, dict(jsonrpc="2.0", method="notifications/initialized"))
    raw = b"".join((json.dumps(r) + "\n").encode() for r in items)
    out = subprocess.check_output([CLI, "mcp", paper], input=raw, timeout=45)
    responses = [json.loads(row) for row in out.splitlines()]
    assert len(responses) == len(calls)
    assert all(r["jsonrpc"] == "2.0" and r["id"] == i for i, r in enumerate(responses))
    init, listing, ping, *results = [r["result"] for r in responses]
    assert init["protocolVersion"] == "2025-06-18" and "tools" in init["capabilities"]
    assert ping == {}
    assert sorted(tool["name"] for tool in listing["tools"]) == [
        "sciplot_app",
        "sciplot_domain_save",
        "sciplot_manuscript_ledger",
        "sciplot_open_workbench",
        "sciplot_panel_crop",
        "sciplot_panel_inspect",
        "sciplot_panel_recipe",
        "sciplot_proposal_preview",
        "sciplot_raw_inspect",
        "sciplot_rules_catalog",
        "sciplot_statistical_summary",
        "sciplot_study_brief",
        "sciplot_study_discover",
        "sciplot_study_impact",
        "sciplot_study_init",
        "sciplot_study_list",
        "sciplot_study_milestone",
        "sciplot_study_preflight",
        "sciplot_study_propose",
        "sciplot_study_rebuild",
        "sciplot_study_register",
        "sciplot_study_switch",
        "sciplot_table_inspect",
    ]
    assert all(t["inputSchema"]["type"] == "object" for t in listing["tools"])
    assert all(not v["isError"] and v["content"][0]["type"] == "text" for v in results)
    view, pending, impact, rules, info = [v["structuredContent"] for v in results]
    text, proposal, links, index, panel = [json.loads(v["content"][0]["text"]) for v in results]
    resolved = text["context"]["panel_pins"]["Fig1a"][0]["resolved_target"]
    assert resolved["target"] == "panel" and resolved["config"]["panel_size"] == "60x55"
    pins["Fig1a"][0]["resolved_target"] = resolved
    assert text["context"]["panel_pins"] == pins
    assert text["context"]["panel_notes"] == {"Fig1a": "note"}
    assert text["generation"] == view["generation"]
    assert proposal["proposal_id"] == pending["proposal_id"]
    assert links == impact and len(index["domains"]) == 7
    assert all(panel[k] == info[k] for k in ("panel", "size_mm", "targets", "watch"))
    assert set(panel["layers"]) == set(info["layers"]) and set(panel["axes"]) == set(info["axes"])
    assert len(json.dumps(panel)) < len(json.dumps(info))
    assert "axes" in info and "layers" in info and not {"pins", "properties"} & info.keys()
    assert "multi_view" in index["hint"]
    assert "grid" not in view and pending["layout_ok"]
    assert view["context"]["panel_pins"] == pins and view["context"]["panel_notes"] == {
        "Fig1a": "note"
    }
    assert view["figure_count"] == 3 and pending["status"] == "pending"
    assert impact["direct_panels"] == NAMES and sum(rules["domains"].values()) == 57
    assert index == rules
    assert info["watch"]["layer:main:A"] == [[1, 1, 4]]


def test_loopback_sse_and_external_proposal(paper):
    with Sidecar(paper, port=0) as server:
        assert server.server_address[0] == "127.0.0.1"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(path, data=None, **headers):
            return urlopen(
                Request(
                    server.url + "/api/" + path,
                    headers={"Content-Type": "application/json", **headers},
                    data=json.dumps(dict(data, study_epoch=server.study_epoch)).encode()
                    if data is not None
                    else None,
                ),
                timeout=10,
            )

        def api(*args):
            with request(*args) as res:
                return json.load(res)

        def png(path):
            with request(path) as res:
                data = res.read()
                assert res.headers["Content-Type"] == "image/png" and data.startswith(b"\x89PNG")
                return struct.unpack(">II", data[16:24])

        try:
            assert api("state")["figure_count"] == 3
            assert api("state")["history"] == []
            assert api("state")["grid_hash"] == project.digest(
                json.loads((paper / ".sciplot/study.json").read_bytes())["grid"]
            )
            with pytest.raises(HTTPError) as err:
                api("grid", dict(grid=[], base_grid_hash="obsolete"))
            assert err.value.code == 409
            base = api("state")
            edit = dict(
                base_generation=base["generation"],
                base_grid_hash=base["grid_hash"],
                group="Fig1",
                cells=[dict(row=2, col=4, kind="panel", panel="Fig1a")],
            )
            saved = api("plate", edit)
            with pytest.raises(HTTPError) as err:
                api("plate", edit)
            assert err.value.code == 409
            assert not api("state")["reviews"]
            undo = api("plate", dict(edit, base_grid_hash=saved["grid_hash"], cells=[]))
            assert undo["grid_hash"] == base["grid_hash"]
            with request("svg/Fig1a.svg") as vector:
                assert vector.headers["Content-Type"] == "image/svg+xml"
                assert b'id="axes"' in vector.read()
            assert png("preview/Fig1a.png") == (600, 550)
            with pytest.raises(HTTPError) as err:
                request("detail/Fig1a.png")
            assert err.value.code == 404
            with pytest.raises(HTTPError) as err:
                request("context", dict(lock="Fig1a"), Origin="https://other.example")
            assert err.value.code == 403 and not api("state")["locked_panels"]
            api("context", dict(selected_panel="Fig1b", note="More width"))
            assert op(paper, "brief")["context"]["panel_notes"]["Fig1b"] == "More width"
            assert api("state")["context"]["panel_notes"] == {"Fig1b": "More width"}
            assert (
                api("context", dict(selected_panel="Fig1b", note=""))["context"]["panel_notes"]
                == {}
            )
            with request("events") as events:
                assert events.headers["Content-Type"] == "text/event-stream"
                assert events.readline() == b"data: ready\n" and events.readline() == b"\n"
                obj = cli(paper, "propose", **ADJUST)
                assert events.readline() == b"data: change\n"
            key = obj["proposal_id"]
            assert api("state")["reviews"][0]["proposal_id"] == key
            path = "proposal/" + key + "/"
            assert png(path + "before/Fig1b.png") == (600, 550)
            assert png(path + "after/Fig1b.png") == (1200, 550)
            assert api(path + "accept", {})["status"] == "accepted"
            view = api("state")
            (item,) = view["history"]
            assert item["panels"] == ["Fig1b"] and item["title"] == ADJUST["title"]
            endpoint = f"history/{item['id']}"
            diff = api(endpoint + "/diff/Fig1b")
            assert diff["before_size"] == "60x55" and diff["after_size"] == "120x55"
            assert diff["changes"] == obj["panels"]["Fig1b"]["changes"]
            cache = paper / ".sciplot" / "cache" / f"hist-{item['id']}-Fig1b.png"
            assert not cache.exists()
            assert png(endpoint + "/preview/Fig1b.png") == (600, 550)
            stamp = cache.stat().st_mtime_ns
            assert png(endpoint + "/preview/Fig1b.png") == (600, 550)
            assert cache.stat().st_mtime_ns == stamp
            with pytest.raises(HTTPError):
                api("history/unknown/diff/Fig1b")
            url = endpoint + "/rollback"
            with pytest.raises(HTTPError) as err:
                api(url, dict(base_generation="stale"))
            assert err.value.code == 409
            with pytest.raises(HTTPError) as err:
                api(url, dict(base_generation=view["generation"], base_grid_hash="stale"))
            assert err.value.code == 409
            undo = api(
                url, dict(base_generation=view["generation"], base_grid_hash=view["grid_hash"])
            )
            assert undo["kind"] == "rollback" and not api("state")["reviews"][0]["stale"]
            assert undo["generation"] == obj["base_generation"]
            assert api("state")["generation"] == view["generation"]
            assert api("proposal/" + undo["proposal_id"] + "/reject", {})["status"] == "rejected"
            assert png("preview/Fig1b.png") == (1200, 550)
            with request("pdf/Fig1b.pdf") as res:
                assert res.read() == (paper / "figures/Fig1b.pdf").read_bytes()
            assert api("lock", dict(panel="Fig1b", locked=True))["locked_panels"] == ["Fig1b"]
        finally:
            server.shutdown()
            thread.join()


def test_delivery_verify_and_native_sources(paper):
    report = cli(paper, "deliver", output_dir="delivery", tiff=False)
    dest = paper / "delivery"
    assert report["verified"] == 3
    assert {p.stem for p in (dest / "figures").glob("*.pdf")} == set(NAMES)
    for file in ("source-data.xlsx", "internal/trace.xlsx", "manifest.json"):
        assert (dest / file).stat().st_size > 0
    from sciplot_core.study.exports import receipt

    verified = receipt(dest, report["manifest_sha256"])
    assert len(verified["panels"]) == 3
    w = Study(paper)
    assert brief(w, sidebar=True)["preflight"]["review"]["current"]
    pdf = dest / "proof.pdf"
    assert preflight.proof(w) == pdf.read_bytes()
    pdf.write_bytes(b"changed")
    with pytest.raises(ValueError, match="PDF"):
        preflight.proof(w)
    study = ROOT / "src/sciplot_core/study"
    files = [p for p in study.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    from development.style_samples import examples, render

    samples = {study / "ui" / f"sample-{key}.png" for key, _, _ in examples()}
    assert {p for p in files if p.suffix not in {".py", ".js", ".css", ".html"}} == samples
    render(paper)
    for path in samples:
        assert (paper / path.name).read_bytes() == path.read_bytes()
    assert not (study / "ui/package.json").exists()
    for folder in ("src", "development", "skill", "checks"):
        for path in (ROOT / folder).rglob("*"):
            if (
                path.suffix in (".py", ".js", ".css", ".html", ".cjs", ".json", ".md")
                and path.is_file()
            ):
                content = path.read_text().lower()
                assert "pa" + "6" not in content and "weight " + "reduction" not in content, path


def test_renew_adjustment_after_disjoint_accept(paper):
    a = op(paper, "propose", **ADJUST)
    b = op(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}})
    key = b["proposal_id"]
    result = op(paper, "accept", proposal_id=a["proposal_id"])
    assert result["renewed"] == [key]
    fresh = next(p for p in op(paper, "proposals")["proposals"] if p["proposal_id"] == key)
    assert fresh["status"] == "pending" and fresh["base_generation"] == result["generation"]
    assert (
        fresh["generation"] != b["generation"]
        and fresh["panels"]["Fig1a"]["receipt"]["publication_qa"] == "passed"
    )
    op(paper, "accept", proposal_id=key)
    assert not op(paper, "brief")["pending_proposals"]
    assert all(s["span"] == 2 for s in op(paper, "brief")["grid"][0]["panels"][:2])


def test_renewal_does_not_cross_a_new_lock(paper):
    a = op(paper, "propose", **ADJUST)
    b = op(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}})
    op(paper, "context", lock="Fig1a")
    assert not op(paper, "accept", proposal_id=a["proposal_id"])["renewed"]
    with pytest.raises(project.Conflict):
        op(paper, "accept", proposal_id=b["proposal_id"])


def test_history_roundtrip_and_late_lock(paper):
    original = (paper / "Paper.sciplot").read_bytes()
    change = op(paper, "propose", **ADJUST)
    op(paper, "accept", proposal_id=change["proposal_id"])
    (item,) = op(paper, "history")["history"]
    assert item["created_at"] and item["panels"] == ["Fig1b"]
    saved = fingerprint(paper)
    undo = op(paper, "rollback", history_id=item["id"])
    assert undo["panels"]["Fig1b"]["after_size"] == "60x55"
    assert fingerprint(paper) == saved
    op(paper, "context", lock="Fig1b")
    with pytest.raises(ValueError, match="Locked panels"):
        op(paper, "accept", proposal_id=undo["proposal_id"])
    assert op(paper, "history")["history"] == [item]
    assert fingerprint(paper) == saved
    op(paper, "context", unlock="Fig1b")
    op(paper, "accept", proposal_id=undo["proposal_id"])
    assert (paper / "Paper.sciplot").read_bytes() == original
    assert fingerprint(paper)["Fig1b.pdf"] != saved["Fig1b.pdf"]
    redo = op(paper, "rollback", history_id=op(paper, "history")["history"][0]["id"])
    assert redo["generation"] == change["generation"]
    op(paper, "accept", proposal_id=redo["proposal_id"])
    assert fingerprint(paper)["Paper.sciplot"] == saved["Paper.sciplot"]


def test_history_pruning_grid_and_invalid_snapshots(paper):
    grid = [dict(id="Fig1", title="Main", panels=NAMES.copy())]
    for index in range(16):
        grid[0]["panels"].reverse()
        change = op(paper, "propose", kind="grid", title=str(index), grid=grid)
        op(paper, "accept", proposal_id=change["proposal_id"])
        if index == 0:
            first = op(paper, "history")["history"][0]["id"]
            (paper / ".sciplot/history" / (first + ".sciplot")).unlink()
    rows = op(paper, "history")["history"]
    assert [entry["title"] for entry in rows] == [str(i) for i in range(15, 0, -1)]
    folder = paper / ".sciplot/history"
    assert {f.stem for f in folder.glob("*.sciplot")} == {r["id"] for r in rows}
    key = rows[0]["id"]
    undo = op(paper, "rollback", history_id=key)
    assert undo["before_grid"] == grid and undo["grid"][0]["panels"] == NAMES[::-1]
    op(paper, "accept", proposal_id=undo["proposal_id"])
    assert op(paper, "brief")["grid"][0]["panels"][0]["name"] == NAMES[-1]
    for invalid in (first, "../Paper", None):
        with pytest.raises(ValueError, match="expired"):
            op(paper, "rollback", history_id=invalid)
    snapshot = folder / (key + ".sciplot")
    snapshot.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="Unsupported"):
        op(paper, "rollback", history_id=key)
    snapshot.unlink()
    snapshot.symlink_to(paper / "Paper.sciplot")
    with pytest.raises(ValueError, match="Linked"):
        op(paper, "rollback", history_id=key)


def test_undo_append_reviews_removal_and_preserves_external_edits(paper):
    config = CREATE["paper"]
    change = op(
        paper,
        "propose",
        kind="create",
        figures=[dict(PANELS["Fig1a"], name="Extra")],
        paper=dict(config, tables={"curves": config["tables"]["curves"]}),
    )
    op(paper, "accept", proposal_id=change["proposal_id"])
    item = op(paper, "history")["history"][0]
    op(paper, "context", selected_panel="Extra", lock="Extra")
    with pytest.raises(ValueError, match="Locked"):
        op(paper, "rollback", history_id=item["id"])
    op(paper, "context", unlock="Extra")
    undo = op(paper, "rollback", history_id=item["id"])
    assert undo["panels"]["Extra"]["change_kinds"] == ["removed"]
    path = paper / "figures/Extra.pdf"
    pdf = path.read_bytes()
    path.write_bytes(b"modified")
    with pytest.raises(project.Conflict, match="Extra 的 PDF 已变化"):
        op(paper, "accept", proposal_id=undo["proposal_id"])
    path.write_bytes(pdf)
    op(paper, "accept", proposal_id=undo["proposal_id"])
    assert not path.exists() and op(paper, "brief")["context"]["selected_panel"] is None
    redo = op(paper, "rollback", history_id=op(paper, "history")["history"][0]["id"])
    op(paper, "accept", proposal_id=redo["proposal_id"])
    assert path.is_file()


def test_history_and_publication_are_atomic(paper, monkeypatch):
    change = op(paper, "propose", **ADJUST)
    original = fingerprint(paper)
    replace = os.replace

    def interrupted(src, dest):
        if dest == paper / "Paper.sciplot":
            raise OSError("interrupted")
        replace(src, dest)

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        op(paper, "accept", proposal_id=change["proposal_id"])
    assert fingerprint(paper) == original
    assert op(paper, "history")["history"] == []
    assert not list((paper / ".sciplot/history").iterdir())
    assert op(paper, "brief")["pending_proposals"][0]["proposal_id"] == change["proposal_id"]


def test_rollback_does_not_overwrite_or_recertify_prepared_data(paper):
    original = (paper / "Paper.sciplot").read_bytes()
    path = paper / "prepared/curves.csv"
    change_curve(paper)
    current = path.read_bytes()
    refresh = op(paper, "propose", kind="revise", refresh=[dict(table="curves")])
    op(paper, "accept", proposal_id=refresh["proposal_id"])
    entry = op(paper, "history")["history"][0]
    undo = op(paper, "rollback", history_id=entry["id"])
    assert "prepared_changed" in {row["code"] for row in undo["warnings"]}
    path.write_bytes(current + b"\n")
    with pytest.raises(project.Conflict, match="curves.csv"):
        op(paper, "accept", proposal_id=undo["proposal_id"])
    path.write_bytes(current)
    op(paper, "accept", proposal_id=undo["proposal_id"])
    assert (paper / "Paper.sciplot").read_bytes() == original
    assert path.read_bytes() == current
    assert op(paper, "brief")["drift"][0]["code"] == "prepared_changed"
    with pytest.raises(ValueError, match="drift"):
        op(paper, "deliver")


def test_pin_contract_and_resolution(paper):
    def edit(**change):
        return op(paper, "context", selected_panel="Fig1b", **change)["context"]["panel_pins"]

    assert op(paper, "brief")["context"]["panel_pins"] == {}
    for x in [-1, 1.1, True, "1"]:
        with pytest.raises(ValueError, match="coordinates"):
            edit(add_pin=dict(x=x, y=0, text="edge"))
    with pytest.raises(ValueError, match="target"):
        edit(add_pin=dict(x=0, y=1, text="edge", target="script"))
    (pin,) = edit(add_pin=dict(x=0, y=1, text="edge", target="panel"))["Fig1b"]
    assert pin["target"] == "panel"
    assert pin["created_at"]
    assert edit(update_pin=dict(id=pin["id"], text="fix"))["Fig1b"] == [dict(pin, text="fix")]
    assert edit(remove_pin=pin["id"]) == {}
    with pytest.raises(ValueError, match="Unknown pin"):
        edit(remove_pin=pin["id"])
    edit(add_pin=dict(x=1, y=0, text="right"))
    assert edit(clear_pins=True) == {}
    pins = edit(note="height", add_pin=dict(x=0.2, y=0.7, text="line"))
    op(paper, "context", selected_panel="Fig1a", note="stay")
    proposal = op(paper, "propose", **ADJUST)
    op(paper, "reject", proposal_id=proposal["proposal_id"])
    current = op(paper, "brief")["context"]["panel_pins"]
    assert current["Fig1b"][0].pop("resolved_target")["target"] == "panel"
    assert current == pins
    proposal = op(paper, "propose", **ADJUST)
    assert op(paper, "accept", proposal_id=proposal["proposal_id"])["resolved_annotations"] == 2
    ctx = op(paper, "brief")["context"]
    assert ctx["panel_notes"] == {"Fig1a": "stay"} and not ctx["panel_pins"]


def test_preflight_groups_inputs_and_style_roles(paper):
    w = Study(paper)
    op(
        paper,
        "context",
        selected_panel="Fig1a",
        note="review",
        add_pin=dict(x=0, y=1, text="check"),
    )
    op(paper, "propose", **ADJUST)
    change_curve(paper)
    (paper / "raw/missing.csv").write_text("new")
    view = brief(w, sidebar=True)
    report = view["preflight"]
    assert report["upstream"] == dict(drift=1, untracked=1)
    assert report["annotations"] == dict(notes=1, pins=1)
    assert report["review"] == dict(pending=1, current=False)
    assert report["contract"] == report["styles"] == []
    state, _, doc, gen = w.snapshot()
    assert not preflight.delivery(w, dict(state, delivery=dict(generation="old")), gen)
    fig = doc["figures"][1]
    fig["spec"]["views"][0]["layers"][0]["marks"][0]["style"]["line_color"] = "#ffffff"
    (issue,) = preflight.conflicts(doc, view["samples"])
    assert issue["panels"] == ["Fig1a", "Fig1b"]
    fig["sources"][0]["series_role"] = "fit"
    assert not preflight.conflicts(doc, view["samples"])


def test_style_roundtrip(paper):
    from sciplot_core.rendering_contract.registry import PRESETS, load_contract, content_hash

    for name, digest in PRESETS.items():
        assert content_hash(load_contract(name)) == digest
    w = Study(paper)
    initial = w.snapshot()[2]
    folder = Path.home() / ".sciplot/styles"
    folder.mkdir(parents=True)
    custom = folder / "Lab.json"
    custom.write_text(
        json.dumps(
            {
                "extends": "minimal",
                "palette.colors": ["#313451", "#018577", "#A14112"],
                "line.width_pt": 1.12,
            }
        )
    )
    for name in ("enclosed", "minimal", "Lab", "default"):
        change = op(paper, "propose", kind="revise", theme=name)
        assert set(change["panels"]) == set(NAMES)
        op(paper, "accept", proposal_id=change["proposal_id"])
        doc = w.snapshot()[2]
        assert doc["paper"]["theme"] == name
        if name == "Lab":
            from sciplot_core.rendering_contract.registry import contract_value, require_binding

            custom.unlink()
            doc = w.document()[0]
            embedded = doc["figures"][0]["spec"]["rendering_contract"]
            assert contract_value("line.width_pt", embedded) == 1.12
            assert set(contract_value("box.fill_colors", embedded)) == set(
                contract_value("palette.colors", embedded)
            )
            assert project.generation(doc) == w.document()[1]
            assert op(paper, "deliver")["verified"] == 3
            with pytest.raises(ValueError, match="digest"):
                require_binding(dict(embedded, content_hash="0" * 64))
        for a, b in zip(initial["figures"], doc["figures"], strict=True):
            assert figure.token(a)["scientific_hash"] == figure.token(b)["scientific_hash"]
            assert figure.panel_size(a) == figure.panel_size(b)
        assert brief(w, sidebar=True)["preflight"]["contract"] == []


def test_profile_scope(tmp_path):
    from sciplot_core.current.themes import binding
    from sciplot_core.rendering_contract.registry import contract_value

    assert binding("default") == binding("sciplot")
    for name in ("default", "minimal", "enclosed"):
        profile = binding(name)
        assert contract_value("font.size_pt", profile) == 7
        assert contract_value("legend.font_size_pt", profile) == 6
        assert contract_value("axis.outer_ticks", profile) == (name != "enclosed")
        assert contract_value("axis.minor_ticks_visible", profile) == (name != "minimal")
    directory = Path.home() / ".sciplot/styles"
    directory.mkdir(parents=True)
    for key, value in [
        ("font.size_pt", 8),
        ("palette.colors", ["not-hex"]),
        ("axis.outer_ticks", 1),
        ("line.width_pt", 0),
        ("extends", "my-other"),
    ]:
        (directory / "test.json").write_text(json.dumps({"extends": "default", key: value}))
        with pytest.raises(ValueError, match="Invalid style"):
            binding("test")


def test_study_output_collection(paper):
    meta = paper / ".sciplot"
    before = {p.name for p in (meta / "cache").glob("*.png")}
    pending = op(paper, "propose", **ADJUST)["proposal_id"]
    alt = op(paper, "propose", base_generation=op(paper, "brief")["generation"], **ADJUST)[
        "proposal_id"
    ]
    op(paper, "reject", proposal_id=alt, reason="lighter")
    assert not (meta / "proposals" / alt).exists()
    assert op(paper, "brief")["context"]["last_feedback"] == "lighter"
    legacy = meta / "proposals" / ("a" * 32)
    legacy.mkdir()
    (legacy / "proposal.json").write_text(
        json.dumps(dict(proposal_id=legacy.name, status="accepted", created_at="0"))
    )
    (legacy / "candidate.sciplot").write_bytes(b"archive")
    (meta / "cache/orphan.png").write_bytes(b"x")
    for ext in ["pdf", "svg", "txt"]:
        (paper / "figures" / ("old." + ext)).write_bytes(b"x")
    removed = op(paper, "gc")
    assert (removed["proposals"], removed["cache"], removed["figures"]) == (1, 1, 0)
    for ext in ["pdf", "svg", "txt"]:
        assert (paper / "figures" / ("old." + ext)).read_bytes() == b"x"
    assert op(paper, "gc")["bytes_removed"] == 0
    (paper / "figures/stray.pdf").touch()
    op(paper, "accept", proposal_id=pending)
    assert (paper / "figures/stray.pdf").exists()
    assert not list((meta / "proposals").iterdir())
    after = {p.name for p in (meta / "cache").glob("*.png")}
    renders = Study(paper).snapshot()[0]["renders"]
    assert after == {r["pdf_sha256"] + ".png" for r in renders.values()}
    assert len(after - before) == 1
    key = op(paper, "history")["history"][0]["id"]
    hist = meta / "cache" / f"hist-{key}-Fig1b.png"
    hist.touch()
    (meta / "cache/gone.png").touch()
    assert op(paper, "sync")["synced"] == 3
    assert hist.exists() and not (meta / "cache/gone.png").exists()


def test_manual_plate_save_and_undo(paper):
    from sciplot_core.study import composer

    study = Study(paper)
    before = brief(study, sidebar=True)
    request = dict(
        base_generation=before["generation"],
        base_grid_hash=before["grid_hash"],
        group="Fig1",
        cells=[dict(row=2, col=4, kind="panel", panel=NAMES[0])],
    )
    result = composer.save(study, request)
    with pytest.raises(project.Conflict):
        composer.save(study, request)
    current = brief(study, sidebar=True)
    assert current["grid_hash"] == result["grid_hash"]
    assert current["grid"][0]["plate"][-1]["panel"] == NAMES[0]
    assert current["reviews"] == before["reviews"] and current["history"] == before["history"]
    mtime = study.state.stat().st_mtime_ns
    request["base_grid_hash"] = result["grid_hash"]
    assert composer.save(study, request) == result
    with pytest.raises(ValueError, match="重叠"):
        composer.save(study, dict(request, cells=request["cells"] + [composer.cell(2, 4)]))
    assert study.state.stat().st_mtime_ns == mtime
    assert composer.save(study, dict(request, cells=[]))["grid_hash"] == before["grid_hash"]
    assert brief(study, sidebar=True)["grid"] == before["grid"]


def test_atomic_plate_operations(paper, monkeypatch):
    from sciplot_core.study import composer

    study = Study(paper)
    before = brief(study, sidebar=True)
    request = dict(
        group="Fig1", base_generation=before["generation"], base_grid_hash=before["grid_hash"]
    )
    commits = []
    commit = study.commit

    def record(files):
        commits.append(list(files))
        return commit(files)

    monkeypatch.setattr(study, "commit", record)

    def apply(action, *ids, **args):
        result = composer.save(study, dict(request, edit=dict(action=action, ids=ids, **args)))
        request["base_grid_hash"] = result["grid_hash"]
        assert result["cells"] == study.snapshot()[0]["grid"][0]["plate"]
        return result["cells"]

    assert len(apply("split", "r0c0")) == 10
    with pytest.raises(ValueError, match="相邻"):
        apply("merge", "r0c0", "r0c4")
    assert len(apply("merge", "r0c0", "r0c1")) == 9
    assert apply("placeholder", "r0c0", note="SEM")[0]["note"] == "SEM"
    apply("placeholder", "r0c0", note=" SEM ")
    assert apply("clear", "r0c0")[0]["kind"] == "empty"
    assert len(apply("append")) == 12
    assert study.snapshot()[0]["grid"][0]["tracks"] == dict(
        columns_mm=[30] * 6, rows_mm=[55] * 4, auto_rows=True
    )
    assert len(apply("trim")) == 9
    assert study.snapshot()[0]["grid"][0]["tracks"]["rows_mm"] == [55] * 3
    assert apply("place", "r2c4", panel=NAMES[0])[-1]["panel"] == NAMES[0]
    assert commits == [[study.state]] * 7
    assert composer.save(study, dict(request, cells=[]))["grid_hash"] == before["grid_hash"]
    assert brief(study, sidebar=True)["reviews"] == before["reviews"]


def test_compose_review_rollback(paper):
    from test_composer import check_page

    original = (paper / "Paper.sciplot").read_bytes()
    cells = [
        dict(row=y, col=x, col_span=w, kind="placeholder", note="SEM")
        for y, x, w in [(0, 0, 6), (1, 0, 3), (1, 3, 3)]
    ]
    cells.extend(dict(row=2, col=i * 2, kind="panel", panel=n) for i, n in enumerate(NAMES))
    change = op(paper, "propose", kind="compose", group="Fig1", cells=cells)
    assert len(change["plates"][0]["before"]) == 9
    assert len(change["plates"][0]["after"]) == 6
    assert "plate" not in Study(paper).snapshot()[0]["grid"][0]
    op(paper, "accept", proposal_id=change["proposal_id"])
    assert (paper / "Paper.sciplot").read_bytes() == original
    result = op(paper, "export")
    assert result["plates"] == 1
    check_page(Path(result["path"]) / "plates")
    from openpyxl import load_workbook
    from zipfile import ZipFile
    from PIL import Image

    export = Path(result["path"])
    book = load_workbook(export / "Source Data.xlsx")
    assert book.sheetnames == ["Fig 1d", "Fig 1e", "Fig 1f"]
    assert all(
        page.merged_cells and not page._images and page.freeze_panes == "A3" for page in book
    )
    assert list(book["Fig 1f"].values)[1:] == [("A", "B"), (7, 11), (8, 12), (9, 13)]
    assert "MPa" in book["Fig 1f"]["A1"].value
    op(paper, "export", formats=["svg", "tiff"])
    assert not list(export.rglob("*.pdf"))
    with Image.open(export / "plates/Figure1.tiff") as image:
        assert image.info["dpi"] == (300, 300)
    zip_path = Path(op(paper, "export", archive=True)["path"])
    with ZipFile(zip_path) as archive:
        assert archive.read("Paper.sciplot") == original
        assert {
            "Source Data.xlsx",
            "plates/Figure1.pdf",
            "plates/Figure1.svg",
            "composition.json",
        } <= set(archive.namelist())
    (export / "manual.txt").write_text("user")
    with pytest.raises(ValueError, match="外部修改"):
        op(paper, "export")
    assert (export / "manual.txt").read_text() == "user"
    entry = op(paper, "history")["history"][0]
    undo = op(paper, "rollback", history_id=entry["id"])
    op(paper, "accept", proposal_id=undo["proposal_id"])
    assert "plate" not in Study(paper).snapshot()[0]["grid"][0]


def test_pending_edit_preserves_new_plate(paper):
    pending = op(paper, "propose", **ADJUST)
    cells = [dict(row=1, col=0, kind="panel", panel=NAMES[0])]
    plate = op(paper, "propose", kind="compose", group="Fig1", cells=cells)
    op(paper, "accept", proposal_id=plate["proposal_id"])
    assert not brief(Study(paper), sidebar=True)["reviews"][0]["stale"]
    op(paper, "accept", proposal_id=pending["proposal_id"])
    assert op(paper, "brief")["grid"][0]["plate"] == plate["plates"][0]["after"]


def test_vector_cache_and_retirement(paper, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from sciplot_core.study import previews
    from sciplot_core.current import publication

    study = Study(paper)
    name = "Fig1b"
    receipt = study.snapshot()[0]["renders"][name]
    cache = study.meta / "cache"
    path = previews.vector_path(study, receipt)
    # Accepted proposals include SVG. Exercise older studies and explicit cold exports too.
    assert previews.svg(study, None, name, viewer=True) == path.read_bytes()
    path.unlink()
    assert previews.svg(study, None, name, viewer=True) is None and not path.exists()
    paint = publication.render
    calls = []

    def count(*args, **kw):
        calls.append(args[0]["name"])
        return paint(*args, **kw)

    monkeypatch.setattr(publication, "render", count)
    with publication.worker() as engine, ThreadPoolExecutor(3) as pool:
        payloads = list(pool.map(lambda _: previews.svg(study, engine, name), range(3)))
        assert calls == [name] and payloads == [path.read_bytes()] * 3
        from sciplot_core.studio_core.svg_markers import FORMAT

        path.write_bytes(payloads[0].replace(f' data-sciplot-svg="{FORMAT}"'.encode(), b""))
        upgraded = previews.svg(study, engine, name)
        assert upgraded == payloads[0] == path.read_bytes()
        stamp = path.stat().st_mtime_ns
        assert previews.svg(study, engine, name) == upgraded
        (cache / ("0" * 64 + ".svg")).touch()
        assert op(paper, "gc")["cache"] == 1
        result = op(paper, "export")
        assert (Path(result["path"]) / "figures" / (name + ".svg")).read_bytes() == payloads[0]
        assert calls.count(name) == 1 and path.stat().st_mtime_ns == stamp
    key = op(paper, "propose", **ADJUST)["proposal_id"]
    op(paper, "accept", proposal_id=key)
    assert path.exists() == any(
        previews.vector_path(study, r) == path for r in study.snapshot()[0]["renders"].values()
    )
    key = op(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}})[
        "proposal_id"
    ]
    op(paper, "accept", proposal_id=key)
    assert not path.exists()


def test_unchanged_note_does_not_write(paper):
    study = Study(paper)
    change = dict(selected_panel="Fig1b", note="keep")
    study.focus(change)
    stamp = study.context.stat().st_mtime_ns
    study.focus(change)
    assert study.context.stat().st_mtime_ns == stamp


def test_accept_preserves_newer_annotations(paper):
    op(paper, "context", selected_panel="Fig1b", note="original")
    p = op(paper, "propose", **ADJUST)
    op(
        paper,
        "context",
        selected_panel="Fig1b",
        note="added later",
        add_pin=dict(x=0.6, y=0.2, text="after"),
    )
    op(paper, "accept", proposal_id=p["proposal_id"])
    ctx = op(paper, "brief")["context"]
    assert ctx["panel_notes"]["Fig1b"] == "added later"
    assert ctx["panel_pins"]["Fig1b"][0]["text"] == "after"


@pytest.mark.parametrize(
    "change",
    [
        dict(kind="adjust", edits={"Fig1c": {"panel.size": "120x55"}}),
        dict(kind="revise", theme="minimal"),
    ],
)
def test_upstream_review_binding_before_decision(paper, change):
    op(
        paper,
        "context",
        selected_panel="Fig1c",
        note="keep",
        add_pin=dict(x=0.5, y=0.5, text="review"),
    )
    proposal = op(paper, "propose", **change)
    change_curve(paper)
    with pytest.raises(project.Conflict, match="curves.csv"):
        op(paper, "accept", proposal_id=proposal["proposal_id"])
    ctx = op(paper, "brief")["context"]
    assert ctx["panel_notes"]["Fig1c"] == "keep" and ctx["panel_pins"]["Fig1c"]


def test_exact_journal_tracks_reopen_and_export(paper):
    from xml.etree import ElementTree as ET
    from PIL import Image
    import pymupdf

    change = op(
        paper,
        "propose",
        kind="adjust",
        edits={
            "Fig1a": {
                "panel.size": "89.375x54.75",
                "view:main.container": {"background": "transparent"},
                "axis:main:x.ticks_visible": False,
            }
        },
    )
    op(paper, "accept", proposal_id=change["proposal_id"])
    tracks = dict(columns_mm=[33.125, 89.375, 48.75], rows_mm=[54.75])
    cells = [dict(row=0, col=1, kind="panel", panel="Fig1a")]
    change = op(paper, "propose", kind="compose", group="Fig1", tracks=tracks, cells=cells)
    assert change["plates"][0]["after_tracks"] == tracks
    op(paper, "accept", proposal_id=change["proposal_id"])
    grid = Study(paper).snapshot()[0]["grid"]
    assert grid[0]["tracks"] == tracks
    out = Path(op(paper, "export", formats=["svg", "pdf", "tiff"])["path"]) / "plates"
    with pymupdf.open(out / "Figure1.pdf") as pdf:
        assert pdf[0].rect.width * 25.4 / 72 == pytest.approx(171.25, abs=0.0001)
    assert ET.parse(out / "Figure1.svg").getroot().get("width") == "171.25mm"
    with Image.open(out / "Figure1.tiff") as im:
        assert im.size == tuple(round(v * 300 / 25.4) for v in (171.25, 54.75))
