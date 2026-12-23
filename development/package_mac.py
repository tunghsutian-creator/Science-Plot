"""Prepare a private Mac runtime directory. Never touch the active user launcher."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import ctypes
import json
import subprocess
import os
import shutil
import sys

from build_candidate import ROOT, STYLE_DIR, STYLE_FILES, build, ignore_generated
from mac_runtime import bundle, check_build

SOURCE_DIRS = (Path("src/sciplot_core"), Path("skill"))


def tracked_files(root, *trees):
    data = subprocess.check_output(["git", "ls-files", "-z", "--", *trees], cwd=root)
    return {Path(os.fsdecode(p)) for p in data.split(b"\0") if p}


def source_snapshot(root, *, inventory=None):
    """The Git index owns membership. The working tree supplies the bytes."""
    if inventory is None:
        inventory = tracked_files(root, *SOURCE_DIRS)
    files = {}
    for tree in SOURCE_DIRS:
        for path in (root / tree).rglob("*"):
            relative = path.relative_to(root)
            if ignore_generated("", relative.parts):
                continue
            if path.is_symlink():
                raise ValueError(f"Unexpected source link: {relative}")
            if path.is_file():
                if relative not in inventory:
                    raise ValueError(f"Untracked package source: {relative}")
                files[relative] = sha256(path.read_bytes()).digest()
    missing = inventory - files.keys()
    if missing:
        raise ValueError(f"Missing tracked source: {min(missing)}")
    # Check the whole checkout first. Only active rendering resources ship in the wheel.
    return {
        name: digest
        for name, digest in files.items()
        if name.parent != Path("src") / STYLE_DIR
        or name.suffix != ".json"
        or name.name in STYLE_FILES
    }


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


def renderer(target):
    original = ROOT / "third_party/veusz"
    src = original / "veusz"
    dest = target / "veusz"
    dest.mkdir(parents=True)
    for name in ("COPYING", "AUTHORS", "VERSION"):
        shutil.copyfile(original / name, target / name)
    for part in ("document", "datasets", "setting", "utils"):
        for file in tracked_files(ROOT, src / part):
            if file.name in {"vzsamp.py", "fitlm.py"}:
                continue
            if file.suffix != ".py" or (ROOT / file).is_symlink():
                raise ValueError(f"Unexpected renderer source: {file}")
            out = dest / file.relative_to(src.relative_to(ROOT))
            out.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / file, out)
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
            if part == "plugins" and any(x in line for x in ("importplugin", "toolsplugin")):
                continue
            if part == "utils" and "from .fitlm" in line:
                continue
            lines.append(line)
        path.write_text("\n".join(lines) + "\n")
    (target / "SCIPLOT-NOTICE").write_text(
        "SciPlot local subset of Veusz 4.2.1 (GPL-2.0-or-later), 2026-12-12.\n"
        "Modified package registration for offscreen PDF and TIFF only.\n"
        "See development/package_mac.py and docs/THIRD_PARTY_NOTICES.md in the checkout.\n"
    )


def check_and_replace(stage, dest, sha):
    from sciplot_core.foundation.file_hashing import package_sha256

    with TemporaryDirectory() as home:
        command = [stage / "skill/scripts/sciplot", "doctor", "--json"]
        result = subprocess.run(
            command,
            cwd=home,
            env={"HOME": home, "TMPDIR": home, "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode or json.loads(result.stdout).get("package_sha256") != sha:
            raise RuntimeError(
                f"Isolated startup failed. {result.stdout[:1000]} {result.stderr[-1800:]}"
            )
    if dest.is_symlink():
        raise ValueError("Refusing to replace a symbolic link.")
    if not dest.exists():
        stage.rename(dest)
        return
    if (
        not (dest / "skill/scripts/sciplot").is_file()
        or not (dest / "INSTALL.json").is_file()
        or json.loads((dest / "INSTALL.json").read_bytes()).get("sha256") != package_sha256(dest)
    ):
        raise ValueError("Refusing to replace an unrelated directory.")
    # Atomic exchange. The old, verified candidate now occupies the temporary slot.
    swap = ctypes.CDLL(None, use_errno=True).renamex_np
    swap.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    swap.restype = ctypes.c_int
    if swap(os.fsencode(stage), os.fsencode(dest), 0x2):  # RENAME_SWAP
        raise OSError(ctypes.get_errno(), "Unable to exchange candidate directories.")


def archive(stage, path, sources):
    """A local-only transport with stable timestamps, modes and no project files."""
    pending = sources.copy()
    with ZipFile(path, "w") as bundle:
        for file in sorted(stage.rglob("*")):
            if file.is_symlink():
                raise ValueError(f"Unexpected archive link: {file}")
            if file.is_file():
                relative = file.relative_to(stage)
                if file.name == ".DS_Store" or "__pycache__" in relative.parts:
                    raise RuntimeError(f"Untracked cache in package: {relative}")
                data = file.read_bytes()
                if (
                    relative.parts[0] == "src"
                    and not relative.parts[1].endswith(".dist-info")
                    or relative.parts[0] == "skill"
                ):
                    if pending.pop(relative, None) != sha256(data).digest():
                        raise RuntimeError(f"Unexpected or changed package source: {relative}")
                item = ZipInfo("SciPlot/" + relative.as_posix())
                item.external_attr = (0o100755 if file.stat().st_mode & 0o111 else 0o100644) << 16
                item.compress_type = ZIP_DEFLATED
                bundle.writestr(item, data)
    if pending:
        raise RuntimeError(f"Missing package source: {min(pending)}")
    with ZipFile(path) as bundle:
        if bundle.testzip() is not None:
            raise ValueError("Corrupt Mac archive.")


def package():
    sys.path.insert(0, str(ROOT / "src"))
    from sciplot_core.foundation.file_hashing import package_sha256

    check_build()
    sources = source_snapshot(ROOT)
    wheel = build()
    with TemporaryDirectory(dir=wheel.parent) as scratch:
        stage = Path(scratch)
        with ZipFile(wheel) as z:
            z.extractall(stage / "src")
        renderer(stage / "third_party/veusz")
        shutil.copytree(ROOT / "skill", stage / "skill", ignore=ignore_generated)
        for f in ("LICENSE", "docs/THIRD_PARTY_NOTICES.md"):
            shutil.copyfile(ROOT / f, stage / Path(f).name)
        runtime = bundle(stage)
        (stage / "runtime/versions.json").write_text(
            json.dumps(runtime, sort_keys=True, indent=2) + "\n"
        )
        sha = package_sha256(stage)
        record = {
            "version": wheel.name.split("-")[1],
            "sha256": sha,
            "core_sha256": sha256(wheel.read_bytes()).hexdigest(),
        }
        (stage / "INSTALL.json").write_text(json.dumps(record, indent=2) + "\n")
        dest = wheel.parent / "mac"
        with TemporaryDirectory(dir=wheel.parent) as work:
            package_file = Path(work) / f"SciPlot-{record['version']}-macos-arm64.zip"
            archive(stage, package_file, sources)
            check_and_replace(stage, dest, sha)
            installed = package_file.replace(wheel.parent / package_file.name)
        print(dest, sha)
        print(installed, sha256(installed.read_bytes()).hexdigest())


if __name__ == "__main__":
    package()
