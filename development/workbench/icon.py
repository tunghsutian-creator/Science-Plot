"""Build the macOS icon from the workbench's vector mark using system tools."""

import argparse
from pathlib import Path
import re
import struct
import subprocess
import tempfile
from xml.etree import ElementTree

UI = Path(__file__).resolve().parents[2] / "src/sciplot_core/study/ui/index.html"


def artwork():
    page = UI.read_text(encoding="utf-8")
    mark = re.search(r'<symbol\b[^>]*\bid="i-brand"[^>]*>.*?</symbol>', page, re.S)
    if not mark:
        raise ValueError(f"Missing SciPlot vector mark in {UI}")
    symbol = ElementTree.fromstring(mark[0])
    tile = symbol.find("rect")
    if (
        symbol.get("viewBox") != "0 0 32 32"
        or tile is None
        or not symbol.findall("path")
    ):
        raise ValueError(f"Unexpected SciPlot vector mark in {UI}")
    # Render the actual paths inline. AppKit has no surrounding page to supply
    # currentColor or a backdrop for the translucent white tile.
    symbol.tag = "g"
    del symbol.attrib["viewBox"]
    symbol.set("stroke", "#18231f")
    symbol.set("stroke-linecap", "round")
    tile.set("fill", "#fafaf6")
    symbol.set("transform", "translate(64 64) scale(28)")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
{ElementTree.tostring(symbol, encoding="unicode")}
</svg>"""


def build(output):
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        source = Path(tmp) / "workbench.svg"
        source.write_text(artwork(), encoding="utf-8")
        master = Path(tmp) / "1024.png"
        # ImageIO recognizes SVG, but sips cannot decode it on all macOS releases.
        subprocess.run(
            ["/usr/bin/swift", "-", source, master],
            check=True,
            text=True,
            input="""
import AppKit
let source = URL(fileURLWithPath: CommandLine.arguments[1])
let output = URL(fileURLWithPath: CommandLine.arguments[2])
guard let image = NSImage(contentsOf: source),
      let tiff = image.tiffRepresentation,
      let bitmap = NSBitmapImageRep(data: tiff),
      bitmap.pixelsWide == 1024, bitmap.pixelsHigh == 1024,
      let data = bitmap.representation(using: .png, properties: [:]) else { exit(1) }
try data.write(to: output)
""",
        )
        # ICNS PNG entries. Use the same pixels for equal-size Retina variants.
        entries = {
            16: (b"icp4",),
            32: (b"icp5", b"ic11"),
            64: (b"ic12",),
            128: (b"ic07",),
            256: (b"ic08", b"ic13"),
            512: (b"ic09", b"ic14"),
            1024: (b"ic10",),
        }
        body = bytearray()
        for size, kinds in entries.items():
            target = Path(tmp) / f"{size}.png"
            if target != master:
                subprocess.run(
                    ["/usr/bin/sips", "-Z", str(size), master, "--out", target],
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
            data = target.read_bytes()
            if struct.unpack(">II", data[16:24]) != (size, size):
                raise ValueError(f"Unexpected icon dimensions for {target.name}")
            for kind in kinds:
                body.extend(struct.pack(">4sI", kind, len(data) + 8))
                body.extend(data)
        output.write_bytes(struct.pack(">4sI", b"icns", len(body) + 8) + body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
