"""The Mac archive must ship the exact plotting sources and skill used for the build."""

from pathlib import Path
from shutil import copytree
from zipfile import ZipFile

import pytest


@pytest.fixture
def package(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "development"))
    import package_mac

    # A checkout parent can have a generated name. A real module can be named build.
    root = tmp_path / "local.egg-info" / "checkout"
    stage = tmp_path / "stage"
    for name in ("src/sciplot_core/build/control.py", "skill/SKILL.md"):
        source = root / name
        source.parent.mkdir(parents=True)
        source.write_text("original")
    for name in (".DS_Store", "__pycache__/stale.pyc", "old.egg-info/SOURCES.txt"):
        cache = root / "skill" / name
        cache.parent.mkdir(exist_ok=True)
        cache.write_text("generated")
    inventory = {Path("src/sciplot_core/build/control.py"), Path("skill/SKILL.md")}
    snapshot = package_mac.source_snapshot(root, inventory=inventory)
    copytree(root, stage, ignore=package_mac.ignore_generated)
    return package_mac, stage, snapshot, tmp_path / "test.zip"


def test_archive_inventory_is_relative_and_preserves_bundled_runtime(package):
    mac, stage, snapshot, output = package
    runtime = stage / "runtime/packages/module.pyc"
    runtime.parent.mkdir(parents=True)
    runtime.write_bytes(b"compiled dependency")
    mac.archive(stage, output, snapshot)
    with ZipFile(output) as archive:
        assert sorted(archive.namelist()) == [
            "SciPlot/runtime/packages/module.pyc",
            "SciPlot/skill/SKILL.md",
            "SciPlot/src/sciplot_core/build/control.py",
        ]


@pytest.mark.parametrize(
    "name",
    [
        "skill/SKILL.md",
        "src/sciplot_core/extra.py",
        "third_party/veusz/.DS_Store",
        "skill/__pycache__/stale.pyc",
    ],
)
def test_archive_rejects_changed_extra_or_cached_files(package, name):
    mac, stage, snapshot, output = package
    path = stage / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text("unexpected")
    with pytest.raises(RuntimeError, match=path.name):
        mac.archive(stage, output, snapshot)


def test_archive_rejects_missing_module(package):
    mac, stage, snapshot, output = package
    (stage / "src/sciplot_core/build/control.py").unlink()
    with pytest.raises(RuntimeError, match="Missing package source"):
        mac.archive(stage, output, snapshot)


def test_only_tracked_files_enter_the_snapshot(package):
    mac, stage, sources, _ = package
    note = stage / "skill/review-notes.tmp"
    note.write_text("local working note")
    with pytest.raises(ValueError, match="review-notes.tmp"):
        mac.source_snapshot(stage, inventory=set(sources))
    note.unlink()
    (stage / "skill/SKILL.md").unlink()
    with pytest.raises(ValueError, match="SKILL.md"):
        mac.source_snapshot(stage, inventory=set(sources))


def test_archive_and_wheel_require_the_same_rendering_snapshots(package):
    mac, stage, sources, _ = package
    from build_candidate import STYLE_DIR, STYLE_FILES

    folder = Path("src") / STYLE_DIR
    (stage / folder).mkdir(parents=True)
    current = {folder / name for name in STYLE_FILES}
    old = folder / "retired.json"
    for resource in current | {old}:
        (stage / resource).write_text("{}")
    inventory = set(sources) | current
    with pytest.raises(ValueError, match="Untracked package source"):
        mac.source_snapshot(stage, inventory=inventory)
    assert set(mac.source_snapshot(stage, inventory=inventory | {old})) == inventory | {old}


def test_compiler_is_independent_of_host_caches(package, tmp_path, monkeypatch):
    import py_compile
    import sys
    import mac_runtime

    base = (
        Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}"
    )
    jobs = [
        (base / label, tmp_path / "built" / (label + "c"), label)
        for label in ("ctypes/__init__.py", "functools.py")
    ]
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(tmp_path / "host"))
    mac_runtime.compile_modules(jobs)
    before = [out.read_bytes() for _, out, _ in jobs]
    for src, _, label in jobs:
        target = tmp_path / "host" / (label + "c")
        target.parent.mkdir(exist_ok=True, parents=True)
        py_compile.compile(str(src), str(target), doraise=True)
    mac_runtime.compile_modules(jobs)
    assert before == [out.read_bytes() for _, out, _ in jobs]


def test_bundled_scene_dependencies(package):
    mac, stage, _, _ = package
    renderer = stage / "third_party" / "veusz"
    mac.renderer(renderer)
    widgets = renderer / "veusz" / "widgets"
    registered = (widgets / "__init__.py").read_text()
    for part in ("scene3d", "graph3d", "axis3d", "plotters3d", "surface3d"):
        assert (widgets / (part + ".py")).is_file()
        assert "from ." + part + " import " in registered
    assert not (widgets / "function3d.py").exists()
