"""Run each documented script outside the engine and inspect its accepted evidence."""

import csv
from hashlib import sha256
from itertools import count
import json
from math import isclose, pi, sqrt
import os
from pathlib import Path
import re
import select
from statistics import mean, stdev
import subprocess
import sys

import pytest

from sciplot_core.study import Study
from sciplot_core.study.derivation import groups

DOC = Path(__file__).resolve().parents[1] / "skill/references/preprocessing-recipes.md"
CLI = os.environ.get("SCIPLOT_TEST_COMMAND", DOC.parents[1] / "scripts/sciplot")
COMMON, *RECIPES = re.findall(r"```python\n(.*?)\n```", DOC.read_text(), re.S)
DECAY = COMMON + "\n" + RECIPES[-1]
CASES = ["mechanics", "dsc", "dma", "spectra", "electrochemistry", "cells", "step"]
UNITS = {
    "Tensile modulus": "MPa",
    "Toughness": "MJ m⁻³",
    "Strength": "MPa",
    "Break strain": "%",
    "Cell diameter": "µm",
    "Area density": "cells cm⁻²",
    "Cell density": "cells cm⁻³",
    "Initial modulus": "Pa",
    "Specific toughness": "J/g",
    "Tc": "°C",
    "Tm": "°C",
    "Fusion enthalpy": "J/g",
    "Crystallinity": "%",
    "Tg": "°C",
    "A area fraction": "%",
    "B area fraction": "%",
    "Specific capacity": "mAh/g",
}


def raw_files(root, case):
    def put(name, header, rows):
        with (root / "raw" / (name + ".csv")).open("w", newline="") as stream:
            csv.writer(stream).writerows([header.split(","), *rows])

    for i in (1, 2, 3):
        key = f"S{i}"
        if case == "mechanics":
            put(
                key,
                "mm,N,slip",
                [(d, 2 * (80 + 20 * i) * d / 10, 0) for d in (0, 0.05, 0.1, 0.5, 1)],
            )
        elif case == "cells":
            put(key, "Area_um2", [(pi * i * i,)] * i)
        elif case == "step":
            put(
                key,
                "s,strain_pct,Pa,valid",
                [
                    (8, 0, 1, 1),
                    (10, 1, 8 * i, 1),
                    (11, 1, 10 * i, 1),
                    (12, 1, 6 * i, 1),
                    (13, 1, -2, 0),
                    (15, 1, 4 * i, 1),
                    (18, 1, -i, 1),
                    (20, 1, -2 * i, 1),
                ],
            )
        elif case == "dsc":
            rows = []
            for stage in (1, -1, 2):
                order = range(100, 141, 10) if stage > 0 else range(140, 99, -10)
                peak = 100 + 10 * i if stage == 2 else 140 - 10 * i
                for t in order:
                    base = 0.01 * t
                    excess = 0.2 * i if t == peak else 0
                    # The first heating ramp has a much larger peak and must be ignored.
                    rows.append((stage, t, base + ({1: 10, -1: -1, 2: 1}[stage]) * excess))
            put(key, "stage,degC,W_g", rows)
        elif case == "dma":
            put("freq-" + key, "Hz,Gp_Pa,Gpp_Pa", [(1, 100, 2), (10, 90, 5)])
            put(
                key,
                "degC,Ep_MPa,Epp_MPa",
                [
                    (20 + j * 10, 100 if j != 4 else 500, 40 if j == i else 50 if j == 4 else 10)
                    for j in range(5)
                ],
            )
        elif case == "spectra":
            put(
                key,
                "eV,data,baseline,fit,A,B",
                [
                    (x, fit + 0.1, 1, fit, a, b)
                    for x, a, b in [(285, 0, 0), (284, i, 0), (283, 0, 0), (282, 0, 2), (281, 0, 0)]
                    for fit in [1 + a + b]
                ],
            )
        else:
            rows = [
                (c, t, current, v)
                for c in (1, 2)
                for t, current, v in [
                    (0, 1, 3),
                    (2, 1, 4),
                    (3, -i * c, 4),
                    (21, -i * c, 3.5),
                    (39, -i * c, 3),
                ]
            ]
            put(key, "cycle,s,mA,V", rows)
            put("eis-" + key, "Hz,Re_ohm,Im_ohm", [(1000, 1, -2), (100, 3, -4), (10, 5, 1)])
    if case == "mechanics":
        put("S4", "mm,N,slip", [(0, 0, 0), (0.05, 90, 1), (0.1, 160, 1)])
        return {
            "Tensile modulus": [100, 120, 140],
            "Specific toughness": [0.5, 0.6, 0.7],
            "Toughness": [0.5, 0.6, 0.7],
            "Strength": [10, 12, 14],
            "Break strain": [10, 10, 10],
        }
    if case == "cells":
        return {
            "Cell diameter": [2, 4, 6],
            "Area density": [100, 200, 300],
            "Cell density": [x**1.5 * 4 for x in (100, 200, 300)],
        }
    if case == "step":
        return {"Initial modulus": [10, 20, 30]}
    if case == "dsc":
        return {
            "Tc": [130, 120, 110],
            "Tm": [110, 120, 130],
            "Fusion enthalpy": [12, 24, 36],
            "Crystallinity": [7.5, 15, 22.5],
        }
    if case == "dma":
        return {"Tg": [30, 40, 50]}
    if case == "spectra":
        return {"A area fraction": [100 / 3, 50, 60], "B area fraction": [200 / 3, 50, 40]}
    return {"Specific capacity": [2, 4, 6]}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def process(root, case):
    path = root / "scripts/process.py"
    assert len(RECIPES) == len(CASES)
    path.write_text(COMMON + "\n" + RECIPES[CASES.index(case)])
    subprocess.run(
        [sys.executable, "-I", "-B", "scripts/process.py"], cwd=root, check=True, timeout=30
    )
    return path


def check_tables(root, case):
    def data(name):
        with (root / "prepared" / f"S1-{name}.csv").open() as stream:
            return [[float(n) for n in row] for row in list(csv.reader(stream))[1:]]

    if case == "mechanics":
        assert data("curve")[-1] == [10, 10] and not (root / "prepared/S4-curve.csv").exists()
        evidence = json.loads((root / "prepared/Toughness.derivation.json").read_text())
        assert evidence["method"]["parameters"]["representative"] == "S2"
    elif case == "step":
        with (root / "prepared/display.csv").open() as stream:
            shown = list(csv.DictReader(stream))
        assert len(shown) == 9
        for i, row in enumerate(shown):
            assert float(row["Time (s)"]) == [1, 4, 7][i % 3]
            assert float(row["G(t)/G(t₀) (1)"]) == [0.6, 0.4, 0][i % 3]
        with (root / "prepared/trace.csv").open() as stream:
            trace = list(csv.DictReader(stream))
        assert len(trace) == 24 and {float(r["t0_s"]) for r in trace} == {11}
        assert [float(r["Pa"]) for r in trace if r["Reason"] == "after_zero_cutoff"] == [-2, -4, -6]
        assert sum(r["Reason"] == "invalid" for r in trace) == 3
    elif case == "cells":
        assert data("diameters")[0] == pytest.approx([pi, 2])
    elif case == "dsc":
        assert data("cool")[1] == pytest.approx([130, -0.2])
        assert data("heat")[1] == pytest.approx([110, 0.2])
    elif case == "dma":
        assert data("frequency")[1] == pytest.approx([20 * pi, 90, 5])
        assert data("dma")[1] == pytest.approx([30, 0.4])
    elif case == "spectra":
        spectra = data("fit")
        assert [r[0] for r in spectra] == [285, 284, 283, 282, 281]
        assert spectra[1] == pytest.approx([284, 2.1, 1, 2, 1, 0])
        assert all(isclose(r[3], r[2] + r[4] + r[5]) for r in spectra)
    else:
        assert data("cycles") == [[1, 1], [2, 2]]
        assert [row[0] for row in data("gcd")] == [1] * 5 + [2] * 5
        assert data("eis") == [[1000, 1, 2], [100, 3, 4], [10, 5, -1]]


def panel(name, quantity, unit):
    binding = dict(
        quantity=quantity,
        unit=unit,
        order=["Batch"],
        summary=dict(source=f"prepared/{quantity}.csv", sample_id=0, mean=1, sd=2, n=3),
        replicates=dict(
            source=f"prepared/{quantity}-values.csv", sample_id=0, specimen_id=1, value=2
        ),
    )
    return dict(
        name=name,
        panel_size="90x55",
        bindings=dict(stats=binding),
        views=[dict(id="main", rule_id="categorical", bindings=["stats"])],
    )


@pytest.mark.usefixtures("study_home")
@pytest.mark.parametrize("case", CASES)
def test_preprocessing_recipe(tmp_path, case):
    root = tmp_path
    Study(root).init("Synthetic")
    expected = raw_files(root, case)
    raw = {
        p.stem: dict(raw_id=p.stem, path=p.relative_to(root).as_posix(), sha256=digest(p))
        for p in (root / "raw").glob("*.csv")
    }
    script = process(root, case)
    check_tables(root, case)
    outputs = sorted(p.relative_to(root).as_posix() for p in (root / "prepared").glob("*.csv"))
    original = {
        p: digest(p) for folder in ("scripts", "raw", "prepared") for p in (root / folder).iterdir()
    }
    with subprocess.Popen(
        [CLI, "mcp", root], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as server:
        ids = count(1)

        def call(name, **args):
            request = dict(
                id=next(ids),
                jsonrpc="2.0",
                method="tools/call",
                params=dict(name="sciplot_" + name, arguments=args),
            )
            server.stdin.write(json.dumps(request) + "\n")
            server.stdin.flush()
            assert select.select([server.stdout], [], [], 45)[0], name
            response = json.loads(server.stdout.readline())
            assert response["id"] == request["id"] and "result" in response, response
            reply = response["result"]
            assert not reply["isError"], reply["content"]
            return reply["structuredContent"]

        registered = call(
            "study_register",
            raw=[dict(id=k, path=v["path"]) for k, v in raw.items()],
            scripts=[
                dict(id="process", path="scripts/process.py", inputs=list(raw), outputs=outputs)
            ],
        )
        assert len(registered["scripts"]["process"]["derivations"]) == len(expected)
        for path in outputs:
            table = call("table_inspect", source=path)
            assert not table["diagnostics"] and table["sha256"] == digest(root / path)
        figures = []
        for index, (quantity, values) in enumerate(expected.items(), 1):
            source = root / "prepared" / (quantity + ".csv")
            manifest = json.loads(source.with_suffix(".derivation.json").read_text())
            assert (manifest["quantity"], manifest["unit"]) == (quantity, UNITS[quantity])
            assert manifest["script_sha256"] == digest(script) and manifest[
                "output_sha256"
            ] == digest(source)
            assert {item["raw_id"]: item for item in manifest["raw_inputs"]} == raw
            stats = groups(manifest)["Batch"]
            assert list(stats["values"].values()) == pytest.approx(values)
            assert stats["mean"] == pytest.approx(mean(values))
            assert stats["sd"] == pytest.approx(stdev(values))
            assert stats["sem"] == pytest.approx(stdev(values) / sqrt(len(values)))
            figures.append(panel(f"Fig{index}a", quantity, manifest["unit"]))
        proposal = call("study_propose", kind="create", figures=figures)
        assert proposal["layout_ok"], proposal
        review = json.dumps(dict(op="accept", proposal_id=proposal["proposal_id"]))
        accepted = json.loads(
            subprocess.check_output([CLI, "study", root, "--request", review, "--json"], timeout=45)
        )
        ledger = call("manuscript_ledger", baseline_sample="Batch")
        assert ledger["generation"] == accepted["generation"] and not ledger["drift"]
        facts = {row["panel"]: row for row in ledger["quantitative_facts"]}
        assert set(facts) == {f["name"] for f in figures}
        for f, (quantity, values) in zip(figures, expected.items(), strict=True):
            row = facts[f["name"]]
            assert row["mean"] == pytest.approx(mean(values)) and row["sd"] == pytest.approx(
                stdev(values)
            )
            assert row["error_definition"] == "SD" and row["n"] == 3
            (card,) = call(
                "app",
                action="derivation",
                paper=str(root),
                panel=f["name"],
                target="layer:main:bars-Batch",
                base_generation=accepted["generation"],
            )["cards"]
            assert card["verified"] and card["quantity"] == quantity and card["summary"]["n"] == 3
            assert [r["value"] for r in card["specimens"]] == pytest.approx(values)
            assert card["script_sha256"] == digest(script)
            assert card["manifest_sha256"] == digest(root / f"prepared/{quantity}.derivation.json")
            if case == "mechanics":
                assert card["excluded"] == [
                    dict(sample_id="Batch", specimen_id="S4", reason="grip slip")
                ]
            if case == "dsc":
                assert card["method"]["parameters"]["H0_J_g"] == 200
                assert all(
                    r["window"] == dict(x_min=100, x_max=140, x_unit="°C")
                    for r in card["specimens"]
                )
        assert all(digest(p) == sha for p, sha in original.items())
        server.stdin.close()
        assert server.wait(timeout=30) == 0


@pytest.mark.usefixtures("study_home")
@pytest.mark.parametrize(
    "case,invalid",
    [
        ("cells", "Area_um2\n-12\n"),
        ("step", "s,strain_pct,Pa,valid\n0,0,1,1\n1,0,2,1\n2,0,3,1\n"),
        ("mechanics", "mm,N,slip\n0,0,0\n0.1,2,0\n0.05,1,0\n"),
        ("dsc", "stage,degC,W_g\n-1,140,0\n-1,120,-1\n-1,110,0\n"),
        ("dma", "degC,Ep_MPa,Epp_MPa\n20,10,9\n30,10,2\n40,10,1\n"),
        ("spectra", "eV,data,baseline,fit,A,B\n285,2,1,3,1,0\n284,2,1,2,0,1\n"),
        ("electrochemistry", "cycle,s,mA,V\n2,0,-1,4\n2,1,1,3\n2,2,-1,2\n"),
    ],
)
def test_invalid_measurement_blocks_evidence(tmp_path, case, invalid, capfd):
    Study(tmp_path).init("Synthetic")
    raw_files(tmp_path, case)
    (tmp_path / "raw/S1.csv").write_text(invalid)
    with pytest.raises(subprocess.CalledProcessError):
        process(tmp_path, case)
    assert "ValueError: 复核列、窗口、单位、采集顺序与试样" in capfd.readouterr().err
    assert not list((tmp_path / "prepared").glob("*.derivation.json"))
