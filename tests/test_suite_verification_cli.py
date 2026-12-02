"""Known suite entry points start once; status never replays execution."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
import types

import pytest

from sciplot_core.cli.parsers import build_parser
from sciplot_core.verification import suite_evidence
from sciplot_core.verification.evidence_identity import DOMAINS


@pytest.fixture
def suite_case(tmp_path, monkeypatch):
    from sciplot_core.verification.private_observer import reserve_child_environment
    from sciplot_core.verification import recorded_workspace

    monkeypatch.delenv(recorded_workspace.BINDING_ENV, raising=False)
    monkeypatch.delenv("PYTEST_DEBUG_TEMPROOT", raising=False)

    inputs = {}
    for domain in DOMAINS:
        path = tmp_path / domain
        path.write_text(domain)
        inputs[domain] = {"paths": [str(path)]}
    counter = tmp_path / "invocations"
    commands = []

    def builder(plan, check, root, *, environment, finish_path):
        assert root == tmp_path and finish_path.name == "finish.json"
        assert check in plan["checks"] and check["check_id"] == f"pytest_{plan['suite']}"
        commands.append(check["command"])
        environment = {**environment, "PYTHONPATH": os.pathsep.join(filter(None, [
            str(Path(__file__).resolve().parents[1] / "src"), environment.get("PYTHONPATH", ""),
        ]))}
        command = [sys.executable, "-c", (
            "from pathlib import Path; import time; "
            f"p=Path({str(counter)!r}); "
            "p.write_text((p.read_text() if p.exists() else '')+'once\\n'); time.sleep(.1)"
        )]
        return {"repo_root": str(root), "command": command,
                "scope": {"kind": "process", "closure_policy": "explicit isolated CLI test fixture",
                          "check_id": check["check_id"],
                          "recorded_workspace": json.loads(environment[recorded_workspace.BINDING_ENV])},
                "selected_tests": ["isolated_tiny_process"], "inputs": inputs,
                "environment": environment,
                "corpus": {"mode": "synthetic", "complete": True, "policy": "test-only fixture"}}

    module = types.ModuleType("sciplot_core.verification.evidence_scope")
    module.build_check_spec = builder
    monkeypatch.setitem(sys.modules, module.__name__, module)
    # These tests isolate suite orchestration; supported observer instrumentation
    # has its own actual-capture tests and is not claimed by this synthetic port.
    observer_module = types.ModuleType("sciplot_core.verification.private_observer")
    observer_module.bootstrap_sources = lambda: {name: "# read-only test fixture\n" for name in ("sitecustomize.py", "sciplot_closure_audit.py")}
    observer_module.begin_suite_audit = lambda environment: types.SimpleNamespace(
        directory=Path(environment["SCIPLOT_PRIVATE_AUDIT_DIR"]), run=environment["SCIPLOT_PRIVATE_AUDIT_RUN"])
    # Preserve actual outer-observer launch routing even though suite activation
    # and its bootstrap remain synthetic ports in this orchestration fixture.
    observer_module.reserve_child_environment = reserve_child_environment
    monkeypatch.setitem(sys.modules, observer_module.__name__, observer_module)
    boundary_module = types.ModuleType("sciplot_core.verification.private_process_boundaries")

    def synthetic_watch_roots(repo, environment):
        raw = Path(environment.get("SCIPLOT_REFERENCE_DATA", str(repo / ".local/reference_data"))).expanduser()
        return [str(repo / "tests/fixtures"), str(raw if raw.is_absolute() else repo / raw)]

    boundary_module.watch_roots = synthetic_watch_roots
    monkeypatch.setitem(sys.modules, boundary_module.__name__, boundary_module)
    return tmp_path, counter, commands


def test_suite_starts_once_and_status_reads_original_proof_without_replay(suite_case):
    root, counter, commands = suite_case
    directory = root / ".tmp_verify/one-original-run"
    started = suite_evidence.start_suite_verification("focused", directory=directory, repo_root=root)
    assert started["status"] == "RUNNING" and started["claim"] == "execution_started_only"
    assert started["selected_test_count"] == 1 and started["scientific_acceptance"] is False
    assert commands == [[sys.executable, "-m", "pytest", "-q", "-m", "focused"]]
    assert suite_evidence.start_suite_verification("focused", directory=directory, repo_root=root)["status"] == "BLOCKED"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status = suite_evidence.suite_verification_status(directory, repo_root=root)
        if status["status"] == "PASS":
            break
        time.sleep(.02)
    assert status["status"] == "PASS" and status["claim"] == "original_execution_only"
    assert status["selected_test_count"] == 1 and status["reused"] is False
    assert status["scientific_acceptance"] is False and "selected_tests" not in status
    assert counter.read_text() == "once\n" and len(commands) == 1
    (directory / "command.log").write_text("drifted original evidence")
    assert suite_evidence.suite_verification_status(directory, repo_root=root)["status"] == "BLOCKED"
    assert counter.read_text() == "once\n" and len(commands) == 1


@pytest.mark.parametrize("suite,marker", [("focused", "focused"), ("comprehensive", "comprehensive"), ("full", None)])
def test_suite_profile_selects_only_the_known_command(suite_case, monkeypatch, suite, marker):
    root, _counter, commands = suite_case
    monkeypatch.setattr(suite_evidence, "start_run", lambda **_kwargs: {"status": "RUNNING"})
    result = suite_evidence.start_suite_verification(suite, directory=Path(".tmp_verify/profile"), repo_root=root)
    assert result["status"] == "RUNNING"
    assert commands == [[sys.executable, "-m", "pytest", "-q", *(["-m", marker] if marker else [])]]


@pytest.mark.parametrize("configured_raw", [None, "~/sciplot-test-private-data", "relative-private-data"])
def test_frozen_audit_attachment_binds_plugins_and_separate_outputs(suite_case, monkeypatch, configured_raw):
    root, _counter, _commands = suite_case
    inherited_path = os.pathsep.join(filter(None, [".", "src", "tests", os.environ.get("PYTHONPATH", "")]))
    monkeypatch.setenv("PYTHONPATH", inherited_path)
    plugin = root / ".tmp_verify/frozen-audit-plugin"
    plugin.mkdir(parents=True)
    for name in ("sitecustomize.py", "sciplot_closure_audit.py"):
        (plugin / name).write_text("# read-only test fixture\n")
    captured = []
    if configured_raw is None:
        monkeypatch.delenv("SCIPLOT_REFERENCE_DATA", raising=False)
    else:
        monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", configured_raw)
    monkeypatch.setattr(suite_evidence, "start_run", lambda **kwargs: captured.append(kwargs) or {"status": "RUNNING"})
    audit = root / ".tmp_verify/observations"
    result = suite_evidence.start_suite_verification("full", directory=Path(".tmp_verify/full"), repo_root=root,
                                                      audit_plugin_dir=plugin, audit_out=audit)
    assert result["status"] == "RUNNING" and audit.is_dir()
    environment = captured[0]["spec"]["environment"]
    assert str(plugin) in environment["PYTHONPATH"].split(os.pathsep)
    python_path = environment["PYTHONPATH"].split(os.pathsep)
    plugin_index = python_path.index(str(plugin))
    assert python_path[plugin_index:plugin_index + 2] == [str(plugin), str(root / "src")]
    assert (root / "src").is_absolute()
    assert python_path[plugin_index + 2:] == inherited_path.split(os.pathsep)
    assert "sciplot_closure_audit" in environment["PYTEST_PLUGINS"].split(",")
    assert environment["SCIPLOT_PRIVATE_AUDIT_DIR"] == str(audit)
    assert result["audit_root_pid"] == os.getpid()
    assert result["audit_run_id"] == environment["SCIPLOT_PRIVATE_AUDIT_RUN"]
    assert len(result["audit_run_id"]) == 32
    raw = Path(configured_raw).expanduser() if configured_raw else root / ".local/reference_data"
    raw = (raw if raw.is_absolute() else root / raw).resolve()
    assert json.loads(environment["SCIPLOT_PRIVATE_AUDIT_ROOTS"]) == [str(root / "tests/fixtures"), str(raw)]
    assert result["scientific_acceptance"] is False


@pytest.mark.parametrize("invalid", ["unknown_suite", "outside", "same_audit_output", "unpaired_audit", "input_audit_output"])
def test_invalid_suite_or_output_is_blocked_before_start(suite_case, monkeypatch, invalid):
    root, counter, commands = suite_case
    monkeypatch.setattr(suite_evidence, "start_run", lambda **_kwargs: pytest.fail("Invalid scope started a child"))
    kwargs = {"directory": root / ".tmp_verify/run", "repo_root": root}
    suite = "full"
    if invalid == "unknown_suite":
        suite = "unchecked_custom_command"
    elif invalid == "outside":
        kwargs["directory"] = root.parent / "outside"
    else:
        plugin = root / ".tmp_verify/plugin"
        plugin.mkdir(parents=True)
        for name in ("sitecustomize.py", "sciplot_closure_audit.py"):
            (plugin / name).write_text("# frozen plugin\n")
        kwargs["audit_plugin_dir"] = plugin
        if invalid == "same_audit_output":
            kwargs["audit_out"] = kwargs["directory"]
        elif invalid == "input_audit_output":
            kwargs["audit_out"] = plugin / "output"
    result = suite_evidence.start_suite_verification(suite, **kwargs)
    assert result["status"] == "BLOCKED" and result["scientific_acceptance"] is False
    assert not commands and not counter.exists()


@pytest.mark.parametrize("addopts", ["-k only_one_case", "-m focused", "--ignore=tests/test_private.py"])
def test_fixed_suite_rejects_inherited_filter_without_clearing_it(suite_case, monkeypatch, addopts):
    root, counter, commands = suite_case
    monkeypatch.setenv("PYTEST_ADDOPTS", addopts)
    monkeypatch.setattr(suite_evidence, "start_run", lambda **_kwargs: pytest.fail("Filtered suite started"))
    result = suite_evidence.start_suite_verification("full", directory=Path(".tmp_verify/full"), repo_root=root)
    assert result["status"] == "BLOCKED" and "PYTEST_ADDOPTS" in result["error"]["message"]
    assert os.environ["PYTEST_ADDOPTS"] == addopts
    assert not commands and not counter.exists()


@pytest.mark.parametrize("available", [False, True])
def test_private_collection_uses_prepared_workspace_without_false_input_pass(suite_case, monkeypatch, available):
    from sciplot_core.verification import input_scope, recorded_workspace

    root, counter, commands = suite_case
    module = sys.modules["sciplot_core.verification.evidence_scope"]
    selected = "tests/test_private.py::test_raw"
    observations = []
    def collect(command, *, repo_root, environment):
        assert repo_root == root and "--input-scope" not in command
        assert command[-2:] == ["-p", "sciplot_core.verification.pytest_finish"]
        observations.append(recorded_workspace.validate_recorded_workspace(environment))
        assert "SCIPLOT_PRIVATE_AUDIT_DIR" not in environment
        return [selected]
    monkeypatch.setattr(module, "collect_check_tests", collect, raising=False)
    monkeypatch.setattr(input_scope, "load_manifest", lambda _path: {"scopes": {"private": [selected]}})
    def availability(**kwargs):
        assert kwargs["collected_nodeids"] == {selected}
        return {"status": "PASS" if available else "BLOCKED", "selected_count": 1,
                "issues": [] if available else [{"code": "fixture_missing"}]}
    corpus = types.ModuleType("sciplot_core.verification.private_corpus")
    corpus.declared_input_availability = availability
    monkeypatch.setitem(sys.modules, corpus.__name__, corpus)
    captured = []
    monkeypatch.setattr(suite_evidence, "start_run", lambda **kwargs: captured.append(kwargs["spec"]) or {"status": "RUNNING"})
    if not available:
        monkeypatch.setattr(suite_evidence, "_audit_environment", lambda *_a, **_k: pytest.fail("Unavailable raw started audit"))
    result = suite_evidence.start_suite_verification("private-science", directory=Path(".tmp_verify/private"), repo_root=root)
    assert len(observations) == 1 and observations[0] is not None
    assert not counter.exists()
    if available:
        assert result["status"] == "RUNNING"
        assert captured[0]["scope"]["recorded_workspace"] == observations[0]
        assert commands == [[sys.executable, "-m", "pytest", "-q", "--input-scope", "private-science"]]
    else:
        assert result["status"] == "BLOCKED" and result["error"]["reason_code"] == "private_inputs_unavailable"
        assert result["executed_test_count"] == 0 and not captured and not commands
    assert Path(observations[0]["path"]).is_dir()


def test_suite_rejects_explicit_software_temp_root_before_any_collection(suite_case, monkeypatch):
    root, counter, commands = suite_case
    (root / "pyproject.toml").write_text('[project]\nname="sciplot-core"\n')
    (root / "src/sciplot_core").mkdir(parents=True)
    refused = root / "would-be-generated"
    monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(refused))
    result = suite_evidence.start_suite_verification("full", directory=Path(".tmp_verify/refused"), repo_root=root)
    assert result["status"] == "BLOCKED" and "SciPlot software" in result["error"]["message"]
    assert not refused.exists() and not counter.exists() and not commands


@pytest.mark.parametrize("arguments", [
    ["--changed", "--start", "full"], ["--status", ".tmp_verify/run", "--start", "full"],
])
def test_suite_scope_and_changed_are_exclusive_parser_modes(arguments):
    from sciplot_core import cli

    with pytest.raises(SystemExit) as error:
        build_parser().parse_args(["verify", *arguments])
    assert error.value.code == 2


@pytest.mark.parametrize("arguments", [
    ["--start", "full"], ["--status", ".tmp_verify/run", "--out", ".tmp_verify/other"],
    ["--start", "full", "--out", ".tmp_verify/run", "--reuse", ".tmp_verify/old"],
    ["--changed", "--out", ".tmp_verify/run"],
])
def test_foreign_mode_options_are_blocked_without_any_execution(arguments, monkeypatch, capsys):
    from sciplot_core import cli, verification

    monkeypatch.setattr(suite_evidence, "start_suite_verification", lambda *_a, **_k: pytest.fail("Invalid mode started"))
    monkeypatch.setattr(suite_evidence, "suite_verification_status", lambda *_a, **_k: pytest.fail("Invalid mode inspected"))
    monkeypatch.setattr(verification, "run_changed_verification", lambda **_k: pytest.fail("Invalid mode ran checks"))
    assert cli.main(["verify", *arguments, "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["reason_code"] == "invalid_verification_mode"


@pytest.mark.parametrize("status,code", [("RUNNING", 0), ("PASS", 0), ("FAIL", 1), ("BLOCKED", 1), ("NO_TESTS", 2)])
def test_status_cli_returns_only_original_completion_projection(status, code, monkeypatch, capsys):
    from sciplot_core import cli

    captured = []
    monkeypatch.setattr(suite_evidence, "suite_verification_status", lambda directory: captured.append(directory) or {
        "status": status, "claim": "original_execution_only", "scientific_acceptance": False,
    })
    assert cli.main(["verify", "--status", ".tmp_verify/run", "--json"]) == code
    assert captured == [Path(".tmp_verify/run")]
    assert json.loads(capsys.readouterr().out)["claim"] == "original_execution_only"
