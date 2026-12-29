"""Example independent client script for offline replay. Never sent to a live host."""

import csv
from hashlib import sha256
import json
from math import sqrt, pi
from pathlib import Path
from statistics import mean, median, stdev

files = sorted(Path("raw").glob("*.csv"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    with path.open() as f:
        return list(csv.reader(f))[1:]


def table(name, headers, data):
    path = Path("prepared") / (name + ".csv")
    with path.open("x", newline="") as f:
        csv.writer(f).writerows([headers, *data])
    return path


def statistics(name, unit, measurements, title):
    groups = []
    specimens = []
    for sample, values in measurements.items():
        n = len(values)
        sd = stdev(values.values())
        groups.append(
            dict(
                sample_id=sample,
                n=n,
                mean=mean(values.values()),
                sd=sd,
                sem=sd / sqrt(n),
                error_definition="SD",
            )
        )
        specimens.extend(
            dict(sample_id=sample, specimen_id=sid, value=value, included=True)
            for sid, value in values.items()
        )
    path = table(
        name,
        ["Sample", f"Mean ({unit})", f"SD ({unit})", "n"],
        [[g["sample_id"], g["mean"], g["sd"], g["n"]] for g in groups],
    )
    table(
        name + "-values",
        ["Sample", "Specimen", f"Value ({unit})"],
        [[s["sample_id"], s["specimen_id"], s["value"]] for s in specimens],
    )
    script = Path(__file__)
    data = dict(
        schema_version=1,
        quantity=name,
        unit=unit,
        script_id=script.stem,
        script_sha256=digest(script),
        output_sha256=digest(path),
        raw_inputs=[dict(raw_id=p.stem, path=str(p), sha256=digest(p)) for p in files],
        specimens=specimens,
        excluded=[],
        summaries=groups,
        method=dict(title=title),
    )
    path.with_suffix(".derivation.json").write_text(json.dumps(data, allow_nan=False))


def strength(samples):
    results = {
        k: {}
        for k in (
            "Toughness",
            "Strength",
            "Tensile modulus",
            "Elongation",
            "Diameter",
            "Cell density",
        )
    }
    for s in samples:
        curves = {}
        for d in results.values():
            d[s] = {}
        for p in sorted(Path("raw").glob(s + "_tensile_*.csv")):
            key = p.stem.split("_")[-1]
            rows = curves[key] = [(float(x), float(y)) for x, y in read(p)]
            results["Toughness"][s][key] = sum(
                (x2 - x1) * (y2 + y1) / 200
                for (x1, y1), (x2, y2) in zip(rows[:-1], rows[1:], strict=True)
            )
            results["Strength"][s][key] = max(y for x, y in rows)
            results["Elongation"][s][key] = rows[-1][0]
            results["Tensile modulus"][s][key] = mean(y * 100 / x for x, y in rows if 0 < x <= 1)
        energy = results["Toughness"][s]
        key = min(energy, key=lambda sid: abs(energy[sid] - median(energy.values())))
        table(s + "-" + key, ["Strain (%)", "Stress (MPa)"], curves[key])
        fields = {}
        for sid, _, _, a, frame, solid, foam in read(Path("raw") / (s + "_cells.csv")):
            fields.setdefault(sid, []).append(2 * sqrt(float(a) / pi))
            results["Cell density"][s][sid] = (
                (len(fields[sid]) * 1e8 / float(frame)) ** 1.5 * float(solid) / float(foam)
            )
        results["Diameter"][s] = {sid: mean(values) for sid, values in fields.items()}
        dsc = read(Path("raw") / (s + "_DSC.csv"))
        table(
            s + "-cool",
            ["Temperature (°C)", "Heat flow (W/g)"],
            [(x, y) for stage, x, y in dsc if stage == "cool" and 95 < float(x) < 215],
        )
    for key, unit, title in [
        ("Toughness", "MJ m⁻³", "Trapezoidal integral in MPa with strain divided by 100"),
        ("Tensile modulus", "MPa", "Elastic slope, 0–1% strain"),
        ("Strength", "MPa", "Maximum tensile stress"),
        ("Elongation", "%", "Strain at rupture"),
        ("Diameter", "µm", "Mean equivalent diameter by specimen, 2 sqrt(area/pi)"),
        ("Cell density", "cells cm⁻³", "(count / frame area in cm²)^1.5 × solid / foam density"),
    ]:
        statistics(key, unit, results[key], title)


def relaxation(samples):
    trace = []
    for s in samples:
        for source in ("frequency", "DMTA"):
            path = Path("raw") / (s + "_" + source + ".csv")
            table(s + "-" + source, next(csv.reader(path.read_text().splitlines())), read(path))
        rows = [tuple(map(float, r)) for r in read(Path("raw") / (s + "_relaxation.csv"))]
        k = next(i for i, r in enumerate(rows) if r[1] == 1 and r[3])
        t0, _, g0, _ = max(rows[k : k + 3], key=lambda r: r[2])
        cut = False
        display = []
        for i, (t, _, g, valid) in enumerate(rows, 2):
            role = (
                "after_zero_cutoff"
                if cut
                else "loading"
                if t < t0
                else "reference"
                if t == t0
                else "zero_endpoint"
                if g <= 0
                else "measured"
            )
            trace.append([s, i, t, g, valid, t0, g0, role])
            if not cut and valid and t > t0:
                cut = g <= 0
                display.append([t - t0, 0 if cut else g / g0])
        table(s + "-normalized", ["Time (s)", "G(t)/G(t₀) (1)"], display)
    table("trace", ["Sample", "Row", "Time", "G", "valid", "t0", "G0", "Reason"], trace)


if __name__ == "__main__":
    groups = sorted({p.stem.split("_")[0] for p in files})
    (strength if any("tensile" in f.stem for f in files) else relaxation)(groups)
