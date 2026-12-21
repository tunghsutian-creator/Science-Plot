"""Assemble the private Apple Silicon runtime from the build environment only."""

from importlib.metadata import distribution
import os
from pathlib import Path
import platform
import json
import tomllib
from tempfile import TemporaryDirectory
import shutil
from subprocess import check_output, run
import sys
import sysconfig
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from build_native import build_helpers, checked_headers
from build_candidate import ROOT

# Distribution ownership is explicit. Never copy site-packages, .pth hooks or a venv.
PACKAGES = {
    "numpy": ("numpy",),
    "openpyxl": ("openpyxl",),
    "et_xmlfile": ("et_xmlfile",),
    "xlrd": ("xlrd",),
    "pillow": ("PIL",),
    "jsonschema": ("jsonschema",),
    "jsonschema_specifications": ("jsonschema_specifications",),
    "attrs": ("attr", "attrs"),
    "referencing": ("referencing",),
    "rpds-py": ("rpds",),
    "typing_extensions": ("typing_extensions.py",),
    "PyQt6": ("PyQt6/__init__.py", "PyQt6/uic"),
    "PyQt6-Qt6": (),
    "PyQt6-sip": (),
}
QT = ("Core", "Gui", "Widgets", "PrintSupport", "Svg", "SvgWidgets", "Pdf")
EXCLUDE = {
    "__pycache__",
    "test",
    "tests",
    "testing",
    "benchmarks",
    "examples",
    "include",
    "f2py",
    "distutils",
}
STDLIB_SKIP = {
    "lib-dynload",
    "site-packages",
    "ensurepip",
    "tkinter",
    "turtledemo",
    "idlelib",
    "venv",
    "unittest",
}
# These link to Homebrew libraries. Decimal and hashing have standard fallbacks.
NO_DYNLIB = {"_decimal", "_hashlib", "_ssl", "_sqlite3", "_lzma", "_zstd"}


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink() or not src.is_file():
        raise ValueError(f"Expected regular build input: {src}")
    shutil.copy(src, dst)


def patch(path, *args):
    """Change only staged Mach-O copies, then renew their local ad-hoc signatures."""
    run(["/usr/bin/install_name_tool", *args, path], capture_output=True, check=True)
    run(
        ["/usr/bin/codesign", "-f", "-s", "-", "--timestamp=none", path],
        capture_output=True,
        check=True,
    )
    run(["/usr/bin/codesign", "--verify", path], check=True)


def dependencies(*files):
    output = check_output(["/usr/bin/otool", "-arch", "arm64", "-L", *files], text=True)
    result = {}
    current = None
    for line in output.splitlines():
        if line.startswith("\t"):
            result[current].append(line.strip().split(" (compatibility version")[0])
        elif line.endswith(":"):
            current = Path(line.removesuffix(":").removesuffix(" (architecture arm64)"))
            result[current] = []
    if result.keys() != set(files):
        raise ValueError("Cannot account for every Mach-O file.")
    # The LC_ID_DYLIB install name identifies the library, it is not a dependency.
    identities = check_output(
        ["/usr/bin/otool", "-arch", "arm64", "-D", *files], text=True
    )
    for line in identities.splitlines():
        if line.endswith(":"):
            current = Path(line.removesuffix(":").removesuffix(" (architecture arm64)"))
        elif line and result[current][:1] == [line]:
            result[current].pop(0)
    return result


def check_build():
    """Fail before staging a wheel when build inputs and Qt do not match."""
    from packaging.requirements import Requirement

    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    dependencies = config["project"]["optional-dependencies"]["mac-build"]
    for item in config["build-system"]["requires"] + dependencies:
        spec = Requirement(item)
        version = distribution(spec.name).version
        if version not in spec.specifier:
            raise ValueError(f"Building requires {spec}, found {version}.")
    checked_headers(distribution("PyQt6-Qt6").version)


def compile_modules(jobs):
    """Isolate CPython's interned strings from the caller and its bytecode cache."""
    with TemporaryDirectory() as empty:
        run(
            [
                sys.executable,
                "-I",
                "-B",
                "-S",
                "-X",
                f"pycache_prefix={empty}",
                ROOT / "development/compile_modules.py",
            ],
            check=True,
            input=json.dumps(jobs, default=os.fspath),
            text=True,
        )


def interpreter(root):
    base = Path(sys.base_prefix)
    py = f"python{sys.version_info.major}.{sys.version_info.minor}"
    command = root / "bin/python"
    library = root / "lib/Python"
    copy(base / "Resources/Python.app/Contents/MacOS/Python", command)
    copy(base / "Python", library)
    copy(base.parents[3] / "LICENSE", root / "LICENSE-Python")
    (python_id,) = [p for p in dependencies(command)[command] if p.endswith("/Python")]
    patch(command, "-change", python_id, "@loader_path/../lib/Python")
    patch(library, "-id", "@loader_path/Python")
    stdlib = base / "lib" / py
    # Static paths, no host cache or host filenames. Keep early bootstrap modules
    # uncompressed so encodings can load before the zlib extension.
    archive = root / "lib" / (py.replace(".", "") + ".zip")
    with TemporaryDirectory() as tmp, ZipFile(archive, "w") as z:
        jobs = []
        for folder, dirs, files in os.walk(stdlib):
            dirs[:] = sorted(set(dirs) - EXCLUDE - STDLIB_SKIP)
            for name in sorted(files):
                if name.endswith(".py"):
                    path = Path(folder) / name
                    label = path.relative_to(stdlib).as_posix()
                    jobs.append((path, Path(tmp) / (label + "c"), label))
        compile_modules(jobs)
        for _, bytecode, label in jobs:
            info = ZipInfo(label + "c")
            if not label.startswith(("encodings/", "codecs.", "io.")):
                info.compress_type = ZIP_DEFLATED
            z.writestr(info, bytecode.read_bytes())
    for src in (stdlib / "lib-dynload").glob("*.so"):
        module = src.name.split(".")[0]
        if (
            module not in NO_DYNLIB
            and not module.startswith(("_test", "xx"))
            and not module.endswith("_test")
        ):
            copy(src, root / "lib" / py / "lib-dynload" / src.name)
    return [command, library]


def image_libraries(dist):
    """Only the core decoder and its actual dependency tree serve workbook images."""
    pil = Path(dist.locate_file("PIL"))
    (core,) = pil.glob("_imaging.*.so")
    graph = dependencies(core, *(pil / ".dylibs").glob("*.dylib"))
    pending, needed = [core], set()
    while pending:
        path = pending.pop()
        if path not in needed:
            needed.add(path)
            for ref in graph[path]:
                if ref.startswith("@loader_path/"):
                    pending.append(
                        (path.parent / ref.removeprefix("@loader_path/")).resolve()
                    )
    return needed


def modules(dest):
    packages, jobs = {}, []
    for name, roots in PACKAGES.items():
        dist = distribution(name)
        packages[name] = dist.version
        images = image_libraries(dist) if name == "pillow" else None
        licenses = 0
        for part in dist.files or ():
            key = part.as_posix()
            info = part.parts[0].endswith(".dist-info")
            if info:
                license_file = any(
                    s.lower().startswith(("licen", "copying", "notice"))
                    for s in part.parts[1:]
                )
                if not license_file and part.name != "METADATA":
                    continue
                licenses += int(license_file)
            elif not any(key == r or key.startswith(r + "/") for r in roots):
                continue
            elif set(part.parts) & EXCLUDE or part.suffix in {
                ".pyc",
                ".pyi",
                ".h",
                ".a",
                ".pxd",
                ".pyx",
                ".pth",
            }:
                continue
            if (
                images
                and part.suffix in {".so", ".dylib"}
                and dist.locate_file(part) not in images
            ):
                continue
            if ".." in part.parts or part.is_absolute():
                raise ValueError(f"Unexpected package member: {part}")
            if part.suffix == ".py" and name != "PyQt6":
                jobs.append(
                    (dist.locate_file(part), (dest / part).with_suffix(".pyc"), key)
                )
            else:
                copy(dist.locate_file(part), dest / part)
        if not licenses:
            raise ValueError(f"Missing license for {name}")
    compile_modules(jobs)
    return packages


def qt(dest, helpers, qt_version):
    # A separate wheel may supply frameworks without changing the active venv.
    runtime = distribution("PyQt6-Qt6").locate_file("PyQt6")
    binding = Path(sysconfig.get_path("platlib")) / "PyQt6"
    for mod in QT:
        key = "Qt" + mod + ".abi3.so"
        target = dest / key
        src = binding / key
        # All other dependencies in this build target Apple Silicon.
        if "x86_64" in check_output(["/usr/bin/lipo", "-archs", src], text=True):
            run(["/usr/bin/lipo", src, "-thin", "arm64", "-output", target], check=True)
        else:
            copy(src, target)
    (sip,) = binding.glob("sip.*.so")
    copy(sip, dest / sip.name)
    for name in (*QT, "DBus", "Network", "Xml"):
        key = f"Qt6/lib/Qt{name}.framework/Versions/A/Qt{name}"
        copy(runtime / key, dest / key)
    for plugin in (
        "platforms/libqoffscreen",
        "imageformats/libqtiff",
        "imageformats/libqjpeg",
    ):
        key = "Qt6/plugins/" + plugin + ".dylib"
        copy(runtime / key, dest / key)
    build_helpers(helpers, dest / "Qt6/lib", qt_version)


def bundle(stage):
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise ValueError("Build this release on the target Apple Silicon Mac.")
    root = stage / "runtime"
    programs = interpreter(root)
    versions = modules(root / "packages")
    qt(
        root / "packages/PyQt6",
        stage / "third_party/veusz/veusz/helpers",
        versions["PyQt6-Qt6"],
    )
    files = programs + [
        f
        for f in stage.rglob("*")
        if f.suffix in {".so", ".dylib"}
        or f.parent.name == "A"
        and f.name.startswith("Qt")
    ]
    for f, refs in dependencies(*files).items():
        for ref in refs:
            if ref.startswith(("/usr/lib/", "/System/Library/")):
                continue
            if ref.startswith("@loader_path/"):
                resolved = (f.parent / ref.removeprefix("@loader_path/")).resolve(
                    strict=True
                )
                if resolved.is_relative_to(stage) and resolved.is_file():
                    continue
            if ref.startswith("@rpath/"):
                rel = ref.removeprefix("@rpath/")
                if rel == f.name or (root / "packages/PyQt6/Qt6/lib" / rel).is_file():
                    continue
            raise ValueError(f"Unbundled native reference in {f.name}: {ref}")
    return dict(
        platform="macos-arm64",
        python=platform.python_version(),
        distributions=versions,
        native_files=len(files),
    )
