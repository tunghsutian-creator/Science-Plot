"""Audit authorization independently of the model or a paid Codex account."""

import json
from pathlib import Path

import pytest

from benchmarks.sciplot_bench import agent_bench as bench
from benchmarks.sciplot_bench import codex_adapter, mcp_proxy


def rpc(name, **args):
    return dict(
        jsonrpc="2.0",
        id=7,
        method="tools/call",
        params=dict(name="sciplot_" + name, arguments=args),
    )


@pytest.mark.parametrize("action", ["accept", "reject", "unlock", "lock", "context", "plate"])
def test_reviewer_only(tmp_path, action):
    trial = bench.Trial(tmp_path / "Study", None, "axes")
    trial.trace = tmp_path / "trace.jsonl"
    trial.count = len
    trial.row["turns"] = 1
    for call in (
        rpc("app", action=action),
        rpc(action),
        rpc("app", action="derivation", **{action: "Fig1a"}),
        rpc("study_propose", kind="adjust", request={"op": action}),
    ):
        reply = trial.dispatch(call, lambda msg: pytest.fail("escaped to backend"))
        assert reply["error"]["code"] == -32602
    rows = [json.loads(x) for x in trial.trace.read_text().splitlines()]
    assert len(rows) == 4
    assert rows[-1]["request"] == call and rows[-1]["response"] == reply
    assert sum(r["request_tokens"] + r["response_tokens"] for r in rows) == sum(
        len(mcp_proxy.compact(p)) for p in trial.payloads
    )


def test_schema_scope_and_non_mutating_listing(tmp_path):
    trial = bench.Trial(tmp_path / "Study", None, "axes")
    listing = trial.dispatch(
        dict(id=1, jsonrpc="2.0", method="tools/list"), lambda m: bench.mcp.reply(None, None, m)
    )
    tools = {t["name"]: t for t in listing["result"]["tools"]}
    assert "sciplot_study_switch" not in tools
    assert tools["sciplot_raw_inspect"]["annotations"]["readOnlyHint"]
    assert tools["sciplot_proposal_preview"]["annotations"]["readOnlyHint"]
    assert tools["sciplot_statistical_summary"]["annotations"]["readOnlyHint"]
    assert tools["sciplot_app"]["inputSchema"]["properties"].keys() <= mcp_proxy.CARD_FIELDS
    assert tools["sciplot_study_milestone"]["inputSchema"]["properties"]["action"]["enum"] == [
        "list",
        "inspect",
    ]
    assert (
        "unlock"
        in next(t for t in bench.mcp.TOOLS if t["name"] == "sciplot_app")["inputSchema"][
            "properties"
        ]
    )
    for call in (
        rpc("study_milestone", action="create"),
        rpc("raw_inspect", source="raw/file.txt", paper="/elsewhere"),
        rpc("study_brief", paper="/elsewhere"),
        rpc("statistical_summary", paper="/elsewhere"),
        rpc("proposal_preview", proposal_id="0" * 32, paper="/elsewhere"),
        rpc("panel_recipe", source_paper="Historical", panel="A"),
    ):
        assert "error" in trial.dispatch(call, lambda msg: pytest.fail("escaped"))


def test_host_boundary(tmp_path):
    root = tmp_path / "Study"
    argv = codex_adapter.command("codex", root, tmp_path, "request")
    assert argv[1] == "exec" and "--skip-git-repo-check" in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("--cd") + 1] == str(root) and "--ignore-user-config" in argv
    assert {"shell_tool", "unified_exec", "apps", "plugins"} <= {
        argv[i + 1] for i, s in enumerate(argv) if s == "--disable"
    }
    assert "--trust" not in argv and argv[-1] == "request"
    bad = [
        dict(type="item.completed", item=dict(type="command_execution")),
        dict(type="turn.completed", usage={}),
    ]
    (tmp_path / "events.jsonl").write_text("\n".join(map(json.dumps, bad)))
    with pytest.raises(ValueError, match="host action"):
        codex_adapter.answer(tmp_path, dict(unexpected_drift=[]))


def test_pending_only_and_unauthorized_delta(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "Study"
    with bench.Renderer() as worker:
        t = bench.Trial(root, worker, "axes")
        t.before = bench.seed(root, worker, t.case)
        study = bench.Study(root)
        t.live = True
        t.approved = (study.document()[1], [])
        t.guard_state()
        data = t.call(
            "study_propose",
            kind="adjust",
            panel="Fig1a",
            ops=[
                dict(target="axis:main:x", set=dict(limits=[0, 12], ticks=[0, 3, 6, 9, 12])),
                dict(target="layer:main:a", set=dict(line_width_pt=1.7)),
            ],
        )
        assert data["status"] == "pending"
        assert study.document()[1] == t.approved[0]
        t.finalize(*t.pending)
        assert t.rejected and t.row["unexpected_drift"] == [
            "layer:main:a.marks.line.style.line_width_pt"
        ]
        with pytest.raises(ValueError, match="Unknown proposal"):
            t.review(*t.pending)
        bench.handle(root, dict(op="context", lock="Fig1a"))
        with pytest.raises(ValueError, match="Unreviewed"):
            t.guard_state()
    assert not Path(tmp_path / "trace.jsonl").exists()


def test_relay_on_macos_is_independent_of_evaluator_dyld(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    from shutil import which

    system = which("python3", path=os.defpath)
    if sys.platform == "darwin" and system:
        monkeypatch.setenv("PATH", str(tmp_path))
        argv = codex_adapter.command("codex", tmp_path / "Study", tmp_path, "request")
        assert f'mcp_servers.sciplot.command="{system}"' in argv
        subprocess.run(
            [system, "-B", "-I", "-c", "import socket, json, threading"],
            check=True,
            env={k: v for k, v in os.environ.items() if not k.startswith("DYLD_")},
        )


def test_discovery_and_palette_do_not_grant_general_study_access(tmp_path):
    root = tmp_path / "Study"
    import_trial = bench.Trial(root, None, "consolidate_three_group_meetings_to_paper")
    other = bench.Trial(root, None, "axes")
    picker = bench.Trial(root, None, "workbench_palette_switch_roundtrip")
    for trial, call in [
        (import_trial, rpc("study_discover", roots=[str(tmp_path / "Meetings")])),
        (
            import_trial,
            rpc("study_discover", roots=[str(tmp_path / "Elsewhere")], include_recent=False),
        ),
        (
            import_trial,
            rpc(
                "study_propose",
                kind="import",
                imports=[{"source_paper": str(tmp_path / "Meetings" / "..")}],
            ),
        ),
        (other, rpc("study_discover", roots=[str(tmp_path / "Meetings")], include_recent=False)),
        (other, rpc("app", action="palette", base_generation="x", palette="npg")),
        (picker, rpc("app", action="palette", lock="Fig1a", palette="npg")),
        (picker, rpc("app", action="accept", proposal_id="x")),
    ]:
        assert "error" in trial.dispatch(call, lambda m: pytest.fail("out of scope"))


def test_host_omits_nontext_originals(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "AGENTS.md").write_text("Isolated study")
    (tmp_path / "raw/scan.csv").write_bytes("NO_INLINE_DATA".encode("utf-16"))
    text = codex_adapter.instructions(tmp_path, Path("skill").resolve())
    assert "raw/scan.csv" in text and "NO_INLINE_DATA" not in text and "\x00" not in text


def test_preflight_has_same_verified_import_scope_as_submission(tmp_path):
    trial = bench.Trial(tmp_path / "Study", None, bench.meeting_inputs.IMPORT)
    other = bench.Trial(tmp_path / "Study", None, "axes")
    meetings = tmp_path / "Meetings"
    sources = [dict(source_paper=str(meetings / name)) for name in bench.meeting_inputs.MEETINGS]
    request = dict(kind="import", imports=sources)
    for tool in ("study_preflight", "study_propose"):
        with pytest.raises(ValueError, match="authorized"):
            trial.scope(tool, request)
    trial.events.add("inventory_verified")
    for tool in ("study_preflight", "study_propose"):
        trial.scope(tool, request)
        trial.scope(tool, dict(kind="batch", steps=[request]))
        with pytest.raises(ValueError, match="authorized"):
            other.scope(tool, request)
        for outside in ("Unknown", "../Other"):
            bad = dict(
                kind="import", imports=[*sources, dict(source_paper=str(meetings / outside))]
            )
            with pytest.raises(ValueError, match="authorized"):
                trial.scope(tool, dict(kind="batch", steps=[bad]))
    with pytest.raises(ValueError, match="authorized"):
        trial.scope("panel_recipe", sources[0])
    with pytest.raises(ValueError, match="authorized"):
        trial.scope("study_preflight", dict(kind="create", figures=sources))


def test_review_is_attributed_to_original_submission(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "Study"
    with bench.Renderer() as worker:
        trial = bench.Trial(root, worker, "axes")
        trial.before = bench.seed(root, worker, trial.case)
        trial.live = True
        trial.row["turns"] = 1
        trial.approved = (bench.Study(root).document()[1], [])
        request = dict(
            kind="adjust",
            panel="Fig1a",
            ops=[dict(target="axis:main:x", set=dict(limits=[0, 12], ticks=[0, 3, 6, 9, 12]))],
        )
        data = trial.call("study_propose", **request)
        duplicate = rpc("study_propose", proposal_id=data["proposal_id"], **request)
        denied = trial.dispatch(duplicate, lambda m: pytest.fail("review bypassed"))
        assert "already pending" in denied["error"]["message"]
        trial.finalize(*trial.pending)
        assert trial.row["attempts"] == [True, False]
        assert trial.feedback == denied["error"]["message"]
        trial.guard_state()
        # A denied duplicate costs a turn. The reviewer then accepted the original.
        trial.call("study_brief")
        with pytest.raises(AssertionError):
            trial.finish(None)
        trial.row["turns"] = 2
        trial.pending = trial.feedback = None
        trial.observe("study_brief", {"generation": "stale"})
        with pytest.raises(AssertionError):
            trial.finish(None)
        assert trial.call("study_brief")["generation"] == trial.approved[0]
        trial.guard_state()
        trial.finish(None)
        assert trial.row["attempts"] == [True, False]
        # Another failed submission invalidates the previous confirmation.
        bad = rpc("study_propose", kind="create")
        assert "error" in trial.dispatch(bad, lambda m: pytest.fail("out of scope"))
        trial.row["turns"] = 3
        trial.feedback = None
        trial.call("study_brief")
        with pytest.raises(AssertionError):
            trial.finish(None)


def test_scoped_listing_explains_pending_reviewer_ownership(tmp_path):
    trial = bench.Trial(tmp_path / "Study", None, "axes")
    listing = trial.dispatch(
        dict(id=1, jsonrpc="2.0", method="tools/list"), lambda m: bench.mcp.reply(None, None, m)
    )

    def description(tools):
        return next(t for t in tools if t["name"] == "sciplot_study_propose")["description"]

    assert "wait for the reviewer" in description(listing["result"]["tools"])
    assert "wait for the reviewer" not in description(bench.mcp.TOOLS)


def test_ready_preflight_does_not_release_a_draft_for_revision(tmp_path):
    trial = bench.Trial(tmp_path / "Study", None, "axes")
    listing = trial.dispatch(
        dict(id=1, jsonrpc="2.0", method="tools/list"), lambda m: bench.mcp.reply(None, None, m)
    )
    public = {spec["name"]: spec for spec in bench.mcp.TOOLS}
    scoped = {spec["name"]: spec for spec in listing["result"]["tools"]}
    for name in ("sciplot_study_preflight", "sciplot_study_propose"):
        field = scoped[name]["inputSchema"]["properties"]["proposal_id"]
        original = public[name]["inputSchema"]["properties"]["proposal_id"]
        assert "ready preflight" in field["description"]
        assert "wait for the reviewer" in field["description"]
        assert "wait for the reviewer" not in original["description"]
        assert dict(field, description=original["description"]) == original
