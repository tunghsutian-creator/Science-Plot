"""Scripted reference workflow, entirely separate from the live prompt and scoring."""

import csv
from pathlib import Path
from statistics import mean

from . import raw_host


def reference(root, call):
    files = sorted((root / "raw").glob("*.csv"))
    samples = sorted({p.stem.split("_")[0] for p in files})
    code = Path(__file__).with_name("raw_script.py").read_text()
    result = raw_host.execute(root, "process", code, trusted=True)
    call(
        "study_register",
        raw=[dict(id=p.stem, path="raw/" + p.name) for p in files],
        scripts=[
            dict(
                id="process",
                path=result["script"],
                inputs=[p.stem for p in files],
                outputs=[p for p in result["outputs"] if p.endswith(".csv")],
            )
        ],
    )
    tables = root / "prepared"
    figures = []

    def traces(name, rule, suffix, **options):
        series = []
        for sid in samples:
            (path,) = tables.glob(f"{sid}-{suffix}.csv")
            series.append(
                dict(
                    source="prepared/" + path.name,
                    x=0,
                    y=1,
                    sample_id=sid,
                    label=path.stem if suffix == "S*" else sid,
                )
            )
        figures.append(dict(name=name, rule_id=rule, series=series, **options))

    if (tables / "Toughness.csv").exists():
        traces("Fig1a", "tensile_curve", "S*")
        for letter, key, unit in [
            ("b", "Toughness", "MJ m⁻³"),
            ("c", "Strength", "MPa"),
            ("d", "Modulus", "MPa"),
            ("e", "Elongation", "%"),
            ("f", "Diameter", "µm"),
            ("g", "Density", "cells cm⁻³"),
        ]:
            spec = dict(
                quantity=key,
                unit=unit,
                order=samples,
                summary=dict(source=f"prepared/{key}.csv", sample_id=0, mean=1, sd=2, n=3),
                replicates=dict(
                    source=f"prepared/{key}-values.csv", sample_id=0, specimen_id=1, value=2
                ),
            )
            box = key == "Diameter"
            if box:
                rows = list(
                    csv.reader((root / spec["replicates"]["source"]).read_text().splitlines())
                )[1:]
                spec["boxes"] = {}
                for sid in samples:
                    values = sorted(float(v) for s, _, v in rows if s == sid)
                    spec["boxes"][sid] = dict(
                        mean=mean(values),
                        whisker_low=values[0],
                        q1=values[1],
                        median=values[2],
                        q3=values[3],
                        whisker_high=values[4],
                    )
            figures.append(
                dict(
                    name="Fig1" + letter,
                    bindings=dict(stats=spec),
                    views=[
                        dict(
                            id="main",
                            rule_id="categorical",
                            bindings=["stats"],
                            projection=dict(bar=not box, errorbar=not box, points=True, box=box),
                        )
                    ],
                )
            )
        traces("Fig2a", "dsc_curve", "cool", waterfall={}, exotherm="down")
    else:
        traces("Fig1a", "rheology_frequency_sweep", "frequency")
        traces("Fig1b", "dma_temperature_sweep", "DMTA")
        traces(
            "Fig1c",
            "rheology_stress_relaxation",
            "normalized",
            x_label="Δt (s)",
            y_label="G(t)/G(t₀)",
        )
    request = dict(kind="create", figures=figures)
    call("study_preflight", **request)
    call("study_propose", **request)
