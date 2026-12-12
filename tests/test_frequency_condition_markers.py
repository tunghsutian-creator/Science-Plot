"""Native cohort markers remain distinct without color and without changing science."""

import pytest

import csv
from collections import Counter
from hashlib import sha256
import json

import pymupdf

from sciplot_core.cli.entrypoint import main
from test_frequency_interval_binding import instrument_source


def _distinct_specimens(folder):
    folder.mkdir()
    originals = {}
    for index in range(8):
        label = f"Specimen {index + 1}"
        file = instrument_source(folder / f"Test_{index + 1}.csv", temperatures=(160,))
        rows = []
        for line in file.read_text(encoding="utf-16").replace("Anonymous material", label).splitlines():
            cells = line.split("\t")
            if len(cells) == 12 and cells[1].isdigit():
                cells[4] = str(float(cells[4]) * (index + 1))
                cells[6] = str(float(cells[5]) / float(cells[4]))
            rows.append("\t".join(cells))
        file.write_text("\n".join(rows), encoding="utf-16")
        originals[sha256(file.read_bytes()).hexdigest()] = (index, rows)
    return originals


@pytest.mark.comprehensive
def test_eight_same_temperature_specimens_keep_native_shapes_and_raw_rows(tmp_path, capsys):
    raw, archive = tmp_path / "Originals", tmp_path / "Sweep.sciplot"
    originals = _distinct_specimens(raw)
    assert main(["task", "create", str(raw), "--rule", "rheology_frequency_sweep", "--project-file",
                 str(archive), "--task-dir", str(tmp_path / "task"), "--full", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)["result"]
    assert [figure["figure_id"] for figure in result["figures"]] == [
        "storage_modulus_vs_frequency", "loss_modulus_vs_frequency",
        "loss_factor_vs_frequency", "complex_viscosity_vs_frequency",
    ]
    assert main(["plot", "open", str(archive), "--figure", "storage_modulus_vs_frequency",
                 "--direct", "--json"]) == 0
    view = json.loads(capsys.readouterr().out)
    token = tmp_path / "exact.json"
    token.write_text(json.dumps(view["revision_token"]), encoding="utf-8")
    raw.rename(tmp_path / "Offline")
    out = tmp_path / "Only storage modulus"
    assert main(["plot", "export", str(archive), "--plot-id", view["plot_id"], "--revision", str(view["revision"]),
                 "--project-id", view["project_id"], "--revision-token", str(token), "--source-data",
                 "--output-dir", str(out), "--direct", "--json"]) == 0
    assert sorted(x.name for x in out.iterdir()) == ["Source Data.csv", "document.pdf"]
    pdf = out / "document.pdf"
    with (out / "Source Data.csv").open(newline="", encoding="utf-8") as source:
        evidence = list(csv.DictReader(source))
    pdf_sha = sha256(pdf.read_bytes()).hexdigest()
    assert {row["pdf_sha256"] for row in evidence} == {pdf_sha}
    assert Counter((row["record"], row["quantity"]) for row in evidence) == {
        ("frequency_plotted", "angular_frequency"): 128,
        ("frequency_plotted", "storage_modulus"): 128,
        ("frequency_contribution", "storage_modulus"): 128,
        ("frequency_original_input", "angular_frequency"): 128,
        ("frequency_original_input", "storage_modulus"): 128,
    }
    for row in evidence:
        if row["record"] == "frequency_original_input":
            index, rows = originals[row["source_sha256"]]
            observed = rows[int(row["row_0"])].split("\t")[int(row["column_0"])]
            assert float(row["raw_value"]) == float(observed)
            assert row["series_label"] == f"Specimen {index + 1} · 160 °C"
    with pymupdf.open(pdf) as document:
        page = document[0]
        spans = [line for line in page.get_text().splitlines() if line.startswith("Specimen ")]
        assert spans == [f"Specimen {index + 1} · 160 °C" for index in range(8)]
        # Distinguish actual native filled glyph outlines using shape geometry
        # alone. Exclude stroked outlines and long line paths. Each silhouette
        # appears once beside the native key and at all sixteen measured marks.
        counts = Counter((len(item["items"]), round(item["rect"].width, 1), round(item["rect"].height, 1))
                         for item in page.get_drawings() if item["type"] == "f" and
                         2 < item["rect"].width < 7 and 2 < item["rect"].height < 7)
        assert sum(count == 17 for count in counts.values()) >= 8
