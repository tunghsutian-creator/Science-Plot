"""Compare print-scale SVG glyphs with native PDF ink using the workbench Chromium."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image
import pymupdf

from test_svg_text import TITLES, render_labels


BROWSER = """
const fs = require('node:fs')
const {chromium} = require('playwright')
;(async()=>{
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({viewport:{width:2600,height:1600}})
    for(const file of process.argv.slice(1)){
      await page.setContent('<body style="margin:0">'+fs.readFileSync(file,'utf8'))
      await page.evaluate(async()=>{
        const svg = document.querySelector('svg')
        const {width,height} = svg.viewBox.baseVal
        svg.style.width = width*10+'px'
        svg.style.height = height*10+'px'
        await document.fonts.ready
      })
      await page.screenshot({path:file+'.png'})
    }
  } finally {
    await browser.close()
  }
})().catch(e=>{console.error(e); process.exitCode=1})
"""


def verify(folder):
    paths = [folder / f"{key}.svg" for key in TITLES]
    subprocess.run(["node", "-e", BROWSER, *paths], check=True)
    errors = []
    for svg in paths:
        with pymupdf.open(svg.with_suffix(".pdf")) as doc, Image.open(str(svg) + ".png") as image:
            page = doc[0]
            pixels = page.get_pixmap(dpi=720, colorspace=pymupdf.csGRAY)
            native = Image.frombytes("L", (pixels.width, pixels.height), pixels.samples)
            browser = image.convert("L")
            chars = [c for span in page.get_texttrace() for c in span["chars"]]
            text = "".join(chr(c[0]) for c in chars)
            for label in TITLES[svg.stem]:
                start = text.index(label)
                for code, _, _, bounds in chars[start : start + len(label)]:
                    if chr(code).isspace():
                        continue
                    # Use the same native advance cell for both rasterizations, keeping
                    # neighbouring letters out of each measurement (also on rotated axes).
                    cell = tuple(round(v * 10) for v in bounds)
                    boxes = [
                        im.crop(cell).point(lambda p: 255 if p < 160 else 0).getbbox()
                        for im in (native, browser)
                    ]
                    assert all(boxes), (label, chr(code), boxes)
                    delta = max(abs(a - b) for a, b in zip(*boxes, strict=True)) / 10
                    errors.append((delta, label, chr(code), boxes))
    print(f"{len(errors)} glyphs at 720 dpi, max error {max(errors)[0]:g} pt")
    assert all(e[0] < 0.35 for e in errors), [e for e in errors if e[0] >= 0.35]


if __name__ == "__main__":
    with TemporaryDirectory(dir=".tmp_verify") as tmp:
        home = Path(tmp).resolve()
        before = os.environ["HOME"]
        try:
            os.environ["HOME"] = str(home)
            output = render_labels(home)
        finally:
            os.environ["HOME"] = before
        verify(output)
