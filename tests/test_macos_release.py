from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

import pytest

from distribution.macos import release, verification, welcome
from distribution.macos.entrypoints import write_entrypoints
from distribution.macos.identity import bundle_snapshot, content_digest, file_hash, packaged_entrypoint_hashes, source_snapshot
from distribution.macos.mcp_probe import read_connection, verify_mcp


def _app(root: Path, *, legacy: bool = False) -> Path:
    app = root / "SciPlot.app"
    resources = app / "Contents/Resources"
    copied = {
        "app/src/sciplot_core/__init__.py": b"# original application\n",
        "app/src/sciplot_core/cli/__main__.py": b"# original command owner\n",
        "app/skill/SKILL.md": b"# Actual packaged general guide\n",
        "app/skill/references/paper-figures.md": b"Current figure creation guide.\n",
        "distribution-source/finder.py": b"# current Finder entrypoint\n",
        "distribution-source/welcome.py": b"# canonical current Welcome\n",
    }
    for relative, data in copied.items():
        path = resources / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    write_entrypoints(app, "3.14")
    desktop = app / "Contents/MacOS/SciPlotLauncher"
    desktop.touch(mode=0o700)
    for relative in ("runtime/bin/python3", "runtime/lib/python3.14/site-packages/PyQt6/QtCore.test.so"):
        path = resources / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    if legacy:
        (resources / "welcome.py").write_bytes(copied["distribution-source/welcome.py"])
        launcher = app / "Contents/MacOS/sciplot"
        launcher.write_text(launcher.read_text().replace("distribution-source/welcome.py", "welcome.py"))
    manifest = {
        "version": 3 if legacy else 4, "kind": "sciplot_macos_distribution",
        "source_file_hashes": ({relative: file_hash(resources / "app" / relative)
                                for relative in ("src/sciplot_core/__init__.py",)} if legacy
                               else {relative: file_hash(resources / relative) for relative in copied}),
        "entrypoint_file_hashes": packaged_entrypoint_hashes(app, legacy_flat_welcome=legacy),
        "app_version": "0.1.0",
    }
    if not legacy:
        manifest.update(relocated_source_paths=[], generated_source_links={}, native_binaries=[])
    (resources / "build-manifest.json").write_text(json.dumps(manifest))
    return app


def _ok(command, **kwargs):
    if command[1:] == ["--verify-bundled-entrypoint"]:
        resources = Path(command[0]).parents[1] / "Resources"
        payload = {"kind": "sciplot_bundled_finder_entrypoint", "finder": str(resources / "distribution-source/finder.py"),
                   "python": str(resources / "runtime/bin/python3"),
                   "qt_core": str(resources / "runtime/lib/python3.14/site-packages/PyQt6/QtCore.test.so")}
    elif command[1:] == ["doctor", "--json"]:
        payload = {"status": "ready"}
    elif command[1] == "--welcome":
        assert command[2] == "--out" and command[4:] == ["--no-open"]
        output = Path(command[3])
        output.mkdir()
        for filename, content in welcome.connection_files(Path(command[0])).items():
            (output / filename).write_text(content, encoding="utf-8")
        payload = {"doctor_status": "ready", "mcp_available": True}
    else:
        assert command[1:3] == ["smoke", "--profile"] and command[3] in {"quick", "full"}
        assert command[4] == "--out" and command[6:] == ["--json"]
        payload = {"kind": "sciplot_runtime_smoke", "status": "passed"}
        if command[3] == "quick":
            payload["profile"] = "quick"
    return subprocess.CompletedProcess(command, 0, json.dumps(payload), "")


def _mock_runtime(monkeypatch, *, first_figure=None):
    def mcp(command, _environment, connection_directory, *, first_figure_directory=None):
        assert read_connection(connection_directory, command) == (str(command), ["mcp", "--profile", "daily"])
        if first_figure_directory is None:
            return {"status": "passed"}
        assert first_figure_directory == connection_directory.parent / "first-figure"
        return {"status": "passed"} | ({"first_figure": first_figure} if first_figure is not None else {})

    monkeypatch.setattr(verification, "audit_runtime", lambda path: {"external_non_system_dependencies": 0})
    monkeypatch.setattr(verification.subprocess, "run", _ok)
    monkeypatch.setattr(verification, "verify_mcp", mcp)


def test_build_identity_covers_routing_and_distribution_source(tmp_path):
    for name in ("skill/SKILL.md", "distribution/macos/welcome.py", "src/p.py"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("first")
    original = source_snapshot(tmp_path)
    (tmp_path / "skill/SKILL.md").write_text("changed route")
    assert source_snapshot(tmp_path) != original
    assert "distribution/macos/welcome.py" in original


def test_bundle_identity_survives_relocation_but_detects_changes(tmp_path):
    app = _app(tmp_path)
    link = app / "Contents/current"
    link.symlink_to("Resources")
    original = bundle_snapshot(app)
    moved = tmp_path / "中文 空格" / app.name
    shutil.copytree(app, moved, symlinks=True)
    assert bundle_snapshot(moved) == original
    source = moved / "Contents/Resources/app/src/sciplot_core/__init__.py"
    source.chmod(0o755)
    assert bundle_snapshot(moved) != original
    (moved / "escaped").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="escapes"):
        bundle_snapshot(moved)


@pytest.mark.parametrize("name,payload", [
    ("doctor", {"status": "needs_fix"}),
    pytest.param("runtime_smoke", {"status": "passed"}, id="native_window-payload1"),
    ("runtime_smoke", {"status": "failed"}),
    ("welcome", {"doctor_status": "ready", "mcp_available": False}),
    ("doctor", []),
])
def test_successful_exit_cannot_hide_failed_or_missing_checks(name, payload):
    result = subprocess.CompletedProcess([], 0, json.dumps(payload), "")
    with pytest.raises((ValueError, RuntimeError)):
        verification.validate_command_result(name, result)


@pytest.mark.parametrize("failure", ["exit", "json", "timeout", "status"])
def test_verification_keeps_failed_check_and_durable_report(tmp_path, monkeypatch, failure):
    app = _app(tmp_path)
    _mock_runtime(monkeypatch)

    def fail(command, **kwargs):
        if command[1:] == ["--verify-bundled-entrypoint"]:
            return _ok(command, **kwargs)
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, 900, output=b"last successful phase", stderr=b"actual error")
        return subprocess.CompletedProcess(command, 1 if failure == "exit" else 0,
            "not JSON" if failure == "json" else '{"status":"needs_fix"}', "actual error")

    monkeypatch.setattr(verification.subprocess, "run", fail)
    evidence = tmp_path / "failed"
    with pytest.raises((RuntimeError, ValueError, subprocess.TimeoutExpired)):
        verification.verify_app(app, evidence)
    report = json.loads((evidence / "verification.json").read_text())
    assert report["status"] == "failed"
    assert report["checks"] == [dict(report["checks"][0], name="doctor", status="failed")]
    assert report["clean_machine_test"] == "not_performed"
    assert (evidence / "doctor.stderr.log").read_text() == "actual error"
    if failure == "timeout":
        assert (evidence / "doctor.stdout.json").read_bytes() == b"last successful phase"


def test_manifest_mismatch_stops_before_executing_bundle(tmp_path, monkeypatch):
    app = _app(tmp_path)
    (app / "Contents/Resources/app/src/sciplot_core/__init__.py").write_text("changed")
    monkeypatch.setattr(verification.subprocess, "run", lambda *a, **k: pytest.fail("must not launch modified source"))
    with pytest.raises(ValueError, match="differs"):
        verification.verify_app(app, tmp_path / "failed")
    assert json.loads((tmp_path / "failed/verification.json").read_text())["status"] == "failed"


@pytest.mark.parametrize(("relative", "mutation"), [
    ("app/skill/references/paper-figures.md", "stale"),
    ("distribution-source/welcome.py", "stale"),
    ("app/skill/references/paper-figures.md", "missing"),
    ("app/skill/references/paper-figures.md", "empty"),
    ("app/src/sciplot_core/unexpected.py", "extra"),
    ("welcome.py", "extra"),
])
def test_active_payload_rejects_actual_changed_missing_or_extra_file_before_launch(tmp_path, monkeypatch, relative, mutation):
    app = _app(tmp_path)
    resources = app / "Contents/Resources"
    manifest = resources / "build-manifest.json"
    previous = manifest.read_bytes()
    changed = resources / relative
    if mutation == "missing":
        changed.unlink()
    else:
        changed.write_bytes(b"" if mutation == "empty" else b"Different earlier or unexpected payload bytes.\n")
    monkeypatch.setattr(verification.subprocess, "run", lambda *_a, **_k: pytest.fail("must not launch"))
    monkeypatch.setattr(verification, "audit_runtime", lambda _app: pytest.fail("must fail payload check before runtime audit"))
    evidence = tmp_path / "failed"
    with pytest.raises(ValueError, match="(?i)source|payload|welcome"):
        verification.verify_app(app, evidence)
    report = json.loads((evidence / "verification.json").read_text())
    assert report["status"] == "failed" and not report["checks"]
    assert manifest.read_bytes() == previous
    assert not (evidence / "finder_launch.stdout.json").exists()


def test_legacy_local_check_is_explicitly_narrower_than_complete_active_source_payload(tmp_path, monkeypatch):
    app = _app(tmp_path, legacy=True)
    resources = app / "Contents/Resources"
    (resources / "app/skill/references/paper-figures.md").write_text("Old guide outside the legacy source scope")
    _mock_runtime(monkeypatch)
    report = verification.verify_app(app, tmp_path / "old")
    assert report["status"] == "passed"
    assert report["source_payload"]["status"] == "partial"
    assert report["source_payload"]["scope"] == "legacy_recorded_sources_only"
    assert "Contents/Resources/welcome.py" in report["entrypoint_file_hashes"]
    assert "Contents/Resources/distribution-source/welcome.py" not in report["entrypoint_file_hashes"]


def test_relocated_compiled_member_uses_native_fact_not_copied_source_fact(tmp_path, monkeypatch):
    app = _app(tmp_path)
    resources = app / "Contents/Resources"
    relative = "app/third_party/veusz/veusz/helpers/qtloops.so"
    native = resources / relative
    native.parent.mkdir(parents=True)
    native.write_bytes(b"relocated Mach-O test bytes")
    manifest_path = resources / "build-manifest.json"
    state = json.loads(manifest_path.read_bytes())
    state["relocated_source_paths"] = [relative]
    state["native_binaries"] = [{"path":relative,"bundled_sha256":file_hash(native)}]
    native_companion = resources / "runtime/lib/qtloops-companion.so"
    native_companion.parent.mkdir(parents=True, exist_ok=True)
    native_companion.write_bytes(b"runtime companion outside active source census")
    alias = native.with_name("qtloops-companion.so")
    link = os.path.relpath(native_companion, alias.parent)
    alias.symlink_to(link)
    alias_name = alias.relative_to(resources).as_posix()
    scoped = bundle_snapshot(resources, subtrees=("app/", "distribution-source/"))
    assert scoped[alias_name] == {"link":link}
    assert native_companion.relative_to(resources).as_posix() not in scoped
    state["generated_source_links"] = {alias_name:link}
    manifest_path.write_text(json.dumps(state))
    expected = content_digest(bundle_snapshot(app))
    _mock_runtime(monkeypatch)
    report = verification.verify_app(app, tmp_path / "native", expected_bundle_sha256=expected)
    assert report["source_payload"] == {"status":"passed","scope":"complete_packaged_application_sources",
                                        "members":len(state["source_file_hashes"])+3}
    assert relative not in state["source_file_hashes"]
    assert alias.readlink() == Path(link)
    native.write_bytes(b"unrelocated checkout bytes")
    monkeypatch.setattr(verification.subprocess, "run", lambda *_a, **_k: pytest.fail("must not launch"))
    with pytest.raises(ValueError, match="qtloops.so"):
        verification.verify_app(app, tmp_path / "native-stale")


def test_expected_transport_differs_even_if_changed_bundle_has_matching_local_manifest(tmp_path, monkeypatch):
    app = _app(tmp_path)
    expected = content_digest(bundle_snapshot(app))
    moved = tmp_path / "Moved verified input" / app.name
    shutil.copytree(app, moved)
    _mock_runtime(monkeypatch)
    verified = verification.verify_app(moved, tmp_path / "valid-transport", expected_bundle_sha256=expected)
    assert verified["status"] == "passed" and verified["bundle_sha256"] == expected
    resources = moved / "Contents/Resources"
    relative = "app/skill/references/paper-figures.md"
    edited = resources / relative
    edited.write_bytes(b"An earlier self-consistent guide.\n")
    manifest_path = resources / "build-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["source_file_hashes"][relative] = file_hash(edited)
    manifest_path.write_text(json.dumps(manifest))
    local_only = verification.verify_app(moved, tmp_path / "locally-consistent")
    assert local_only["status"] == "passed" and local_only["bundle_sha256"] != expected
    monkeypatch.setattr(verification.subprocess, "run", lambda *_a, **_k: pytest.fail("must not launch wrong transport"))
    with pytest.raises(ValueError, match="Archived application differs"):
        verification.verify_app(moved, tmp_path / "wrong-transport", expected_bundle_sha256=expected)
    result = json.loads((tmp_path / "wrong-transport" / "verification.json").read_text())
    assert result["status"] == "failed" and not result["checks"]
    assert result["bundle_sha256"] == local_only["bundle_sha256"]


def test_verification_binds_actual_bundle_and_detects_runtime_writes(tmp_path, monkeypatch):
    app = _app(tmp_path)
    _mock_runtime(monkeypatch)
    report = verification.verify_app(app, tmp_path / "passed", smoke=True)
    assert report["status"] == "passed"
    assert report["bundle_sha256"] == content_digest(bundle_snapshot(app))
    assert [item["name"] for item in report["checks"]] == ["doctor", "welcome", "runtime_smoke"]
    assert report["runtime_smoke_profile"] == "full"
    assert report["developer_id_signed"] is None
    quick = verification.verify_app(app, tmp_path / "quick")
    assert quick["runtime_smoke_profile"] == "quick" and quick["status"] == "passed"
    assert not quick["first_figure_required"] and "first_figure" not in quick["mcp"]

    def writes_to_app(*args):
        (app / "unexpected.pyc").write_bytes(b"cache")
        return {"status": "passed"}

    monkeypatch.setattr(verification, "verify_mcp", writes_to_app)
    with pytest.raises(RuntimeError, match="changed during verification"):
        verification.verify_app(app, tmp_path / "changed")


@pytest.mark.parametrize("first_figure", [None, {"status": "failed"}, {"status": "passed"}],
                         ids=["missing", "failed", "passed"])
def test_candidate_requires_the_relocated_daily_first_figure(tmp_path, monkeypatch, first_figure):
    app = _app(tmp_path)
    original = bundle_snapshot(app)
    moved = tmp_path / "Moved App" / app.name
    moved.parent.mkdir()
    app.rename(moved)
    _mock_runtime(monkeypatch, first_figure=first_figure)
    evidence = tmp_path / "candidate"
    passed = first_figure == {"status": "passed"}
    if passed:
        verification.verify_app(moved, evidence, smoke=True, candidate=True)
    else:
        with pytest.raises(RuntimeError, match="Daily first-figure workflow did not pass"):
            verification.verify_app(moved, evidence, smoke=True, candidate=True)
    report = json.loads((evidence / "verification.json").read_text())
    assert report["status"] == ("passed" if passed else "failed")
    assert report["first_figure_required"] and report["mcp"].get("first_figure") == first_figure
    assert report["bundle_sha256"] == content_digest(original)
    assert report["app"] == str(moved) and bundle_snapshot(moved) == original


def test_public_release_cannot_package_unsigned_app_or_overwrite_output(tmp_path, monkeypatch):
    app = _app(tmp_path)
    original = bundle_snapshot(app)

    def copy(command, **kwargs):
        assert command[0] == "/usr/bin/ditto"
        if command[1:3] == ["-c", "-k"]:
            Path(command[-1]).write_bytes(b"unpublished archive content")
        elif command[1:3] == ["-x", "-k"]:
            shutil.copytree(app, Path(command[-1]) / app.name, symlinks=True)
        else:
            shutil.copytree(command[1], command[2], symlinks=True)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(release.subprocess, "run", copy)
    monkeypatch.setattr(release, "assess_distribution", lambda *args: {"passed": False, "checks": {}})
    monkeypatch.setattr(release, "verify_app", lambda *a, **k: pytest.fail("public gate must block first"))
    out = tmp_path / "release"
    with pytest.raises(ValueError, match="Developer ID"):
        release.prepare_release(app, out, public=True)
    report = json.loads((out / "release.json").read_text())
    assert report["status"] == "failed" and report["public_distribution_ready"] is False
    assert not list(out.glob("*.zip"))
    assert bundle_snapshot(app) == original
    with pytest.raises(FileExistsError):
        release.prepare_release(app, out)


def test_release_removes_only_verified_archive_extraction(tmp_path, monkeypatch):
    app = _app(tmp_path)
    guide = app / "Contents/Resources/app/docs/PUBLIC_BETA.md"
    guide.parent.mkdir()
    guide.write_text("Keep the verified release guide.")
    original = bundle_snapshot(app)
    archive_apps = {}
    damage = False

    def ditto(command, **_):
        assert command[0] == "/usr/bin/ditto"
        if command[1:3] == ["-c", "-k"]:
            archive = Path(command[-1])
            archive_apps[archive] = Path(command[-2])
            archive.write_bytes(b"archive bytes for release validation")
        elif command[1:3] == ["-x", "-k"]:
            extracted = Path(command[-1]) / app.name
            shutil.copytree(archive_apps[Path(command[-2])], extracted, symlinks=True)
            if damage:
                (extracted / "Contents/Resources/app/docs/PUBLIC_BETA.md").write_text("wrong bytes")
        else:
            shutil.copytree(command[1], command[2], symlinks=True)
        return subprocess.CompletedProcess(command, 0)

    verified = []

    def verify(extracted, evidence, *, smoke, candidate, expected_bundle_sha256):
        assert smoke and candidate and extracted.parent.name == "archive-check"
        actual = content_digest(bundle_snapshot(extracted))
        if actual != expected_bundle_sha256:
            raise ValueError("Archived application differs from the verified release input")
        assert actual == content_digest(original)
        verified.append(extracted)
        evidence.mkdir()
        (evidence / "verification.json").write_text('{"status":"passed"}')
        return {"status": "passed", "bundle_sha256": content_digest(original)}

    monkeypatch.setattr(release.subprocess, "run", ditto)
    monkeypatch.setattr(release, "assess_distribution", lambda *args: {"passed": False})
    monkeypatch.setattr(release, "verify_app", verify)

    out = tmp_path / "candidate"
    report = release.prepare_release(app, out)
    assert report["status"] == "passed" and report["verified_payload"] == "extracted_archive_application"
    assert len(verified) == 1
    assert report["archive"]["sha256"] == file_hash(out / report["archive"]["name"])
    assert (out / "SHA256SUMS").is_file() and (out / "START_HERE.md").read_bytes() == guide.read_bytes()
    assert not (out / "archive-check").exists()
    assert bundle_snapshot(out / "application" / app.name) == original

    damage = True
    failed = tmp_path / "failed"
    with pytest.raises(ValueError, match="Archived application differs"):
        release.prepare_release(app, failed)
    assert not list(failed.glob("*.zip")) and len(verified) == 1
    assert (failed / "archive-check" / app.name).is_dir()
    assert json.loads((failed / "release.json").read_text())["status"] == "failed"
    assert bundle_snapshot(app) == original


def test_public_gate_requires_developer_identity_and_all_apple_checks(tmp_path, monkeypatch):
    def fake(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, "", "Signature=adhoc\nTeamIdentifier=not set\n")

    monkeypatch.setattr(release.subprocess, "run", fake)
    assessment = release.assess_distribution(tmp_path / "App.app", tmp_path / "signing")
    assert assessment["passed"] is False
    assert assessment["checks"]["identity"]["passed"] is False


def test_feedback_omits_private_paths_measurements_and_arbitrary_error_text():
    secret = "/Users/private/secret-experiment-token-123"
    report = welcome.feedback_report({
        "status": "needs_fix", "error": secret, "repo_root": secret,
        "checks": [{"id": "veusz_qt_runtime", "status": "failed", "detail": secret},
                   {"id": secret, "status": "failed"}],
    }, {"app_version": "0.1.0", "python": secret, "dependencies": secret}, True)
    assert secret not in json.dumps(report)
    assert report["checks"] == [{"id": "veusz_qt_runtime", "status": "failed"}]
    assert report["build"]["app_version"] == "0.1.0"


def test_welcome_timeout_and_nonzero_ready_are_failures(monkeypatch):
    monkeypatch.setattr(welcome.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 1, '{"status":"ready"}', "failed"))
    assert welcome.run_json(["doctor"], timeout=1)["status"] == "needs_fix"

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("doctor", 1)

    monkeypatch.setattr(welcome.subprocess, "run", timeout)
    assert welcome.run_json(["doctor"], timeout=1)["status"] == "needs_fix"


def test_welcome_downloads_embed_exact_contents_for_local_file_pages(tmp_path):
    from sciplot_core.cli.parsers import build_parser

    class Downloads(HTMLParser):
        def __init__(self):
            super().__init__()
            self.files = {}
            self.commands = []
            self.in_pre = False

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if tag == "a" and values.get("download"):
                self.files[values["download"]] = values["href"]
            elif tag == "pre":
                self.in_pre = True
                self.commands.append("")

        def handle_endtag(self, tag):
            if tag == "pre":
                self.in_pre = False

        def handle_data(self, data):
            if self.in_pre:
                self.commands[-1] += data

    command = tmp_path / '有空格 "name"/sciplot'
    command.parent.mkdir()
    command.touch(mode=0o700)
    page = welcome.render_page(command, {"status": "ready"}, True, tmp_path / "check.json")
    assert "在 Finder 移动已有的 <code>.sciplot</code> 文件，再从新路径打开" in page
    assert "<code>sciplot_project_file_save_as</code> 把项目中的所有当前图另存为一个新文件" in page
    assert "<code>sciplot_project_save_as</code> 只复制选中的图" in page
    parser = Downloads()
    parser.feed(page)
    expected = welcome.connection_files(command) | {
        "SciPlot-feedback.json": json.dumps(welcome.feedback_report({"status": "ready"}, {}, True), ensure_ascii=False, indent=2) + "\n",
        welcome.FIRST_FIGURE_NAME: welcome.FIRST_FIGURE_CSV,
    }
    assert set(parser.files) == set(expected)
    for filename, text in expected.items():
        assert parser.files[filename].startswith("data:")
        assert unquote(parser.files[filename].split(",", 1)[1]) == text
        (tmp_path / filename).write_text(text, encoding="utf-8")
    assert read_connection(tmp_path, command) == (str(command), ["mcp", "--profile", "daily"])
    with pytest.raises(ValueError, match="relocated"):
        read_connection(tmp_path, tmp_path / "old location" / "sciplot")
    (tmp_path / "codex-mcp.toml").write_text(expected["codex-mcp.toml"].replace('"daily"', '"expert"'))
    with pytest.raises(ValueError, match="must agree"):
        read_connection(tmp_path, command)

    cli = build_parser()
    assert [cli.parse_args(["mcp", "--profile", profile]).profile for profile in ("daily", "expert")] == ["daily", "expert"]
    create, reopen = [shlex.split(user_command) for user_command in parser.commands]
    assert create[0] == reopen[0] == str(command)
    parsed_create = cli.parse_args(create[1:])
    assert parsed_create.task_action == "create" and parsed_create.project_file == Path("/absolute/figure.sciplot")
    assert cli.parse_args(reopen[1:]).plot_action == "open"
    assert "Open_in_SciPlot.command" not in page and "Open_in_Veusz.command" not in page
    assert "sciplot_project_legacy_redraw" in page and "sciplot_project_legacy_convert" in page
    assert all(tool in page for tool in ("sciplot_task_continue", "sciplot_task_edit", "sciplot_plot_intent"))
    assert "本地环境已就绪" in page and "你的 AI 客户端尚未验证" in page
    assert "--welcome --check-connection /absolute/exported-snippets-folder" in page
    assert "sciplot_capabilities" in page and "mcp_stdio" in page
    assert "这是合成数据" in page and "可续编项目路径" in page


def test_welcome_connection_checks_relocated_snippets_without_config_or_launch(tmp_path):
    old = tmp_path / "Old SciPlot work.app"
    target = tmp_path / "新位置 SciPlot.app"
    relative = Path("Contents/MacOS/sciplot")
    (old / relative).parent.mkdir(parents=True)
    # A real executable fixture which must never run during a snippet check.
    executed = tmp_path / "executed"
    (old / relative).write_text("#!/bin/sh\ntouch " + shlex.quote(str(executed)) + "\n")
    (old / relative).chmod(0o700)

    snippets = tmp_path / "manual exports"
    snippets.mkdir()

    def write(command):
        for name, contents in welcome.connection_files(command).items():
            (snippets / name).write_text(contents)

    def fingerprint():
        return {path.name: path.read_bytes() for path in snippets.iterdir()}

    write(old / relative)
    old_bytes = fingerprint()
    assert welcome.connection_diagnostic(snippets, old / relative)["status"] == "ready"
    old.rename(target)
    command = target / relative
    stale = welcome.connection_diagnostic(snippets, command)
    assert stale["status"] == "needs_fix" and stale["mcp_connection_tested"] is False
    assert stale["reason_code"] == "connection_command_unavailable"
    with pytest.raises(welcome.ConnectionSnippetError, match="relocated") as error:
        read_connection(snippets, old / relative)
    assert error.value.reason == stale["reason_code"]
    assert fingerprint() == old_bytes

    write(command)
    good = fingerprint()
    assert read_connection(snippets, command) == (str(command), ["mcp", "--profile", "daily"])
    assert welcome.connection_diagnostic(snippets, command) == {
        "kind": "sciplot_welcome_connection_check", "status": "ready", "mcp_connection_tested": False,
    }
    (command.parent / "wrong app").touch(mode=0o700)
    write(command.parent / "wrong app")
    assert welcome.connection_diagnostic(snippets, command)["reason_code"] == "connection_wrong_app"
    (snippets / "codex-mcp.toml").write_bytes(good["codex-mcp.toml"])
    assert welcome.connection_diagnostic(snippets, command)["reason_code"] == "connection_snippets_disagree"
    (snippets / "mcp-server.json").write_text("[unparseable")
    malformed = fingerprint()
    result = welcome.connection_diagnostic(snippets, command)
    assert result["reason_code"] == "connection_snippets_unreadable" and str(tmp_path) not in json.dumps(result)
    assert fingerprint() == malformed
    assert not executed.exists() and not old.exists()


@pytest.mark.comprehensive
def test_synthetic_first_figure_runs_through_daily_stdio(tmp_path):
    import pymupdf

    from sciplot_core._paths import REPO_ROOT
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.plot_engine.content_store import resolve_document_content
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    pytest.importorskip("mcp")
    command = REPO_ROOT / "skill/scripts/sciplot"
    for filename, contents in welcome.connection_files(command).items():
        (tmp_path / filename).write_text(contents, encoding="utf-8")
    environment = os.environ | {"SCIPLOT_PYTHON": sys.executable}
    report = verify_mcp(command, environment, tmp_path, first_figure_directory=tmp_path / "practice")
    first = report["first_figure"]
    assert first["status"] == "passed" and first["model_calls"] == 0
    assert first["tool_calls"] == 17 and first["scripted_user_choices"] == 1
    recovery = first["recovery"]
    assert recovery["status"] == "already_saved" and recovery["apply_calls"] == 1
    assert recovery["discarded_apply_response"] and recovery["project_relocated"] and recovery["original_offline"]
    assert recovery["initial_lookup"] == "project_file_intent_unconfirmed"
    assert recovery["forged_lookup"] == "document_revision_conflict"
    transport = recovery["transport_restart"]
    assert transport["claim"] == "closed_and_restarted_official_stdio_and_plot_engine"
    for field in ("stdio_pids", "engine_pids", "engine_instances"):
        assert len(set(transport[field])) == 2
    assert recovery["revision_token"]["revision"] == 1 and recovery["previous_revision_token"]["revision"] == 0
    publication = first["publication"]
    assert publication["no_clobber"]["artifacts_unchanged"]
    assert publication["current"]["revision_token"] == recovery["revision_token"]
    assert publication["historical"]["revision_token"] == recovery["previous_revision_token"]
    for output in ("current", "historical"):
        assert set(publication[output]["files"]) == {"pdf", "tiff_300", "source_data"}
        assert publication[output]["source_data_rows"] == 20
    archive = Path(first["project"])
    assert archive.is_file() and archive.suffix == ".sciplot" and list(archive.parent.iterdir()) == [archive]
    pdf = Path(first["files"]["pdf"])
    assert pdf.parent != archive.parent and set(pdf.parent.iterdir()) == {Path(path) for path in first["files"].values()}
    assert first["summary_labels"] == {"axes": ["Elapsed time (s)", "Mass (%)"], "series": ["Practice A", "Sample B"]}
    with pymupdf.open(pdf) as figure:
        assert len(figure) == 1
        labels = [line.strip() for line in figure[0].get_text().splitlines()]
    assert all(labels.count(label) == 1 for kind in ("axes", "series")
               for label in first["summary_labels"][kind])
    with project_file_figure(archive, first["figure"]["plot_id"]) as (session, owner, current):
        assert session.project_id == first["figure"]["project_id"]
        assert current["revision"] == 1 and current["scientific_hash"] == first["figure"]["scientific_hash"]
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            document = resolve_document_content(owner.attachment.root, current)
            layers = figure_spec(document)["views"][0]["layers"]
            datasets = document["scientific"]["provenance"]["datasets"]
            arrays = [{axis: datasets[layer["dataset_id"]]["columns"][layer["mappings"][axis]]["values"]
                       for axis in ("x", "y")} for layer in layers]
    assert arrays == [{"x": [0, 10, 20, 30, 40], "y": [100, 98, 95, 91, 90]},
                      {"x": [0, 10, 20, 30, 40], "y": [100, 97, 92, 86, 82]}]


def test_missing_finder_module_is_rejected_before_any_bundled_probe(tmp_path, monkeypatch):
    app = _app(tmp_path)
    (app / "Contents/Resources/distribution-source/finder.py").unlink()
    monkeypatch.setattr(verification.subprocess, "run", lambda *a, **k: pytest.fail("must not execute incomplete package"))
    with pytest.raises(ValueError, match=r"Missing packaged application payload: distribution-source/finder\.py"):
        verification.verify_app(app, tmp_path / "failed")
    recorded = json.loads((tmp_path / "failed/verification.json").read_text())
    assert recorded["status"] == "failed" and recorded["checks"] == []


def test_finder_probe_must_use_own_bundle_even_when_process_exits_zero(tmp_path, monkeypatch):
    app = _app(tmp_path)
    _mock_runtime(monkeypatch)

    def wrong(command, **kwargs):
        assert command[1:] == ["--verify-bundled-entrypoint"]
        result = _ok(command, **kwargs)
        data = json.loads(result.stdout)
        data["finder"] = "/other-installed-bundle/finder.py"
        return subprocess.CompletedProcess(command, 0, json.dumps(data), "")

    monkeypatch.setattr(verification.subprocess, "run", wrong)
    evidence = tmp_path / "failed"
    with pytest.raises(ValueError, match="own Python and Finder"):
        verification.verify_app(app, evidence, candidate=True)
    assert json.loads((evidence / "verification.json").read_text())["status"] == "failed"
    assert "other-installed-bundle" in (evidence / "finder_launch.stdout.json").read_text()
