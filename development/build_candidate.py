"""Produce the portable core only. No checkout tests, launcher probes or runtime are bundled."""

from __future__ import annotations
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
GENERATED = (".DS_Store", ".git", "__pycache__", "*.egg-info", "*.pyc", "*.pyo")
ignore_generated = shutil.ignore_patterns(*GENERATED)
STYLE_DIR = Path("sciplot_core/rendering_contract/styles")
STYLE_FILES = frozenset(
    {
        "sciplot-house-style-v5.json",
        "sciplot-enclosed-v5.json",
        "sciplot-minimal-v5.json",
        "sciplot-composition-v5.json",
        "sciplot-house-style-v4.json",
        "sciplot-enclosed-v4.json",
        "sciplot-minimal-v4.json",
        "sciplot-composition-v4.json",
        "sciplot-figure-composition-v4.json",
    }
)


def build(output=None):
    output = Path(output).resolve() if output else ROOT / "dist"
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as tmp:
        scratch = Path(tmp)
        shutil.copytree(ROOT / "src", scratch / "src", ignore=ignore_generated)
        for filename in ("pyproject.toml", "LICENSE", "README.md"):
            shutil.copyfile(ROOT / filename, scratch / filename)
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "from setuptools.build_meta import build_wheel; print(build_wheel('wheel'))",
            ],
            cwd=scratch,
            env={**os.environ, "SOURCE_DATE_EPOCH": "1704067200"},
            capture_output=True,
            text=True,
            check=False,
            timeout=25,
        )
        if result.returncode:
            raise RuntimeError(result.stderr[-2000:])
        (wheel,) = (scratch / "wheel").glob("*.whl")
        with ZipFile(wheel) as bundle:
            members = set(bundle.namelist())
            required = {
                "sciplot_core/rendering_contract/rules.json",
                "sciplot_core/rendering_contract/ontology.json",
                "sciplot_core/rendering_contract/journals.json",
                "sciplot_core/rendering_contract/styles/sciplot-house-style-v4.json",
                "sciplot_core/cli/__main__.py",
            }
            domains = "sciplot_core/rendering_contract/domains/"
            expected_domains = {
                domains + file.name for file in (ROOT / "src" / domains).glob("*.json")
            }
            if (
                len(expected_domains) != 7
                or {m for m in members if m.startswith(domains)} != expected_domains
            ):
                raise RuntimeError("Wheel must contain exactly the seven built-in domains.")
            styles = STYLE_DIR.as_posix() + "/"
            expected = {styles + name for name in STYLE_FILES}
            if {name for name in members if name.startswith(styles)} != expected:
                raise RuntimeError("Wheel must contain exactly the current rendering snapshots.")
            if not required <= members or any(
                set(name.split("/"))
                & {
                    "tests",
                    "mcp_server",
                    "visual_review",
                    "task_review_assets",
                    "plot_editor.py",
                    "review.py",
                    "verification",
                    "smoke",
                    "acceptance",
                    "checks",
                    "development",
                    "project_store",
                    "project_lifecycle",
                    "workflow",
                    "semantic_sources",
                    "materials_rules",
                }
                or name.endswith("_probe.py")
                for name in members
            ):
                raise RuntimeError("Incorrect daily package boundary.")
            assert bundle.testzip() is None
        dest = output / wheel.name
        wheel.replace(dest)
    print(dest, len(members), "files", dest.stat().st_size, "bytes")
    return dest


if __name__ == "__main__":
    build()
