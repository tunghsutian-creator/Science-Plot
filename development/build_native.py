"""Generate the four offscreen Veusz helpers from this checkout, linked to the staged Qt."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
import tomllib

import numpy
from build_candidate import ROOT

HELPERS = ("qtloops", "recordpaint", "qtmml", "threed")
INTERFACES = ("QtCore", "QtGui", "QtXml", "QtWidgets")


def checked_headers(qt_version):
    repo = Path(os.getenv("SCIPLOT_RUNTIME_REPO", ROOT))
    headers = Path(os.getenv("SCIPLOT_QT_HEADERS", repo / ".local/runtime/qt/lib"))
    includes = [headers / f"{k}.framework/Headers" for k in INTERFACES]
    if not all(path.is_dir() for path in includes):
        raise RuntimeError("Select the build-time Qt headers with SCIPLOT_QT_HEADERS.")
    for name, include in zip(INTERFACES, includes, strict=True):
        version = include / f"{name.lower()}version.h"
        expected = f'#define {name.upper()}_VERSION_STR "{qt_version}"'
        if expected not in version.read_text().splitlines():
            raise RuntimeError(
                f"{name} headers must match the packaged Qt {qt_version}. Set SCIPLOT_QT_HEADERS."
            )
    return headers, includes


def build_helpers(output, qt, qt_version):
    headers, includes = checked_headers(qt_version)
    bindings = Path(sysconfig.get_path("platlib")) / "PyQt6/bindings"
    abi = tomllib.loads((bindings / "QtCore/QtCore.toml").read_text())[
        "sip-abi-version"
    ]
    frameworks = [qt / f"{name}.framework/Versions/A" / name for name in INTERFACES]
    target = sysconfig.get_config_var("MACOSX_DEPLOYMENT_TARGET")
    rpath = "@loader_path/" + os.path.relpath(qt, output)

    def compile_helper(name):
        src = ROOT / "third_party/veusz/src" / name
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "pyproject.toml").write_text(f"""
[build-system]
requires = ["sip>=6.8,<7"]
build-backend = "sipbuild.api"
[project]
name = "{name}"
version = "4.2.1"
[tool.sip.project]
sip-include-dirs = {json.dumps([str(bindings)])}
abi-version = "{abi}"
build-dir = "build"
sip-module = "PyQt6.sip"
sip-files-dir = {json.dumps(str(src))}
[tool.sip.bindings.{name}]
pep484-pyi = false
protected-is-public = false
concatenate = 1
""")
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "sipbuild.tools.build",
                    "--quiet",
                    "--no-compile",
                ],
                cwd=folder,
                check=True,
            )
            generated = folder / "build" / name
            paths = [
                src,
                generated,
                folder / "build",
                Path(sysconfig.get_path("include")),
                Path(numpy.get_include()),
                *includes,
            ]
            dest = output / (name + sysconfig.get_config_var("EXT_SUFFIX"))
            subprocess.run(
                [
                    "/usr/bin/clang++",
                    "-std=c++17",
                    "-O2",
                    "-DNDEBUG",
                    "-fvisibility=hidden",
                    "-Wno-deprecated-declarations",
                    "-fPIC",
                    "-bundle",
                    "-undefined",
                    "dynamic_lookup",
                    f"-mmacosx-version-min={target}",
                    "-F",
                    headers,
                    f"-Wl,-rpath,{rpath}",
                    "-Wl,-x",
                    *(
                        f"-ffile-prefix-map={base}={label}"
                        for base, label in (
                            (folder, "generated"),
                            (src, "src"),
                            (bindings, "PyQt6/bindings"),
                            (headers, "Qt"),
                            (Path(sys.prefix), "python"),
                        )
                    ),
                    *(f"-I{item}" for item in paths),
                    *sorted(src.glob("*.cpp")),
                    *sorted(generated.glob("*.cpp")),
                    *frameworks,
                    "-o",
                    dest,
                ],
                cwd=folder,
                check=True,
            )
            if b"/Users/" in dest.read_bytes():
                raise RuntimeError(f"Unexpected local build path in {name}.")
            subprocess.run(["/usr/bin/codesign", "--verify", dest], check=True)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(compile_helper, HELPERS))
