"""Build and verify the standalone Mac launcher. Does not install the app."""

from pathlib import Path
import plistlib
import re
from subprocess import run
from tempfile import TemporaryDirectory

from icon import build as build_icon

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUTPUT = ROOT / "outputs/GlassPilot/launcher"
APP = "SciPlot 工作台"
EXECUTABLE = "SciPlotWorkbench"


def build():
    version = re.search(
        r'__version__ = "([0-9.]+)(a[0-9]+)?"',
        (ROOT / "src/sciplot_core/__init__.py").read_text(),
    )
    if not version:
        raise ValueError("Cannot read SciPlot version")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT) as staging:
        app = Path(staging) / f"{APP}.app"
        contents = app / "Contents"
        binary = contents / "MacOS" / EXECUTABLE
        binary.parent.mkdir(parents=True)
        (contents / "Resources").mkdir()
        info = dict(
            CFBundleName=APP,
            CFBundleDisplayName=APP,
            CFBundleIdentifier="org.sciplot.workbench",
            CFBundleExecutable=EXECUTABLE,
            CFBundleIconFile="Workbench.icns",
            CFBundlePackageType="APPL",
            CFBundleDevelopmentRegion="zh_CN",
            CFBundleShortVersionString=version[1],
            CFBundleVersion=version[1] + (version[2] or ""),
            LSMinimumSystemVersion="13.0",
            LSUIElement=True,
            NSDocumentsFolderUsageDescription="打开课题工程，并在文稿中创建你指定的新课题。",
            CFBundleDocumentTypes=[
                dict(
                    CFBundleTypeName="课题工程",
                    CFBundleTypeRole="Viewer",
                    LSHandlerRank="None",
                    LSItemContentTypes=["public.folder"],
                )
            ],
        )
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        run(
            [
                "/usr/bin/swiftc", "-swift-version", "5", "-Osize",
                "-module-cache-path", OUTPUT / "cache",
                "-target", "arm64-apple-macos13.0",
                HERE / "Study.swift", HERE / "main.swift", "-o", binary,
            ],
            check=True,
        )
        build_icon(contents / "Resources/Workbench.icns")
        run(["/usr/bin/codesign", "--force", "--sign", "-", app], check=True)
        run(["/usr/bin/codesign", "--verify", "--strict", app], check=True)
        dest = OUTPUT / app.name
        if dest.exists():
            dest.rename(Path(staging) / "Previous.app")
        app.rename(dest)
        print(dest)


if __name__ == "__main__":
    build()
