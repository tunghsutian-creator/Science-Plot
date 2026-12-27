"""Illustrator interchange is a property of the exported XML, including complete plates."""

from copy import deepcopy
import subprocess
import sys
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from benchmarks.sciplot_bench import run
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.studio_core import svg_interop_audit
from test_atlas import ASSETS, PANELS


ATLAS = [name for name, _, _ in PANELS] + ["showcase_plate", "coordinate_plate", "response_plate"]


@pytest.mark.parametrize("name", ATLAS)
def test_public_atlas(name):
    root = ET.parse(ASSETS / (name + ".svg")).getroot()
    svg_interop_audit.audit(root)
    assert len(root.findall(".//{*}image")) == int(name in ("scan", "coordinate_plate"))
    if name == "tradeoff":
        assert len(root.findall(".//{*}linearGradient")) == 1
        assert len(root.findall(".//{*}g[@id='size_key']/{*}path")) == 3
        for axis in "xy":
            assert len(root.findall(f".//*[@data-error-axis='{axis}']")) == 15
    if name == "temperature":
        assert len(root.findall(".//{*}linearGradient")) == 1
        frame = root.find(".//*[@data-kind='zoom_callout']")
        assert len(frame.findall("./{*}path[@stroke-dasharray]")) == 6
    if name == "coordinate_plate":
        raw = (ASSETS / "coordinate_plate.svg").read_bytes()
        assert b'xlink:href="data:image/png;base64,' in raw
    if name in ("marginals", "coordinate_plate"):
        (gradient,) = root.findall("./{*}defs/{*}linearGradient")
        assert len(gradient) >= 256
        assert gradient[0].get("stop-color") == "#fde725"
        assert gradient[-1].get("stop-color") == "#440154"
        assert root.find(f".//{{*}}rect[@fill='url(#{gradient.get('id')})']") is not None


def test_all_nine_bench_vectors_reach_the_gate(tmp_path, study_home, monkeypatch):
    audit = svg_interop_audit.audit
    checked = []

    def count(root):
        audit(root)
        checked.append(root.get("width"))

    # Spy only on parsed benchmark outputs. A lazy plate export also imports
    # the production auditor, which must continue to receive raw SVG bytes.
    monkeypatch.setattr(run.verify, "svg_interop_audit", SimpleNamespace(audit=count))
    with Renderer() as engine:
        report = run.run(tmp_path, engine)
    assert len(report["tasks"]) == 12
    assert len(checked) == report["layered_svg"] == 9
    assert checked[-1] == "180mm"


@pytest.fixture
def panel():
    return ET.parse(ASSETS / "rheology.svg").getroot()


def rejected(root, reason):
    with pytest.raises(ValueError, match=reason):
        svg_interop_audit.audit(root)


def test_one_viewport_and_metric_precision(panel):
    nested = ET.SubElement(panel[1], "svg")
    rejected(panel, "nested")
    panel[1].remove(nested)
    panel.set("viewBox", f"0 0 {60 * 72 / 25.4 + 0.00009} {55 * 72 / 25.4}")
    svg_interop_audit.audit(panel)
    for box in ("1 0 170.078740 155.905512", "0 0 170.07890 155.905512", "0 0 nan 155.905512"):
        panel.set("viewBox", box)
        rejected(panel, "geometry")
    panel.set("viewBox", "0 0 170.078740 155.905512")
    for dim in ("60", "60pt", "nanmm", "-60mm"):
        panel.set("width", dim)
        rejected(panel, "geometry")


@pytest.mark.parametrize(
    "attr,value",
    [
        ("fill", "url(#absent)"),
        ("clip-path", "url(#view-main)"),
        ("stroke", "url( '#absent' )"),
        ("href", "#absent"),
        ("{http://www.w3.org/1999/xlink}href", "#absent"),
    ],
)
def test_every_local_reference_requires_a_definition(panel, attr, value):
    panel.find(".//{*}polyline").set(attr, value)
    rejected(panel, "reference")


def test_conflicting_ids_and_orphan_masks(panel):
    clip = panel.find("./{*}defs/{*}clipPath")
    extra = deepcopy(clip)
    panel.find("./{*}defs").append(extra)
    rejected(panel, "duplicate")
    extra.set("id", "unused")
    rejected(panel, "unreferenced")
    panel.remove(panel.find("./{*}defs"))
    rejected(panel, "reference")


@pytest.mark.parametrize("tag", ["text", "tspan"])
def test_locked_text_and_fragmented_or_missing_titles(panel, tag):
    group = panel.find(".//{*}g[@data-target='axis:main:x']")
    title = group.find("{*}text[@data-role='axis_label']")
    node = group.find(".//{*}" + tag)
    node.set("textLength", "25")
    rejected(panel, "textLength")
    del node.attrib["textLength"]
    fragment = deepcopy(title)
    fragment[:] = []
    fragment.text = "ω"
    group.append(fragment)
    rejected(panel, "title")
    fragment.attrib.pop("data-role")
    rejected(panel, "title")
    group.remove(fragment)
    group.remove(title)
    rejected(panel, "title")


def test_empty_artwork_and_unauthorized_rasters(panel):
    el = ET.SubElement(panel, "g")
    rejected(panel, "empty")
    panel.remove(el)
    el = ET.SubElement(panel, "path", d=" \t")
    rejected(panel, "path")
    panel.remove(el)
    ET.SubElement(panel.find(".//{*}g[@id='Sample-A']"), "image", href="data:image/png;base64,AA==")
    rejected(panel, "bitmap")


def test_bitmap_exception_is_scoped_to_its_own_layer():
    root = ET.parse(ASSETS / "coordinate_plate.svg").getroot()
    picture = root.find(".//{*}image")
    assert picture is not None
    view = root.find(".//{*}g[@data-view-id='scan']")
    view.find("{*}g[@data-target='layer:scan:scan']").append(deepcopy(picture))
    rejected(root, "bitmap")


@pytest.mark.parametrize(
    "attr,value",
    [
        ("data-plot-mm", None),
        ("data-plot-mm", "0,0,0,1"),
        ("data-plot-mm", "1,2,3,inf"),
        ("data-x-domain", None),
        ("data-y-domain", "2,2,linear"),
        ("data-x-domain", "0,2,log"),
        ("data-view-id", None),
        ("data-target", "view:other"),
    ],
)
def test_view_metadata_is_usable_for_pins(panel, attr, value):
    view = panel.find(".//{*}g[@data-view-id]")
    if value is None:
        del view.attrib[attr]
    else:
        view.set(attr, value)
    rejected(panel, "view|domain|target|plot-mm")


@pytest.mark.parametrize(
    "name,target",
    [
        ("rheology", "axis:main:y"),
        ("rheology", "layer:main:A"),
        ("rheology", "guide:legend-main"),
        ("tension", "guide:legend"),
        ("spectra", "decoration:main:region-1e88f8299bfc"),
    ],
)
def test_semantic_layers_cannot_lose_their_addresses(name, target):
    root = ET.parse(ASSETS / (name + ".svg")).getroot()
    group = root.find(f".//{{*}}g[@data-target='{target}']")
    del group.attrib["data-target"]
    rejected(root, "target")
    for value in ("layer:", "invalid:abc", "layer:other:unknown", "layer:main:bad id"):
        group.set("data-target", value)
        rejected(root, "target")


def test_auditor_is_independent_of_native_runtime():
    code = """
import sys
from sciplot_core.studio_core.svg_interop_audit import audit
audit(open(sys.argv[1],'rb').read())
assert not any(module.split('.')[0] in {'PyQt6','veusz'} for module in sys.modules)
"""
    subprocess.run(
        [sys.executable, "-B", "-c", code, str(ASSETS / "coordinate_plate.svg")], check=True
    )


def test_miscellaneous_shapes_cannot_impersonate_semantic_layers(panel):
    layer = panel.find(".//{*}g[@id='Sample-A']")
    layer.set("data-target", "panel")
    rejected(panel, "target")
    layer.set("data-target", "layer:main:A")
    ET.SubElement(
        layer, "image", {"data-raster": "dense-grid", "href": "data:image/png;base64,AA=="}
    )
    rejected(panel, "bitmap")


def test_missing_view_tree_and_extra_defs_are_rejected(panel):
    panel.insert(0, ET.Element("defs"))
    rejected(panel, "defs")
    panel[:] = [panel[2]]
    rejected(panel, "view")


def test_plate_export_stops_before_publishing_invalid_artwork(tmp_path, study_home, monkeypatch):
    from sciplot_core.study import handle, plates
    from test_svg_text import render_labels

    folder = render_labels(tmp_path)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    cells = [dict(kind="panel", row=0, col=0, panel="Fig1a")]
    p = handle(tmp_path, dict(op="propose", kind="compose", group="Fig1", cells=cells))
    handle(tmp_path, dict(op="accept", proposal_id=p["proposal_id"]))
    invalid = b'<svg width="25.4mm" height="25.4mm" viewBox="0 0 72 72"><svg/></svg>'
    monkeypatch.setattr(plates, "svg", lambda *args: invalid)
    with pytest.raises(ValueError, match="nested"):
        handle(tmp_path, dict(op="export", formats=["svg", "pdf"]))
    assert before == {p.name: p.read_bytes() for p in folder.iterdir()}
    assert not (folder.parent / "plates/Figure1.svg").exists()


@pytest.mark.parametrize("kind", ["span_bar", "dumbbell", "beeswarm", "raincloud", "quiver"])
def test_native_comparison_artwork(tmp_path, kind):
    from test_category_comparisons import request
    from test_distribution_display import distribution
    from test_paper_ink import build, render
    from test_parameter_fields import vector_data

    if kind == "quiver":
        req = vector_data(tmp_path, endpoints=True)
    elif kind in ("beeswarm", "raincloud"):
        req = distribution(tmp_path, density=kind == "raincloud")
    else:
        opts = (
            dict(low=1, high=2, endpoint_labels="auto")
            if kind == "span_bar"
            else dict(before=1, after=2, arrow=True, delta_labels="auto")
        )
        req = request(
            tmp_path, "Sample,First (V),Final (V)\nAlpha,3,8\nBeta,4,7\n", marks=kind, **opts
        )
    root = render(build(req), tmp_path)
    svg_interop_audit.audit(root)
    assert root.find(".//{*}image") is None
    if kind == "quiver":
        assert "2 mm" in "".join(root.itertext())
