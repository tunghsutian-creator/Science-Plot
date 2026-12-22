"""Exercise the public study API in a fresh home, once per task. No retries."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from math import exp
import json
import os
import sys

from sciplot_core.study import handle
from sciplot_core.plot_backends.managed import Renderer
from . import showcase, verify


def baseline(folder):
    examples = [
        (
            "tensile_curve",
            ["Strain (%)", "Tensile stress (MPa)"],
            [(x, round(18 * (1 - exp(-x / 16)) + 0.1 * x, 6)) for x in range(61)],
        ),
        (
            "xrd_pattern",
            ["Diffraction angle (°)", "Intensity (a.u.)"],
            [
                (
                    x / 5,
                    round(
                        4 + 24 * exp(-(((x - 107) / 6) ** 2)) + 7 * exp(-(((x - 140) / 14) ** 2)), 6
                    ),
                )
                for x in range(40, 220)
            ],
        ),
        (
            "ordinary_xy",
            ["Raman shift (cm⁻¹)", "Intensity (a.u.)"],
            [
                (
                    x,
                    round(
                        12 * exp(-(((x - 610) / 35) ** 2)) + 8 * exp(-(((x - 940) / 27) ** 2)), 6
                    ),
                )
                for x in range(300, 1250, 5)
            ],
        ),
    ]
    for name, (rule, header, rows) in zip("abc", examples, strict=True):
        showcase.write(folder / (name + ".csv"), header, rows)
        yield dict(
            name="Fig1" + name,
            rule_id=rule,
            source="prepared/" + name + ".csv",
            x=0,
            y=1,
            panel_size="60x55",
        )


def run(home, engine):
    os.environ["HOME"] = str(home)
    tasks = []
    cold = 0
    for name, generator in (("basics", baseline), ("atlas", showcase.examples)):
        root = home / name
        root.mkdir()

        def request(op, path=root, **args):
            return handle(path, dict(op=op, **args), renderer=engine)

        request("init")
        figures = list(generator(root / "prepared"))
        start = perf_counter()
        p = request("propose", kind="create", figures=figures)
        cold += perf_counter() - start
        assert len(p["panels"]) == len(figures)
        request("accept", proposal_id=p["proposal_id"])
        if name == "atlas":
            p = request("propose", kind="compose", group="Fig1", cells=showcase.CELLS)
            request("accept", proposal_id=p["proposal_id"])
        request("export", formats=["pdf", "svg"])
        output = root / "exports/submission"
        if name == "atlas":
            verify.geometry(output)
            verify.source_data(output, root / "prepared")
            tasks.extend([*showcase.NAMES, "plate"])
        else:
            for fig in figures:
                verify.vector(output / "figures" / fig["name"], 60)
                tasks.append(fig["rule_id"])
            count = engine.panels
            assert request("rebuild")["status"] == "current" and engine.panels == count
            tasks.append("unchanged")
            source = root / "prepared/a.csv"
            with source.open("a") as out:
                out.write("61,24.0\n")
            proposal = request("rebuild")
            assert proposal["panels"] == ["Fig1a"] and engine.panels == count + 1
            request("accept", proposal_id=proposal["proposal_id"])
            assert request("rebuild")["status"] == "current"
            tasks.append("one-table")
            p = request("propose", kind="revise", theme="minimal")
            assert len(p["panels"]) == 3
            request("accept", proposal_id=p["proposal_id"])
            tasks.append("style")
    assert len(tasks) == 12
    return dict(tasks=tasks, cold_create_s=round(cold, 3), layered_svg=9, workers=engine.workers)


if __name__ == "__main__":
    start = perf_counter()
    with TemporaryDirectory(dir=sys.argv[1]) as temp, Renderer() as worker:
        worker.workers = int(sys.argv[2])
        result = run(Path(temp), worker)
    print(json.dumps(dict(result, elapsed_s=round(perf_counter() - start, 3))))
