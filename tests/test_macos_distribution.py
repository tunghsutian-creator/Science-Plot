from __future__ import annotations

import json
from importlib import metadata
import os
import plistlib
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from distribution.macos.build import build_app
from distribution.macos.identity import source_snapshot
from distribution.macos.verification import isolated_environment
from distribution.macos.entrypoints import compile_finder_launcher, write_entrypoints
from distribution.macos import macho, runtime_files
from distribution.macos.macho import relocated_reference, system_library
from distribution.macos.welcome import connection_files, render_page
from distribution.macos.runtime_files import _copy_tree, remove_install_location_metadata


def test_connection_files_preserve_unusual_paths_without_host_configuration(tmp_path: Path) -> None:
    command = tmp_path / '空 格 "name" $literal' / "SciPlot.app/Contents/MacOS/sciplot"
    configs = connection_files(command)
    toml = tomllib.loads(configs["codex-mcp.toml"])
    wire = json.loads(configs["mcp-server.json"])
    assert toml["mcp_servers"]["sciplot"]["command"] == str(command)
    assert toml["mcp_servers"]["sciplot"]["args"] == ["mcp", "--profile", "daily"]
    assert wire["mcpServers"]["sciplot"] == {"command": str(command), "args": ["mcp", "--profile", "daily"]}
    assert not any(tmp_path.iterdir())


def test_packaged_metadata_does_not_disclose_editable_checkout(tmp_path: Path) -> None:
    metadata = tmp_path / "sciplot_core-0.1.0.dist-info"
    metadata.mkdir()
    direct = metadata / "direct_url.json"
    direct.write_text('{"url":"file:///private/developer/source"}')
    (metadata / "METADATA").write_text("Name: sciplot-core\nVersion: 0.1.0\n")
    remove_install_location_metadata(tmp_path)
    assert not direct.exists()
    assert (metadata / "METADATA").read_text().startswith("Name: sciplot-core")


def test_build_snapshot_and_source_copy_ignore_regenerated_egg_metadata(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    package = repo / "src/sciplot_core"
    package.mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname = 'sciplot-core'\n")
    (package / "__init__.py").write_text("value = 1\n")
    metadata = repo / "src/sciplot_core.egg-info"
    metadata.mkdir()
    record = metadata / "SOURCES.txt"
    record.write_text("first development build\n")
    before = source_snapshot(repo)
    record.write_text("regenerated during an editable build\n")
    assert source_snapshot(repo) == before
    target = tmp_path / "packaged-src"
    _copy_tree(repo / "src", target)
    assert not (target / "sciplot_core.egg-info").exists()
    assert (target / "sciplot_core/__init__.py").read_text() == "value = 1\n"


@pytest.mark.parametrize("ancestor", ["ordinary", "build", "checkout.egg-info"])
def test_copied_source_policy_is_repository_relative_and_omits_only_exact_checkout_manifests(
    tmp_path: Path, ancestor: str,
) -> None:
    from distribution.macos.source_payload import copy_payload, source_members

    repo = tmp_path / ancestor / "checkout"
    target = tmp_path / "moved" / "SciPlot.app" / "Contents/Resources"
    excluded = {
        "src/sciplot_core/verification/input_scope_manifest.json",
        "src/sciplot_core/verification/private_corpus_inventory.json",
    }
    expected = {
        "src/sciplot_core/verification/input_scope.py": "app/src/sciplot_core/verification/input_scope.py",
        "src/sciplot_core/other/input_scope_manifest.json": "app/src/sciplot_core/other/input_scope_manifest.json",
        "src/sciplot_core/task_review_assets/tavotto-LICENSE.txt": "app/src/sciplot_core/task_review_assets/tavotto-LICENSE.txt",
        "src/sciplot_core/build/real_engine.py": "app/src/sciplot_core/build/real_engine.py",
        "skill/references/paper-figures.md": "app/skill/references/paper-figures.md",
        "distribution/macos/welcome.py": "distribution-source/welcome.py",
    }
    wrapper = "skill/scripts/sciplot"
    helper = "third_party/veusz/veusz/helpers/qtloops.so"
    helper_output = "app/" + helper
    noise = {"src/sciplot_core/__pycache__/real_engine.pyc", "src/sciplot_core.egg-info/SOURCES.txt",
             "build/local-only/unshipped.py"}
    for relative in excluded | expected.keys() | {wrapper,helper} | noise:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(relative.encode("utf-8"))
    before = source_snapshot(repo)
    members = source_members(repo)
    assert set(before) == excluded | expected.keys() | {wrapper,helper}
    assert {name: members[name] for name in expected} == {
        name: (destination, "copied") for name,destination in expected.items()}
    assert {members[name] for name in excluded} == {(None, "checkout_only")}
    assert members[wrapper] == ("app/skill/scripts/sciplot", "generated")
    assert members[helper] == (helper_output, "relocated")
    copy_payload(repo, target, members)
    assert source_snapshot(repo) == before
    assert {path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()} == set(expected.values()) | {helper_output}
    assert all((target / name).read_bytes() == (repo / origin).read_bytes() for origin,name in expected.items())
    assert (target / helper_output).read_bytes() == helper.encode("utf-8")
    assert not (target / "app/skill/scripts/sciplot").exists()
    member = "src/sciplot_core/build/real_engine.py"
    (repo / member).write_bytes(b"# legitimate changed source")
    after = source_snapshot(repo)
    assert {name for name in before if before[name] != after[name]} == {member}
    assert (target / expected[member]).read_bytes() == member.encode("utf-8")


def test_installed_verify_routes_to_checkout_without_touching_evidence(tmp_path, monkeypatch, capsys):
    from sciplot_core.cli import main

    directory = tmp_path / "checkout" / ".tmp_verify" / "example"
    monkeypatch.setenv("SCIPLOT_PACKAGED_APP", "1")
    for command in (["--quick"], ["--changed", "--plan-only"], ["--start", "public-focused", "--out", str(directory)],
                    ["--status", str(directory)]):
        assert main(["verify", *command, "--json"]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["status"] == "BLOCKED"
        assert result["error"]["reason_code"] == "verification_requires_checkout"
        assert "doctor" in result["error"]["message"] and "smoke" in result["error"]["message"]
    assert main(["verify", "--changed"]) == 1
    assert "source checkout" in capsys.readouterr().out
    assert not directory.parent.parent.exists()


def test_dependency_inventory_checks_every_active_version_constraint(tmp_path, monkeypatch):
    def install(name, version, *requires):
        info = tmp_path / f"{name}-{version}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n"
            + "".join(f"Requires-Dist: {value}\n" for value in requires))

    install("common", "2.0")
    install("tool", "1.0", 'common<3; extra == "render"', 'common<2; extra == "unused"')
    install("matplotlib", "3.0")
    install("setuptools", "70.0")
    local = {dist.name: dist for dist in metadata.Distribution.discover(path=[str(tmp_path)])}
    monkeypatch.setattr(runtime_files.importlib.metadata, "distribution", local.__getitem__)
    config = tmp_path / "pyproject.toml"

    def resolve(*dependencies):
        config.write_text('[project]\ndependencies = ' + json.dumps(dependencies)
                          + '\n[project.optional-dependencies]\nstudio = []\n')
        return runtime_files.dependency_inventory(tmp_path)

    both_pass = resolve("common>=2", "tool[render]")
    assert both_pass == resolve("tool[render]", "common>=2")
    assert both_pass[0] == {"name": "common", "version": "2.0"}
    for dependencies in (("common>=3", "tool[render]"), ("tool[render]", "common>=3")):
        with pytest.raises(ValueError, match="common>=3"):
            resolve(*dependencies)


def test_bundle_entrypoint_uses_only_moved_bundle_runtime(tmp_path: Path) -> None:
    build_location = tmp_path / "before" / "SciPlot.app"
    write_entrypoints(build_location, "3.14")
    if sys.platform == "darwin":
        compile_finder_launcher(build_location)
    app = tmp_path / "有空格的应用" / "SciPlot.app"
    app.parent.mkdir()
    build_location.rename(app)
    resources = app / "Contents/Resources"
    runtime_python = resources / "runtime/bin/python3"
    runtime_python.parent.mkdir(parents=True)
    runtime_python.write_text('#!/bin/bash\ntest "$SCIPLOT_PACKAGED_APP" = 1 || exit 2\n'
                              'printf "%s\\n" "$SCIPLOT_REPO" "$PYTHONPATH" "$SCIPLOT_BUNDLED_QT_LIB" "$@"\n')
    runtime_python.chmod(0o755)
    document = tmp_path / "研究 图.sciplot"
    if sys.platform == "darwin":
        finder = app / "Contents/MacOS/SciPlotLauncher"
        launched = subprocess.run([str(finder), str(document)], check=True, capture_output=True, text=True, timeout=10)
        assert launched.stdout.splitlines()[3:] == [str(resources / "distribution-source/finder.py"), str(document)]
    with (app / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    [handler] = info["CFBundleDocumentTypes"]
    [project_type] = info["UTExportedTypeDeclarations"]
    assert handler["CFBundleTypeRole"] == "Editor"
    assert handler["LSItemContentTypes"] == [project_type["UTTypeIdentifier"]]
    assert project_type["UTTypeTagSpecification"] == {"public.filename-extension": ["sciplot"]}
    installed_skill = tmp_path / "sciplot-materials-analysis"
    installed_skill.symlink_to(resources / "app/skill", target_is_directory=True)
    result = subprocess.run(
        [str(installed_skill / "scripts/sciplot"), "mcp"],
        check=True, capture_output=True, text=True,
        timeout=10,
        env=os.environ | {"SCIPLOT_REPO": "/old/repo", "PYTHONPATH": "/old/site", "DYLD_FRAMEWORK_PATH": "/old/qt"},
    )
    assert "/old/" not in result.stdout
    assert str(resources / "app") in result.stdout
    assert str(resources / "runtime/lib/python3.14/site-packages/PyQt6/Qt6/lib") in result.stdout
    assert result.stdout.splitlines()[3:] == ["-m", "sciplot_core.cli", "mcp"]
    welcome = subprocess.run([str(app / "Contents/MacOS/sciplot"), "--welcome", "--check-connection", str(tmp_path)],
                             check=True, capture_output=True, text=True, timeout=10)
    assert welcome.stdout.splitlines()[3:] == [str(resources / "distribution-source/welcome.py"),
                                               "--check-connection", str(tmp_path)]
    assert not (resources / "welcome.py").exists()


def test_finder_qt_intake_handles_cold_and_warm_file_events(tmp_path: Path) -> None:
    cold = tmp_path / "冷 启动.sciplot"
    warm = tmp_path / "已 打开.sciplot"
    # PyQt receives native QFileOpenEvent objects but cannot construct them.
    # Deliver a Qt event of the same type and surface in an isolated process.
    driver = """
import sys
from pathlib import Path
from PyQt6.QtCore import QCoreApplication, QEvent, QTimer, QUrl
from distribution.macos.finder import FinderApplication

class OpenEvent(QEvent):
    def __init__(self, url):
        super().__init__(QEvent.Type.FileOpen)
        self._url = url
    def url(self):
        return self._url
    def file(self):
        assert self._url.isEmpty()
        return cold

mode, cold, warm = sys.argv[1:]
opened = []
app = FinderApplication(["sciplot"], lambda path: opened.append(str(path)), lambda: opened.append("rejected"))
def welcome():
    opened.append("welcome")
    if mode == "late":
        QTimer.singleShot(10, lambda: QCoreApplication.postEvent(app, OpenEvent(QUrl.fromLocalFile(cold))))
    QTimer.singleShot(50, app.quit)

app.start([], welcome)
if mode == "events":
    QCoreApplication.postEvent(app, OpenEvent(QUrl()))
    QTimer.singleShot(475, lambda: QCoreApplication.postEvent(app, OpenEvent(QUrl.fromLocalFile(warm))))
    QTimer.singleShot(515, lambda: QCoreApplication.postEvent(app, OpenEvent(QUrl("https://invalid.test/remote.sciplot"))))
    QTimer.singleShot(575, app.quit)
app.exec()
expected = {"events": [cold, warm, "rejected"], "welcome": ["welcome"], "late": ["welcome", cold]}
assert opened == expected[mode], opened
"""
    for mode in ("events", "welcome", "late"):
        result = subprocess.run(
            [sys.executable, "-c", driver, mode, str(cold), str(warm)],
            capture_output=True, text=True, timeout=10, env=os.environ | {"QT_QPA_PLATFORM": "offscreen"},
        )
        assert result.returncode == 0, result.stderr


def test_build_refuses_existing_output_before_copying(tmp_path: Path) -> None:
    if os.uname().sysname != "Darwin":
        pytest.skip("macOS builder")
    existing = tmp_path / "SciPlot.app"
    existing.mkdir()
    sentinel = existing / "user-file"
    sentinel.write_text("preserve")
    with pytest.raises(ValueError, match="never overwritten"):
        build_app(tmp_path, existing)
    assert sentinel.read_text() == "preserve"


def test_relocation_and_isolation_do_not_allow_host_runtime_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    assert system_library("/usr/lib/libSystem.B.dylib")
    assert not system_library("/opt/homebrew/lib/libqt.dylib")
    assert not system_library("/System/LibraryEvil/lib.dylib")
    assert relocated_reference(Path("/a/bin/python"), Path("/a/lib/Python")) == "@loader_path/../lib/Python"
    monkeypatch.setenv("SCIPLOT_REPO", "/developer/repo")
    monkeypatch.setenv("PYTHONPATH", "/developer/python")
    monkeypatch.setenv("DYLD_FRAMEWORK_PATH", "/developer/qt")
    clean = isolated_environment()
    assert not {"SCIPLOT_REPO", "PYTHONPATH", "DYLD_FRAMEWORK_PATH"} & clean.keys()


def test_welcome_reports_actual_failure_and_does_not_claim_novice_acceptance(tmp_path: Path) -> None:
    page = render_page(tmp_path / "sciplot", {"status": "needs_fix", "error": "<missing Qt>"}, False, tmp_path / "check.json")
    assert "本地环境需要处理" in page
    assert "&lt;missing Qt&gt;" in page
    assert "尚未提供 MCP" in page
    assert "不能替代干净 Mac 安装" in page
    assert 'download="mcp-server.json"' not in page
    assert 'download="codex-mcp.toml"' not in page
    assert "task create" in page and "plot open" in page


def test_native_audit_rejects_external_missing_and_escaping_dependencies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binary = tmp_path / "runtime/bin/python"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"\xcf\xfa\xed\xfe")
    for dependency in ("/opt/homebrew/lib/Python", "@rpath/Python", "@loader_path/missing", "@loader_path/../../../outside"):
        monkeypatch.setattr(macho, "load_commands", lambda path, dependency=dependency: ([dependency], [], None))
        with pytest.raises(ValueError, match="dependency|Dependency"):
            macho.audit_runtime(tmp_path)
    library = tmp_path / "runtime/lib/Python"
    library.parent.mkdir()
    library.write_bytes(b"library fixture")
    monkeypatch.setattr(macho, "load_commands", lambda path: (["@loader_path/../lib/Python", "/usr/lib/libSystem.B.dylib"], [], None))
    assert macho.audit_runtime(tmp_path) == {"mach_o_count": 1, "external_non_system_dependencies": 0}


def test_reopening_project_focuses_editor_until_it_is_closed() -> None:
    driver = """
import sys, types
from pathlib import Path
from PyQt6.QtCore import QCoreApplication, QEvent, QUrl
from PyQt6.QtWidgets import QFileDialog, QMessageBox, QPushButton, QWidget
from distribution.macos import finder
from distribution.macos.finder import FinderApplication, main

created = []
launched = []
finder.subprocess.Popen = launched.append
mode = sys.argv[1]
sys.argv = ["sciplot"]

class OpenEvent(QEvent):
    def __init__(self, path):
        super().__init__(QEvent.Type.FileOpen)
        self.path = path
    def url(self):
        return QUrl.fromLocalFile(self.path)

def start(self, arguments, show_empty):
    assert not arguments
    show_empty()

FinderApplication.start = start
class Editor(QWidget):
    def __init__(self, path, **kwargs):
        super().__init__()
        created.append(self)
        self.activations = 0
        self.reopens = 0
    def activateWindow(self):
        self.activations += 1
    def refresh_on_reopen(self):
        self.reopens += 1

stub = types.ModuleType("sciplot_core.plot_editor")
stub.PlotEditor = Editor
sys.modules[stub.__name__] = stub
def exercise(self):
    empty, = self.topLevelWidgets()
    actions = {b.text(): b for b in empty.findChildren(QPushButton)}
    assert set(actions) == {"打开 .sciplot 项目…", "从数据继续已保存的图…", "转换旧绘图项目…", "连接 AI"}
    actions["连接 AI"].click()
    assert len(launched) == 1 and Path(launched[0][0]).name == "sciplot" and launched[0][1:] == ["--welcome"]
    choose = actions["打开 .sciplot 项目…"]
    QFileDialog.getOpenFileName = lambda *a, **kw: ("", "")
    choose.click()
    assert empty.isVisible() and not created
    QFileDialog.getOpenFileName = lambda *a, **kw: ("incorrect.txt", "")
    choose.click()
    warning, = [w for w in self.topLevelWidgets() if isinstance(w, QMessageBox)]
    assert warning.isVisible() and ".sciplot" in warning.text() and empty.isVisible() and not created
    warning.close()

    if mode == "chooser":
        QFileDialog.getOpenFileName = lambda *a, **kw: ("first.sciplot", "")
        choose.click()
    else:
        late_path = str(Path("first.sciplot").absolute())
        QCoreApplication.sendEvent(self, OpenEvent(late_path))
        QCoreApplication.processEvents()
    assert not empty.isVisible()
    first, = created
    first.showMinimized()
    self._open_document(Path("first.sciplot").absolute())
    assert created == [first] and first.activations == 2 and first.reopens == 1 and not first.isMinimized()
    self._open_document(Path("second.sciplot"))
    assert len(created) == 2
    first.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    self._open_document(Path("first.sciplot"))
    assert len(created) == 3
    return 0
FinderApplication.exec = exercise
assert main() == 0
"""
    for mode in ("chooser", "late"):
        result = subprocess.run(
            [sys.executable, "-c", driver, mode], capture_output=True, text=True, timeout=10,
            env=os.environ | {"QT_QPA_PLATFORM": "offscreen"},
        )
        assert result.returncode == 0, result.stderr


def test_finder_reports_distinct_project_open_repairs(tmp_path: Path) -> None:
    missing = tmp_path / "已移动.sciplot"
    denied = tmp_path / "权限受限.sciplot"
    invalid = tmp_path / "损坏.sciplot"
    render_failure = tmp_path / "绘图失败.sciplot"
    for path in (denied, invalid, render_failure):
        path.write_bytes(b"not an archive")
    driver = """
import sys
from pathlib import Path
from subprocess import CalledProcessError
from PyQt6.QtWidgets import QFileDialog, QMessageBox, QPushButton
from distribution.macos.finder import FinderApplication, main
from sciplot_core.plot_editor import PlotEditor
from sciplot_core.project_lifecycle import project_file_catalog as owner

missing, denied, invalid, render_failure = map(Path, sys.argv[1:])
sys.argv = ["sciplot"]
open_project_file = owner.open_project_file
def open_with_denial(path):
    if path == denied:
        raise PermissionError("private temporary path")
    return open_project_file(path)
owner.open_project_file = open_with_denial
load_current = PlotEditor._load_current
def load_with_renderer_failure(self):
    if self.plot == render_failure:
        raise CalledProcessError(1, ["private temporary path"])
    return load_current(self)
PlotEditor._load_current = load_with_renderer_failure

def start(self, arguments, show_empty):
    assert not arguments
    show_empty()
FinderApplication.start = start

def exercise(self):
    empty, = self.topLevelWidgets()
    choose, = (b for b in empty.findChildren(QPushButton) if b.text().startswith("打开"))
    for path, repair in (
        (missing, "从新位置重新打开"),
        (denied, "读取权限"),
        (invalid, "有效的 .sciplot 项目文件"),
        (render_failure, "原生绘图未完成"),
    ):
        def selected(*args, **kwargs):
            return str(path), ""
        QFileDialog.getOpenFileName = selected
        choose.click()
        warning, = [w for w in self.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()]
        assert repair in warning.text(), warning.text()
        assert "private temporary path" not in warning.text()
        assert empty.isVisible()
        warning.close()
    return 0

FinderApplication.exec = exercise
assert main() == 0
"""
    result = subprocess.run(
        [sys.executable, "-c", driver, *map(str, (missing, denied, invalid, render_failure))],
        capture_output=True, text=True, timeout=10, env=os.environ | {"QT_QPA_PLATFORM": "offscreen"},
    )
    assert result.returncode == 0, result.stderr
    assert not missing.exists()
    assert denied.read_bytes() == invalid.read_bytes() == render_failure.read_bytes() == b"not an archive"


def test_finder_opens_sealed_prepared_tts_as_read_only(tmp_path: Path) -> None:
    import shutil

    from test_prepared_tts_project import _prepared_native_archive
    from sciplot_core.project_lifecycle.project_file_summary import project_file_summary

    original = tmp_path / "suite"
    archive, _, _ = _prepared_native_archive(original, changed=False)
    archive = archive.rename(tmp_path / "旧 流变套图.sciplot")
    shutil.rmtree(original)
    before = archive.read_bytes()
    expected = project_file_summary(archive, None)
    assert expected["read_only"]
    driver = """
import json
import sys
from pathlib import Path
from PyQt6.QtCore import QCoreApplication, QEvent, QUrl
from PyQt6.QtWidgets import QMessageBox
from distribution.macos.finder import FinderApplication, main
from sciplot_core.plot_editor import PlotEditor

path = Path(sys.argv[1])
expected = json.loads(sys.argv[2])
sys.argv = ["sciplot"]

class OpenEvent(QEvent):
    def __init__(self):
        super().__init__(QEvent.Type.FileOpen)

    def url(self):
        return QUrl.fromLocalFile(str(path))

def exercise(self):
    QCoreApplication.sendEvent(self, OpenEvent())
    QCoreApplication.processEvents()
    window, = [item for item in self.topLevelWidgets() if isinstance(item, PlotEditor)]
    assert not any(isinstance(item, QMessageBox) for item in self.topLevelWidgets())
    assert window.isVisible() and window.summary == expected
    assert "只读" in window.status.text()
    assert all(figure["figure_id"] in window.status.text() for figure in expected["figures"])
    assert expected["next_step"]["command"] in window.status.text()
    assert not window.review.isEnabled() and not window.export_pdf.isEnabled()
    assert window.viewer is None
    window.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return 0

FinderApplication.exec = exercise
assert main() == 0
"""
    result = subprocess.run(
        [sys.executable, "-c", driver, str(archive), json.dumps(expected)], capture_output=True,
        text=True, timeout=15, env=os.environ | {"QT_QPA_PLATFORM": "offscreen"},
    )
    assert result.returncode == 0, result.stderr
    assert archive.read_bytes() == before


def test_build_refuses_a_checkout_without_compiled_veusz_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from distribution.macos import build

    # Reach the actual build entry point without relying on host tool discovery.
    monkeypatch.setattr(build.sys, "platform", "darwin")
    monkeypatch.setattr(build.shutil, "which", lambda tool: tool)
    repo = tmp_path / "checkout"
    helpers = repo / "third_party/veusz/veusz/helpers"
    helpers.mkdir(parents=True)
    # Source and a different Python ABI are not usable native inputs.
    (helpers / "qtloops.sip").touch()
    (helpers / "qtloops.cpython-999-darwin.so").touch()
    output = tmp_path / "SciPlot.app"
    with pytest.raises(RuntimeError, match="Missing compiled Veusz helpers: qtloops"):
        build_app(repo, output)
    assert not output.exists()


def test_build_refuses_metadata_version_mismatch_before_creating_app(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from distribution.macos import build

    helpers = tmp_path / "third_party/veusz/veusz/helpers"
    helpers.mkdir(parents=True)
    for name in ("qtloops", "qtmml", "recordpaint", "threed", "_nc_cntr"):
        (helpers / (name + build.EXTENSION_SUFFIXES[0])).touch()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "sciplot-core"\nversion = "0.2.0"\n')

    def stale_metadata(name):
        assert name == "sciplot-core"
        return SimpleNamespace(version="0.1.0")

    monkeypatch.setattr(build.sys, "platform", "darwin")
    monkeypatch.setattr(build.shutil, "which", lambda tool: tool)
    monkeypatch.setattr(build, "distribution", stale_metadata)
    output = tmp_path / "SciPlot.app"
    with pytest.raises(RuntimeError, match=r"metadata is 0\.1\.0, but the build source is 0\.2\.0"):
        build_app(tmp_path, output)
    assert not output.exists()
