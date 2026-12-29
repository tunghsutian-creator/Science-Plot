"""Recreate the three README plates exclusively from the downloadable example kit."""

from contextlib import closing
import json
import re
from urllib.parse import unquote
from math import isclose
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
from PIL import Image
import pymupdf

from sciplot_core import __version__
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import handle, Study


ASSETS = Path(__file__).resolve().parents[1] / "docs/assets"
PANELS = (
    ("tension", 90, 6900),
    ("spectra", 90, 4808),
    ("rheology", 60, 136),
    ("violin", 60, 116),
    ("damping", 60, 1608),
    ("waterfall", 90, 144),
    ("surface", 90, 45),
    ("marginals", 120, 29463),
    ("ribbons", 60, 15),
    ("ternary", 90, 144),
    ("scan", 90, 1600),
    ("pathway", 90, 30),
    ("alluvial", 90, 15),
    ("tradeoff", 120, 215),
    ("steps", 60, 20),
    ("temperature", 180, 6336),
    ("facets", 180, 192),
)


def test_release_instructions_match_runtime():
    for page in ("README.md", "README_CN.md", "docs/index.html", "docs/ARCHITECTURE.md"):
        text = (ASSETS.parents[1] / page).read_text()
        assert __version__ in text, page
        assert "plan → draw" not in text and "current/migration.py" not in text
        if page.startswith("README"):
            assert "v4" in text and "study-workflow.md" in text
            assert all(kind in text for kind in ("remove", "replace", "rename"))


def test_kit_is_self_contained():
    with ZipFile(ASSETS / "atlas.zip") as archive:
        names = archive.namelist()
        assert "README.md" in names
        guide = archive.read("README.md").decode()
        assert __version__ in guide and "sciplot study" in guide
        assert len(names) == len(set(names))
        assert all(
            name in ("README.md", "raw/peel.csv")
            or name.startswith(("prepared/", "scripts/"))
            or (name.endswith(".json") and name in guide)
            for name in names
        )
        steps = re.findall(r"sciplot study \. --request ([a-z0-9-]+\.json)", guide)
        assert steps == [
            "register.json",
            "create.json",
            "adjust.json",
            "grid.json",
            "compose.json",
            "compose-2.json",
            "compose-3.json",
        ]
        assert json.loads(archive.read(steps[0]))["op"] == "register"
        for name in steps[1:]:
            assert json.loads(archive.read(name))["op"] == "propose"


def check_artwork(stem, name, width, height=55):
    svg = (ASSETS / f"{name}.svg").read_bytes()
    assert stem.with_suffix(".svg").read_bytes() == svg
    root = ET.fromstring(svg)
    assert (root.get("width"), root.get("height")) == (f"{width}mm", f"{height}mm")
    ids = [node.get("id") for node in root.iter() if node.get("id")]
    assert len(set(ids)) == len(ids)
    assert root.findall(".//{*}text")
    opacity = {float(node.get("fill-opacity", 1)) for node in root.iter()} - {1}
    assert all(v <= 0.45 for v in opacity)
    if name in ("violin", "ribbons"):
        assert 0.34 in opacity
    with pymupdf.open(ASSETS / f"{name}.pdf") as pdf, Image.open(ASSETS / f"{name}.png") as image:
        assert len(pdf) == 1 and pdf[0].get_text()
        for pt, mm in zip(pdf[0].rect[2:], (width, height), strict=True):
            assert isclose(pt * 25.4 / 72, mm, abs_tol=0.01)
        assert image.width >= width * 300 / 25.4
        assert isclose(image.width / image.height, width / height, abs_tol=0.003)
        assert (
            pdf[0].get_pixmap(dpi=round(image.info["dpi"][0])).samples
            == image.convert("RGB").tobytes()
        )
    assert stem.with_suffix(".pdf").read_bytes() == (ASSETS / f"{name}.pdf").read_bytes()


def test_published_atlas(tmp_path, study_home):
    with ZipFile(ASSETS / "atlas.zip") as archive:
        for member in archive.namelist():
            path = Path(member)
            assert not path.is_absolute() and ".." not in path.parts
        registration = json.loads(archive.read("register.json"))
        steps = [
            json.loads(archive.read(name + ".json"))
            for name in ("create", "adjust", "grid", "compose", "compose-2", "compose-3")
        ]
        archive.extractall(tmp_path)
    specs = (ASSETS / "specs.js").read_text()
    assert json.loads(specs.removeprefix("const requests = ").removesuffix(";\n")) == [
        registration,
        *steps,
    ]

    with Renderer() as engine:
        handle(tmp_path, dict(op="init", title="Composite Films"), renderer=engine)
        handle(tmp_path, registration, renderer=engine)
        for step in steps:
            proposal = handle(tmp_path, step, renderer=engine)
            assert proposal["layout_ok"]
            assert not proposal["soft_warnings"]
            handle(
                tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]), renderer=engine
            )
        handle(tmp_path, dict(op="export", formats=["pdf", "svg"]), renderer=engine)

    doc, _ = Study(tmp_path).view_document()
    assert (tmp_path / "Paper.sciplot").read_bytes().startswith(b"SciPlot\x00v4\n")
    assert {f["spec"]["rendering_contract"]["contract_id"] for f in doc["figures"]} == {
        "sciplot-house-style-v5"
    }
    report = handle(tmp_path, dict(op="manuscript_ledger", baseline_sample="A"))
    assert not report["drift"]
    assert not report["figure_mapping"]["unplaced"]
    rows = [r for r in report["quantitative_facts"] if r["quantity"] == "Peel force"]
    assert len(rows) == 8
    for panel, definition in (("Fig1a", "SD"), ("Fig1d", "IQR")):
        sample = {r["sample_id"]: r for r in rows if r["panel"] == panel}
        assert set(sample) == set("ABCD")
        assert all(r["n"] == 29 and r["error_definition"] == definition for r in sample.values())
        assert round(sample["D"]["comparisons"][0]["pct_change"], 2) == 311.22
    assert any(
        row["code"] == "different_y_ranges" and row["quantity"] == "peel force"
        for row in report["cross_panel_consistency"]
    )
    (card,) = handle(tmp_path, dict(op="derivation", panel="Fig1a", target="layer:bar:bars-A"))[
        "cards"
    ]
    assert card["verified"] and len(card["specimens"]) == 29 and card["trace_panels"] == ["Fig1d"]
    folder = tmp_path / "exports/submission"
    filename = "Statistical_Reporting_Summary.md"
    summary = (folder / filename).read_bytes()
    assert summary == (ASSETS / filename).read_bytes()
    assert handle(tmp_path, dict(op="statistical_summary"))["markdown"].encode() == summary
    text = summary.decode()
    assert f"SciPlot {__version__}" in text
    rows = [line for line in text.splitlines() if line.startswith("| Fig.")]
    assert len(rows) == len(PANELS)
    assert "Peel force (N) — n = 29 per group (4 groups)" in rows[0]
    assert "Mean ± SD (ddof=1)" in rows[0] and "4 traces shown" in rows[0]
    assert "Peel force (N) | n = 29 per group (4 groups) | Median, IQR (Q1–Q3)" in rows[3]
    assert "Amount | Not registered" in rows[8]
    assert "Free energy (eV) | 2 traces shown" in rows[11]
    assert "6 traces shown" in rows[16]
    assert "same specimens" in rows[13] and "n = 5 per group (5 groups)" in rows[13]
    assert "Elongation (%) and Strength (MPa)" in rows[13] and "Mean ± SD" in rows[13]
    assert "3–29 specimens per group" in text and "In d, values are shown as the median" in text
    assert "n = 116" not in text and "n = 232" not in text
    names = [fig["name"] for fig in steps[0]["figures"]]
    for key, (asset, width, _) in zip(names, PANELS, strict=True):
        check_artwork(folder / "figures" / key, asset, width, 112.5 if asset == "facets" else 55)
    for i, asset in enumerate(("showcase_plate", "coordinate_plate", "response_plate"), 1):
        check_artwork(folder / "plates" / f"Figure{i}", asset, 180, 227.5 if i == 3 else 170)

    assert (ASSETS / "Source Data.xlsx").read_bytes() == (folder / "Source Data.xlsx").read_bytes()
    with (
        closing(load_workbook(ASSETS / "Source Data.xlsx")) as source,
        closing(load_workbook(folder / "Source Data.xlsx")) as rebuilt,
    ):
        assert source.sheetnames == rebuilt.sheetnames == [f"Fig {key[3:]}" for key in names]
        for original, new, (kind, _, count) in zip(source, rebuilt, PANELS, strict=True):
            rows = list(original.values)
            start = 3 if kind in ("tension", "ternary", "tradeoff", "surface", "facets") else 2
            assert original.freeze_panes == f"A{start + 1}"
            assert original.sheet_view.showGridLines
            assert sum(v is not None for row in rows[start:] for v in row) == count
            forbidden = ["Binding", "X unit", "Y unit", "Quantity"]
            if kind == "tradeoff":
                assert rows[2][11:13] == ("Filler (wt%)", "SEA (J·g⁻¹)")
                assert rows[2][15] == rows[2][19] == "Specimen ID"
                ids = [row[15] for row in rows[start:]]
                assert len(set(ids)) == 25 and ids == [row[19] for row in rows[start:]]
            else:
                forbidden.append("Specimen")
            assert not any(x in str(rows[:start]) for x in forbidden)
            if kind == "steps":
                assert [row[0] for row in rows[start:]] == list(range(1, 29, 3))
            if kind == "temperature":
                assert len(rows[start:]) == 12 * 176
                assert {row[2] for row in rows[start:]} == set(range(20, 131, 10))
            if kind == "violin":
                assert len(rows) == 31 and rows[1] == ("0 wt%", "1 wt%", "2 wt%", "3 wt%")
            if kind == "ribbons":
                assert rows[1] == ("Origin", "Target", "Amount")
            assert rows == list(new.values)


def test_english_and_chinese_assets():
    """Both front pages must offer the same files and a real pair of localized screenshots."""
    targets = []
    for lang, filename, alternate in (
        ("en", "README.md", "README_CN.md"),
        ("zh", "README_CN.md", "README.md"),
    ):
        text = (ASSETS.parents[1] / filename).read_text()
        assert f'href="{alternate}"' in text
        assert '<source media="(prefers-color-scheme: dark)"' in text
        assert f'srcset="docs/assets/workbench-{lang}-dark.png"' in text
        assert f'src="docs/assets/workbench-{lang}-light.png"' in text
        urls = re.findall(r'(?:href="|src="|srcset="|\]\()([^")]+)', text)
        files = [unquote(url) for url in urls if not url.startswith("#")]
        for path in files:
            assert (ASSETS.parents[1] / path).is_file(), path
        targets.append(
            [p.replace(f"workbench-{lang}-", "workbench-") for p in files if p != alternate]
        )
    assert targets[0] == targets[1]
