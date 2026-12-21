"""The Mac archive must ship the exact plotting sources and skill used for the build."""

from pathlib import Path
from shutil import copytree
from zipfile import ZipFile

import pytest


@pytest.fixture
def package(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "development")
    )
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
    snapshot = package_mac.source_snapshot(root)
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
