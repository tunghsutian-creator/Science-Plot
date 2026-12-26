"""Live native records must keep one editable text object per scientific label."""

from pathlib import Path
import shutil
from xml.etree import ElementTree as ET

from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import handle


DATA = Path(__file__).parent / "data/prepared"
TITLES = {
    "Fig1a": ("aTω (rad s−1)", "|G*| (Pa)"),
    "Fig1b": ("Temperature (°C)", "Heat flow (W g−1)"),
    "Fig1c": ("δ (ppm)", "Intensity (a.u.)"),
}


def render_labels(root):
    cases = [
        ("oscillation.csv", dict(rule_id="rheology_tts", x="reduced_frequency", y="gstar")),
        (
            "study_offset.csv",
            dict(
                rule_id="dsc_offset_curve",
                x="Temperature (°C)",
                y="Offset heat flow (W/g)",
                raw_y="Heat flow (W/g)",
            ),
        ),
        ("domain_scan.csv", dict(rule_id="nmr_spectrum", x="X", y="Y", x_label="δ (ppm)")),
    ]
    with Renderer() as engine:

        def call(op, **options):
            return handle(root, dict(op=op, **options), renderer=engine)

        call("init")
        figures = []
        for name, (source, options) in zip(TITLES, cases, strict=True):
            shutil.copyfile(DATA / source, root / "prepared" / source)
            figures.append(
                dict(name=name, source="prepared/" + source, panel_size="90x55", **options)
            )
        p = call("propose", kind="create", figures=figures)
        call("accept", proposal_id=p["proposal_id"])
        call("export", formats=["pdf", "svg"])
    return root / "exports/submission/figures"


def test_scientific_labels(tmp_path, study_home):
    figures = render_labels(tmp_path)
    for name, titles in TITLES.items():
        root = ET.parse(figures / f"{name}.svg")
        assert not root.findall(".//*[@textLength]")
        assert not root.findall(".//*[@data-advance]")
        for dim, expected in zip("xy", titles, strict=True):
            axes = root.findall(f".//{{*}}g[@data-target='axis:main:{dim}']")
            texts = [t for group in axes for t in group.findall(".//{*}text")]
            (title,) = [t for t in texts if t.get("data-role") == "axis_label"]
            assert "".join(title.itertext()) == expected
            assert title.get("font-family") == "Arial"
            assert title.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve"
            if dim == "y":
                assert title.get("transform").startswith("matrix(0 -1 1 0 ")
            if name == "Fig1a":
                parts = title.findall("{*}tspan")
                assert [p.text for p in parts] == (
                    ["a", "T", "ω", " (rad s", "−1", ")"]
                    if dim == "x"
                    else ["|", "G", "*", "| (Pa)"]
                )
                assert not any(k in parts[0].attrib for k in ("x", "y"))
                assert all({"x", "y"} <= p.attrib.keys() for p in parts[1:])
                assert sum(t.get("data-role") == "tick_label" for t in texts) >= 2
                if dim == "x":
                    assert parts[0].get("font-style") == parts[2].get("font-style") == "italic"
                    assert parts[3].get("font-style") is None
                    assert (
                        float(parts[1].get("y")) > float(title.get("y")) > float(parts[4].get("y"))
                    )
                    assert parts[5].get("y") == title.get("y")
                    assert float(parts[1].get("font-size")) < float(title.get("font-size"))


def test_runs_stop_at_paint_order_direction_and_record_boundaries():
    from sciplot_core.veusz_worker.semantic_svg import _document

    raw = """<svg><defs/><g><g data-record="0" font-size="7" font-family="Arial">
      <text x="0" y="10" textLength="4" font-style="italic">A</text>
      <text x="4" y="12" textLength="2" font-size="4">T</text>
      <text x="6" y="10" textLength="4" font-weight="bold" fill="red"> B</text>
      <text x="10" y="10" textLength="4" transform="rotate(-90)">C</text>
      <path d="M0 0L1 1"/><text x="14" y="10" textLength="4">D</text>
    </g><g data-record="1" font-size="7"><text x="18" y="10" textLength="4">E</text></g></g></svg>"""
    layers = [("legend", "guide:legend", None, None, 0)] * 2
    root = ET.fromstring(_document(raw, layers, [60, 55], metadata={}))
    assert not root.findall(".//*[@textLength]")
    labels = root.findall(".//{*}text")
    assert ["".join(t.itertext()) for t in labels] == ["AT B", "C", "D", "E"]
    assert labels[0][2].get("fill") == "red" and labels[0][2].get("font-weight") == "bold"
    assert labels[0][0].get("font-style") == "italic"
    assert labels[1].get("transform") == "rotate(-90)"


def test_existing_v4_exports_refresh_sealed_svg_without_rewriting_project(tmp_path, study_home):
    from sciplot_core.study import Study, previews
    from sciplot_core.study.state import install
    from sciplot_core.current import project

    figures = render_labels(tmp_path)
    study = Study(tmp_path)
    paper = study.file.read_bytes()
    state, _, _, _ = study.snapshot()
    receipt = state["renders"]["Fig1a"]
    path = previews.vector_path(study, receipt)
    before = path.read_bytes()
    # A prior version's cache and submission both have valid seals and matching PDFs.
    old = b'<svg data-sciplot-svg="2"><text textLength="4">a</text></svg>'
    receipt["svg_sha256"] = previews.sha(old)
    old += previews.vector_seal(receipt, receipt["svg_sha256"])
    state["submission_keys"]["figures/Fig1a"] = project.digest(
        [receipt["ir_hash"], receipt["pdf_sha256"]]
    )
    # These pre-link projects had only a private vector cache, no stable SVG.
    live = tmp_path / "figures/Fig1a.svg"
    assert live.exists()
    install(study.meta, {study.state: state, path: old, live: None})
    assert previews.svg(study, None, "Fig1a", viewer=True) == old
    handle(tmp_path, dict(op="export"))
    assert (figures / "Fig1a.svg").read_bytes() == before
    assert paper.startswith(b"SciPlot\x00v4\n") and study.file.read_bytes() == paper
    p = handle(tmp_path, dict(op="propose", kind="rename", renames={"Fig1a": "Fig2a"}))
    assert p["layout_ok"]
