"""Exercise exactly the installed-style subprocess entry without a prior task or source mount."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CLI = Path(os.environ.get("SCIPLOT_TEST_COMMAND", ROOT / "sciplot"))


def run(folder, *args, good=True):
    env = {
        k: v
        for k, v in os.environ.items()
        if k in {"PATH", "HOME", "TMPDIR", "SCIPLOT_RUNTIME_REPO", "SCIPLOT_PYTHON"}
    }
    r = subprocess.run(
        [str(CLI), *map(str, args), "--json"],
        cwd=folder,
        env=env,
        timeout=12,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bool(r.returncode) == (not good), (r.stdout[:800], r.stderr[-800:])
    result = json.loads(r.stdout)
    assert result["ok"] == good, result
    return result


def roundtrip(folder):
    from PIL import Image
    import pymupdf
    from openpyxl import Workbook

    p = folder / "Materials.sciplot"
    xlsx = folder / "mechanical.xlsx"
    workbook = Workbook()
    page = workbook.active
    page.title = "curves"
    for row in [("X", "Y"), ("%", "MPa"), (0, 0), (1, 7), (3, 12), (4, 10)]:
        page.append(row)
    other = workbook.create_sheet("summary")
    for row in [
        ("Sample", "Strength", "Lower", "Upper", "Elongation"),
        ("A", 24, 21, 28, 55),
        ("B", 31, 29, 33, 63),
    ]:
        other.append(row)
    workbook.save(xlsx)
    script = folder / "preprocess.py"
    script.write_text(
        'raise RuntimeError("The plotter must never execute the attached script.")\n'
    )
    request = {
        "project_file": p.name,
        "script": script.name,
        "figures": [
            {
                "rule_id": "tensile_curve",
                "source": xlsx.name,
                "sheet": "curves",
                "x": "tensile_strain",
                "y": "tensile_stress",
            },
            {
                "rule_id": "tensile_strength",
                "source": xlsx.name,
                "sheet": "summary",
                "x": "Sample",
                "y": "Strength",
                "low": "Lower",
                "high": "Upper",
            },
            {
                "rule_id": "elongation",
                "source": xlsx.name,
                "sheet": "summary",
                "x": "Sample",
                "y": "Elongation",
            },
        ],
    }
    (folder / "create.json").write_text(json.dumps(request))
    made = run(folder, "task", "create", "--request", "create.json")
    assert [fig["rule_id"] for fig in made["figures"]] == [
        "tensile_curve",
        "tensile_strength",
        "elongation",
    ]
    src = folder / "dsc.csv"
    src.write_text("Temperature,Heat flow\nC,W/g\n10,1\n20,-2\n15,3\n")
    added = run(
        folder,
        "task",
        "create",
        src,
        "--rule",
        "dsc_curve",
        "--append-to",
        p,
        "--expected-generation",
        made["generation"],
    )
    assert added["figure_count"] == 4
    for file in (src, xlsx, script):
        file.rename(folder / ("moved-" + file.name))
    target = made["figures"][0]["plot_id"]
    opened = run(folder, "plot", "open", p, "--scope", "full", "--figure", target)
    assert opened["datasets"]["source:0"]["columns"]["y"]["values"] == [0, 7, 12, 10]
    assert (
        next(iter(opened["scripts"].values()))["text"]
        == (folder / "moved-preprocess.py").read_text()
    )
    assert opened["axes"][1]["label"] == "Tensile stress (MPa)"
    plan = {
        "plot_id": target,
        "base_revision": 0,
        "mode": "plan",
        "target_id": "layer:response:0",
        "property": "style.line.width_pt",
        "value": 0.85,
    }
    changes = folder / "change.json"
    changes.write_text(json.dumps(plan))
    previous = p.read_bytes()
    planned = run(folder, "plot", "intent", p, "--request", changes)
    assert p.read_bytes() == previous
    changes.write_text(json.dumps(planned["apply_request"]))
    saved = run(folder, "plot", "intent", p, "--request", changes)
    assert (
        saved["revision"] == 1 and saved["scientific_hash"] == opened["scientific_hash"]
    )
    assert saved["presentation_hash"] != opened["presentation_hash"]
    assert saved["series"][0]["marks"][0]["style"]["line_width_pt"] == 0.85
    now = p.read_bytes()
    assert (
        run(folder, "plot", "intent", p, "--request", changes, good=False)[
            "reason_code"
        ]
        == "project_conflict"
    )
    after = run(folder, "plot", "open", p, "--scope", "summary")
    assert after["figures"][1:] == made["figures"][1:] + added["figures"]
    receipt = run(
        folder,
        "plot",
        "export",
        p,
        "--plot-id",
        target,
        "--revision",
        "1",
        "--tiff",
        "--output-dir",
        "Selected",
    )
    assert receipt["publication_qa"] == receipt["scientific_audit"] == "passed"
    assert sorted(f.name for f in (folder / "Selected").iterdir()) == [
        "figure.pdf",
        "figure.tiff",
    ]
    with pymupdf.open(receipt["pdf"]) as pdf:
        assert len(pdf) == 1
        raster = pdf[0].get_pixmap(dpi=180)
        assert len(set(raster.samples)) > 2
        raster.save(str(folder / "preview.png"))
    with Image.open(receipt["tiff"]) as tiff:
        assert tiff.format == "TIFF" and abs(tiff.info["dpi"][0] - 300) < 1
        tiff.verify()
    assert p.read_bytes() == now
    return {
        "figures": after["figure_count"],
        "other_figures_unchanged": 3,
        "project_bytes": len(now),
        "measurement_hash": saved["scientific_hash"],
        "receipt": receipt,
    }


def test_external_data_to_selected_export(tmp_path):
    roundtrip(tmp_path)


if __name__ == "__main__":
    directory = Path(sys.argv[1]).resolve()
    directory.mkdir()
    evidence = roundtrip(directory)
    (directory / "evidence.json").write_text(json.dumps(evidence, indent=2))
    print(
        "Verified",
        evidence["figures"],
        "figures,",
        evidence["project_bytes"],
        "bytes in",
        directory,
    )
