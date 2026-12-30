"""Scripted reference workflow, entirely separate from the live prompt and scoring."""

from pathlib import Path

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
        for letter, key in zip(
            "bcdefg",
            ("Toughness", "Strength", "Tensile modulus", "Elongation", "Diameter", "Cell density"),
            strict=True,
        ):
            panel = dict(
                name="Fig1" + letter,
                quantity=key,
                order=samples,
                replicates=dict(source=f"prepared/{key}.csv"),
            )
            if key == "Diameter":
                panel["projection"] = {"box": True}
            figures.append(panel)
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
