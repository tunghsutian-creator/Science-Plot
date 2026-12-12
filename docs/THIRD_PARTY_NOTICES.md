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
No official Veusz application or endorsement is implied.

Python, PyQt6, Qt, NumPy, openpyxl, xlrd, jsonschema and system fonts use the
existing local installation and retain their own licenses. The developer
validation tools Pillow, PyMuPDF and pytest are excluded from the daily package.
