"""Prepare a private Mac runtime directory. Never touch the active user launcher."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import os
import shutil
import sysconfig

from build_candidate import ROOT, build

# Keep source for building the extensions in the development checkout.
# Only these modules register widget types or data commands in the renderer.
PARTS = {
    "": "__init__ qtall embed",
    "helpers": "__init__",
    "widgets": """__init__ widget axis axisbroken axisticks controlgraph graph grid plotters
                pickable point textlabel page root key image colorbar shape line bar polygon
                boxplot nonorthgraph""",
    "dataimport": "__init__ base simpleread defn_standard defn_twod defn_nd",
    "plugins": "__init__ field datasetplugin",
}
# controlgraph imports threed while registering the ordinary 2-D axes.
NATIVE = ("qtloops", "recordpaint", "qtmml", "threed")


def signature(root):
    digest = sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and p != root / "INSTALL.json":
            digest.update(p.relative_to(root).as_posix().encode() + b"\0")
            digest.update(sha256(p.read_bytes()).digest())
    return digest.hexdigest()


def renderer(target):
    original = ROOT / "third_party/veusz"
    src = original / "veusz"
    dest = target / "veusz"
    dest.mkdir(parents=True)
    for name in ("COPYING", "AUTHORS", "VERSION"):
        shutil.copyfile(original / name, target / name)
    for part in ("document", "datasets", "setting", "utils"):
        shutil.copytree(
            src / part,
            dest / part,
            ignore=shutil.ignore_patterns(
                "__pycache__", "vzsamp.py", "fitlm.py", "*.pyc"
            ),
        )
    for part, names in PARTS.items():
        (dest / part).mkdir(exist_ok=True)
        for name in names.split():
            shutil.copyfile(src / part / f"{name}.py", dest / part / f"{name}.py")
    # Keep each upstream license. Drop registration of windows, dialogs,
    # network plugins, fitting, external readers and unused drawing types.
    for part in ("widgets", "dataimport", "plugins", "utils"):
        path = dest / part / "__init__.py"
        lines = []
        for original_line in path.read_text().splitlines():
            line = original_line
            if (
                part == "widgets"
                and line.startswith("from .")
                and line.split()[1][1:] not in PARTS[part].split()
            ):
                continue
            if part == "dataimport" and line.startswith("from . import "):
                line = line.split(",")[0]
                if line.split()[-1] not in PARTS[part].split():
                    continue
            if part == "plugins" and any(
                x in line for x in ("importplugin", "toolsplugin", "votable")
            ):
                continue
            if part == "utils" and "from .fitlm" in line:
                continue
            lines.append(line)
        path.write_text("\n".join(lines) + "\n")
    runtime = Path(os.getenv("SCIPLOT_RUNTIME_REPO", ROOT.parent / "research-plots"))
    for name in NATIVE:
        filename = name + sysconfig.get_config_var("EXT_SUFFIX")
        helper = runtime / "third_party/veusz/veusz/helpers" / filename
        shutil.copy2(helper, dest / "helpers" / filename)
    (target / "SCIPLOT-NOTICE").write_text(
        "SciPlot local subset of Veusz 4.2.1 (GPL-2.0-or-later), 2026-12-12.\n"
        "Modified package registration for offscreen PDF and TIFF only.\n"
        "See development/package_mac.py and docs/THIRD_PARTY_NOTICES.md in the checkout.\n"
    )


def package():
    wheel = build()
    with TemporaryDirectory(dir=wheel.parent) as scratch:
        stage = Path(scratch)
        with ZipFile(wheel) as z:
            z.extractall(stage / "src")
        renderer(stage / "third_party/veusz")
        shutil.copytree(ROOT / "skill", stage / "skill")
        for f in ("LICENSE", "docs/THIRD_PARTY_NOTICES.md"):
            shutil.copyfile(ROOT / f, stage / Path(f).name)
        sha = signature(stage)
        record = {
            "version": wheel.name.split("-")[1],
            "sha256": sha,
            "core_sha256": sha256(wheel.read_bytes()).hexdigest(),
        }
        (stage / "INSTALL.json").write_text(json.dumps(record, indent=2) + "\n")
        dest = wheel.parent / "mac"
        if dest.exists():
            if dest.is_symlink() or not (dest / "INSTALL.json").is_file():
                raise ValueError("Refusing to replace an unrelated directory.")
            shutil.rmtree(dest)
        stage.rename(dest)
        print(dest, sha)


if __name__ == "__main__":
    package()
