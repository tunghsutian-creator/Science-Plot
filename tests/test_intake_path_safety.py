"""Intake ZIP must not follow symlinks."""

from pathlib import Path

import pytest

from sciplot_core import intake


def test_intake_zip_refuses_symlink_entries(tmp_path: Path) -> None:
    project_dir = tmp_path / "output" / "project"
    project_dir.mkdir(parents=True)
    (project_dir / "manifest.json").write_text("{}", encoding="utf-8")
    external = tmp_path / "external.txt"
    external.write_text("external", encoding="utf-8")
    (project_dir / "external-link.txt").symlink_to(external)
    zip_path = project_dir.parent / "project.zip"

    with pytest.raises(PermissionError, match="symlink-backed project entry"):
        intake._write_zip(project_dir, zip_path)

    assert not zip_path.exists()
