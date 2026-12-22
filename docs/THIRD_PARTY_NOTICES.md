# Third-party notices

The SciPlot code is distributed under the terms in LICENSE (GPL-2.0-or-later).

## Veusz

The development checkout contains Veusz 4.2.1 from upstream commit
[264084b06eb306d860c7757c637f37b78bb2333f](https://github.com/veusz/veusz/tree/264084b06eb306d860c7757c637f37b78bb2333f).
The Veusz copyright notices, AUTHORS and COPYING accompany the local renderer.

On 2026-12-12 the SciPlot local Mac build restricted registration in the
widgets, plugins, utils and dataimport package initializers to offscreen
document creation, native read-back and export. The selection and edits
are in development/package_mac.py. The vendored Python and native extension
sources remain in third_party/veusz, including sources for the four helper
modules. The installed subset is specific to the local Python and Qt ABI.
As of 2026-12-23, the development renderer also omits VO table reader
registration in veusz/plugins/__init__.py, matching the installed subset.
No official Veusz application or endorsement is implied.

SciPlot 3.3.1 also coalesces contiguous equal-colour runs in single-row
Veusz images without resampling their physical edges.

## Viridis

The 256 sRGB samples in policy/visual_identity.py are derived from the CC0
Viridis colour data by Nathaniel J. Smith and Stéfan van der Walt, as
distributed with Matplotlib. The runtime does not depend on Matplotlib.

## Private Apple Silicon build

The RC5 build regenerates the four native Veusz extensions from the checked-in
sources with SIP and Apple Clang. It uses the bundled PyQt6-Qt6 frameworks for
offscreen output. Source and build steps are in development/build_native.py,
development/mac_runtime.py and development/package_mac.py.

The private runtime includes CPython and selected packages. See
runtime/LICENSE-Python, runtime/versions.json and the license files under
runtime/packages/*.dist-info in the local Mac package. PyQt6 uses GPLv3.
The other libraries retain their own licenses. The package includes Pillow for
embedded workbook images. Fonts come from macOS. PyMuPDF, pytest and build
tools are excluded. This local package has no external distribution or
notarization approval. Review source and license obligations before redistribution.

## pypdf

SciPlot uses pypdf to place unscaled native PDF pages as named form objects. Its license ships under runtime/packages with the distribution metadata.
