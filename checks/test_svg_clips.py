"""Only redundant rectangular masks may disappear. A plate has one viewport."""

from xml.etree import ElementTree as ET
import pytest

from sciplot_core.study import composer, plates, plate_labels
from sciplot_core.veusz_worker.semantic_svg import _document


BOX = '<path d="m1,1l10,0l0,10l-10,0l0,-10"/>'


def document(body, box=BOX):
    raw = f"""<svg><defs>
      <clipPath id="c1">{box}</clipPath>
      <clipPath id="c2"><path d="M1 1L11 1L11 11Z"/></clipPath>
    </defs><g><g data-record="0" stroke="none" clip-path="url(#c1)">{body}</g></g></svg>"""
    layer = ("Sample-A", "layer:main:A", None, None, 0)
    return ET.fromstring(_document(raw, [layer], [60, 55], metadata={}))


@pytest.mark.parametrize("box", [BOX, '<rect x="1" y="1" width="10" height="10"/>'])
def test_fully_contained_ink_needs_no_masks_or_definitions(box):
    body = """
      <line x1="2" y1="5" x2="8" y2="3" stroke="red" stroke-width="1"/>
      <polyline points="1,4 7,7 10,9"/>
      <polygon points="2 2 8 2 8 8"/>
      <rect x="1" y="1" width="10" height="10"/>
      <ellipse cx="3" cy="3" rx="2" ry="1"/>
      <circle cx="6" cy="5" r="2"/>
      <g transform="translate(6,6)"><path d="m-2,-2l3,1l-2,2Z" transform="rotate(90)"/></g>
      <path d="M1,6C3,-1 6,-1 9,6" transform="translate(0 1)"/>
      <path d="M0,0h2v3h-2Z" transform="matrix(2 0 0 2 2 2)"/>
      <path d="M0.9995,4L6,8"/>
    """
    root = document(body, box)
    assert len(root.find("{*}g")) == 10
    assert not root.findall(".//*[@clip-path]")
    assert root.find("{*}defs") is None


@pytest.mark.parametrize(
    "body",
    [
        '<path d="M.998,5L4,4"/>',
        '<path d="M2,2L7,2" stroke="blue" stroke-width="1.5"/>',
        '<path d="M2,2L5,2" stroke="black" stroke-width="1.5" stroke-linejoin="miter"/>',
        '<polyline points="2,3 12,4"/>',
        '<rect x="0" y="0" width="5" height="6" transform="translate(2,2) scale(2)"/>',
        '<ellipse cx="4" cy="5" rx="3" ry="1" transform="rotate(-90)"/>',
        '<line x1="1" x2="4" y1="5" y2="8" stroke="black"/>',
        '<path d="M2 2C5 22 8 22 10 2"/>',
        '<path d="M1 1A1 2 0 0 1 6 6"/>',
        '<path d="M1,3L6,8" transform="unknown(1)"/>',
    ],
)
def test_crossing_strokes_and_unknown_geometry_keep_the_mask(body):
    root = document(body)
    assert root.find(".//*[@clip-path]").get("clip-path") == "url(#c1)"
    assert [n.get("id") for n in root.find("{*}defs")] == ["c1"]


def test_masks_are_coalesced_only_while_adjacent():
    root = document("""
      <path d="M0 2L6 5" fill="red"/><path d="M0 3L6 5" fill="green"/>
      <path d="M2 4L6 5" fill="blue"/>
      <path d="M0 4L6 5" fill="yellow"/>
      <path d="M2 2L6 5" fill="purple" clip-path="url(#c2)"/>
    """)
    layer = root.find("{*}g")
    assert [p.get("fill") for p in layer.findall(".//{*}path")] == [
        "red",
        "green",
        "blue",
        "yellow",
        "purple",
    ]
    assert [c.get("clip-path") for c in layer] == ["url(#c1)", None, "url(#c1)", "url(#c2)"]
    assert [len(c) for c in layer] == [2, 0, 1, 1]
    assert len(root.find("{*}defs")) == 2


def test_origin_alone_does_not_prove_a_full_page_clip():
    for path in ("m0,0l5,0l0,5l-5,0Z", "m0,0l5,0l0,5Z"):
        root = document('<path d="M1 1L6 6"/>', f'<path d="{path}"/>')
        assert root.find(".//*[@clip-path]") is not None


def test_flat_plate_local_paper_and_disjoint_fragment_references():
    items = [
        ("a", composer.cell(0, 0, kind="panel", panel="Left")),
        ("b", composer.cell(1, 2, kind="panel", panel="Right")),
        ("c", composer.cell(1, 4, kind="placeholder", note="SEM")),
    ]
    spec = plate_labels.style(dict(figures=[]))
    x, y, w, h = plates.rectangle(items[1][1])
    panel = f"""<svg xmlns="{plates.NS}" xmlns:xlink="{plates.XLINK}" width="60mm" height="55mm"
        viewBox="0 0 {w} {h}" stroke="#111" stroke-linecap="square" stroke-linejoin="bevel" fill-rule="evenodd">
      <defs><clipPath id="c"><path d="M0 0h3v3h-3Z"/></clipPath><path id="p" d="M1 1h3"/></defs>
      <g id="paper"><rect width="100%" height="100%"/></g>
      <g id="view" clip-path="url(#c)"><use href="#p"/><use xlink:href="#p"/></g>
    </svg>"""
    root = ET.fromstring(plates.svg(items, dict(Left=panel, Right=panel), spec))
    assert not root.findall(".//{*}svg")
    assert [el.get("id") for el in root] == [
        None,
        "paper",
        "panel-a",
        "panel-b",
        "placeholders",
        "labels",
    ]
    assert [c.get("id") for c in root[0]] == ["a-c", "a-p", "b-c", "b-p"]
    assert root[0].tag.endswith("}defs") and len(root.findall(".//{*}defs")) == 1
    for key, group, name in zip("ab", root[2:4], ["Left", "Right"], strict=True):
        assert group.get("data-panel") == name and group.get("stroke") == "#111"
        assert group.get("fill-rule") == "evenodd" and group.get("stroke-linecap") == "square"
        assert group.get("transform") == (None if key == "a" else f"translate({x:.6f},{y:.6f})")
        assert not (group.attrib.keys() & {"width", "height", "viewBox", "x", "y"})
        assert group[1].get("clip-path") == f"url(#{key}-c)"
        assert group[1][0].get("href") == group[1][1].get(f"{{{plates.XLINK}}}href") == f"#{key}-p"
        assert [float(group[0][0].get(k)) for k in ("width", "height")] == pytest.approx(
            [w, h], abs=1e-6
        )
    with pytest.raises(ValueError, match="size"):
        plates.svg(items, dict(Left=panel.replace(str(w), str(w + 0.002)), Right=panel), spec)


def test_rotated_text_uses_native_ink_including_scripts():
    import os
    import subprocess
    import sys
    from pathlib import Path

    code = """
from test_svg_clips import document
from PyQt6.QtGui import QGuiApplication
app=QGuiApplication([])
body = '''<g font-family="Arial" transform="matrix(0 -1 1 0 7 8)" font-size="4">
<text x="0" y="0" textLength="2.66">A</text>
<text x="2.66" y="-2" font-size="2">2</text></g>'''
assert not document(body).findall('.//*[@clip-path]')
assert document(body.replace('7 8)', '3 8)')).findall('.//*[@clip-path]')
"""
    subprocess.run(
        [sys.executable, "-B", "-c", code],
        check=True,
        env=dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            PYTHONPATH=os.pathsep.join(
                [str(Path(__file__).parent), os.environ.get("PYTHONPATH", "")]
            ),
        ),
    )


def test_atlas_mask_reduction():
    from test_atlas import ASSETS, PANELS

    # Count affected paint primitives, not wrappers. One mask on the scalar field
    # alone covered 9,821 cells before elision. Exclude the two duplicate plates.
    before = 10192
    retained = 0
    for name, _, _ in PANELS:
        root = ET.parse(ASSETS / (name + ".svg"))
        for mask in root.findall(".//*[@clip-path]"):
            assert not mask.findall(".//*[@clip-path]")
            retained += sum(node.tag.split("}")[-1] not in ("g", "tspan") for node in mask.iter())
    assert 0 < retained < 0.15 * before
