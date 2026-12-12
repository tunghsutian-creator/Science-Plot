from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.comprehensive


def test_skill_wrapper_preserves_callers_working_directory(tmp_path: Path) -> None:
    source = tmp_path / "relative_input.csv"
    source.write_text("x,y\n0,1\n", encoding="utf-8")
    repo_root = Path(__file__).resolve().parents[1]
    wrapper = repo_root / "skill" / "scripts" / "sciplot"

    completed = subprocess.run(
        [str(wrapper), "inspect", source.name, "--json"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(completed.stdout)

    # The relative source exists only in ``tmp_path``. A successful inspection
    # therefore proves that the wrapper did not change into the repository.
    assert payload["model"]
    assert isinstance(payload["recommendations"], list)

    # A skill linked into the agent directory must still bind to this checkout.
    skill = tmp_path / "installed skill"
    skill.symlink_to(repo_root / "skill", target_is_directory=True)
    probe = tmp_path / "runtime-paths"
    probe.write_text('#!/bin/sh\nprintf "%s\\n" "$SCIPLOT_REPO" "$SCIPLOT_RUNTIME_REPO" "$SCIPLOT_SOURCE_ROOT"\n')
    probe.chmod(0o700)
    env = os.environ.copy()
    for key in ("SCIPLOT_REPO", "SCIPLOT_RUNTIME_REPO", "SCIPLOT_SOURCE_ROOT"):
        env.pop(key, None)
    env["SCIPLOT_PYTHON"] = str(probe)
    actual = subprocess.check_output([str(skill / "scripts" / "sciplot"), "doctor"],
                                     cwd=tmp_path, env=env, text=True)
    assert actual.splitlines() == [str(repo_root), str(repo_root), str(repo_root / "src")]
