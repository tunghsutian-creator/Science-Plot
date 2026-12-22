"""Generate the public reference sheet without importing any research files."""

from math import cos, sin, exp, pi, comb
from pathlib import Path
from statistics import mean, quantiles
import csv
import json
import shutil

from sciplot_core.study import handle
from sciplot_core.plot_backends.managed import Renderer

NAMES = ("raincloud", "orientation", "phase", "ternary", "spectra")
WIDTHS = (120, 60, 120, 60, 180)
CELLS = [
    dict(kind="panel", panel="Fig1" + letter, row=y, col=x)
    for letter, (y, x) in zip("abcde", [(0, 0), (0, 4), (1, 0), (1, 4), (2, 0)], strict=True)
]


def write(path, headers, rows):
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)


def raincloud(folder):
    """Fixed synthetic cohorts. The two extreme cohorts are strictly separated."""
    groups = [
        [9.5, 10.8, 11.1, 11.4, 11.9, 12.5, 12.8, 13.1, 13.5, 14.2, 14.8, 15.3],
        [12.6, 13.1, 13.6, 13.7, 14.5, 15.1, 15.6, 16.2, 16.4, 16.5, 16.9, 17.6],
        [14.2, 14.7, 15.2, 15.4, 16.1, 17.4, 17.6, 17.9, 18.9, 19.5, 20.7, 21.1],
        [16.9, 17.4, 17.7, 18.2, 18.3, 19.7, 20.1, 20.4, 20.6, 21.7, 21.8, 22.4],
    ]
    # At complete separation with equally sized groups only two allocations
    # attain the observed absolute mean difference under a permutation null.
    assert max(groups[0]) < min(groups[-1]) and len(groups[0]) == len(groups[-1])
    probability = 2 / comb(2 * len(groups[0]), len(groups[0]))
    assert probability < 0.001
    bw = 0.8
    vertices = []
    boxes = {}
    for i, values in enumerate(groups, 1):
        q1, median, q3 = quantiles(values, method="inclusive")
        boxes[str(i)] = dict(
            whisker_low=min(values),
            whisker_high=max(values),
            mean=mean(values),
            q1=q1,
            median=median,
            q3=q3,
        )
        ys = [
            min(values) - 2 * bw + (max(values) - min(values) + 4 * bw) * k / 80 for k in range(81)
        ]
        for y in ys:
            density = mean(exp(-0.5 * ((y - value) / bw) ** 2) for value in values) / (
                bw * (2 * pi) ** 0.5
            )
            vertices.append((round(i + 0.245 + density * 1.32, 6), round(y, 6), i))
        vertices.extend([(i + 0.245, ys[-1], i), (i + 0.245, ys[0], i)])
    write(
        folder / "response.csv",
        ["Dose", "Response"],
        [(i, y) for i, row in enumerate(groups, 1) for y in row],
    )
    write(folder / "density.csv", ["Dose", "Response", "Group"], vertices)
    return dict(
        x="Dose",
        y="Response",
        x_label="Sample",
        y_label="Response",
        layers=[
            dict(
                type="polygon",
                source="prepared/density.csv",
                group="Group",
                label="Density",
                derived=dict(method="Gaussian KDE", inputs=[2], params=dict(bandwidth=bw)),
            ),
            dict(type="box", source="prepared/response.csv", boxes=boxes, label="Replicates"),
            dict(
                type="bracket",
                x1=1,
                x2=4,
                y=24.8,
                text="***",
                derived=dict(
                    method="Two-sided exact permutation of means",
                    inputs=[2],
                    params=dict(groups=[1, 4], p=probability),
                ),
            ),
        ],
    )


def orientation(folder):
    def radius(t):
        return 0.105 + 0.79 * cos(t - pi / 6) ** 6 + 0.13 * sin(t - pi / 6) ** 8

    write(
        folder / "orientation.csv",
        ["Angle", "Order"],
        [(a, round(radius(a * pi / 180), 7)) for a in range(0, 360, 3)],
    )
    return dict(
        coordinate="polar",
        theta="Angle",
        r="Order",
        source="prepared/orientation.csv",
        polar=dict(unit="deg", radius=1),
        layers=[
            dict(type="polygon", label="Order", opacity=0.35),
            dict(type="line", label="Profile", closed=True),
        ],
    )


def phase(folder):
    def field(x, t):
        return exp(-(((x - 35 - 0.12 * (t - 50)) / 24) ** 2) - ((t - 47) / 26) ** 2) + 0.75 * exp(
            -(((x - 74) / 19) ** 2) - ((t - 75) / 20) ** 2
        )

    write(
        folder / "field.csv",
        ["Fraction", "Temperature", "Order"],
        [(x, t, round(field(x, t), 7)) for t in range(20, 101, 4) for x in range(0, 101, 4)],
    )
    write(
        folder / "boundary.csv",
        ["Fraction", "Temperature"],
        [
            (round(33 + 16 * cos(a * pi / 48), 5), round(48 + 15 * sin(a * pi / 48), 5))
            for a in range(96)
        ],
    )
    return dict(
        x="Fraction",
        y="Temperature",
        x_unit="%",
        y_unit="°C",
        x_label="Fraction (%)",
        y_label="Temperature (°C)",
        layers=[
            dict(
                type="contour",
                source="prepared/field.csv",
                z="Order",
                z_label="Order",
                label="Field",
                color_range=[0, 1],
                levels=[i / 10 for i in range(1, 10)],
            ),
            dict(
                type="polygon",
                source="prepared/boundary.csv",
                opacity=0.18,
                label="Domain",
                derived=dict(
                    method="Reference ellipse",
                    inputs=[1],
                    params=dict(center=[33, 48], radii=[16, 15]),
                ),
            ),
            dict(type="annotation", at=[33, 48], text="I"),
        ],
    )


def ternary(folder):
    grid = [(i, j, 8 - i - j) for i in range(9) for j in range(9 - i)]
    index = {(a, b): k for k, (a, b, c) in enumerate(grid)}
    faces = []
    for (i, j), k in index.items():
        if i + j < 8:
            faces.append([k, index[i + 1, j], index[i, j + 1]])
        if i + j < 7:
            faces.append([index[i + 1, j], index[i + 1, j + 1], index[i, j + 1]])
    write(
        folder / "mixtures.csv",
        ["A", "B", "C", "Yield"],
        [
            (a, b, c, round(exp(-((a - 2) ** 2 + (b - 3) ** 2 + (c - 3) ** 2) / 12), 7))
            for a, b, c in grid
        ],
    )
    return dict(
        coordinate="ternary",
        label_orientation="horizontal",
        source="prepared/mixtures.csv",
        a="A",
        b="B",
        c="C",
        layers=[
            dict(
                type="contour",
                label="Yield",
                z="Yield",
                triangles=faces,
                color_range=[0, 1],
                levels=[i / 10 for i in range(1, 10)],
            ),
            dict(type="scatter", label="Compositions"),
        ],
    )


def spectra(folder):
    def intensity(x, k):
        peaks = [
            (910 + 3 * k, 16, 0.45),
            (1130 - k * 3, 18, 0.92 - k * 0.08),
            (1220, 34, 0.1 * k + 0.15),
            (1400 + 4 * k, 25, 0.33),
            (1570, 18, 0.28 + 0.1 * k),
        ]
        return (
            0.04
            + 0.01 * sin(x / 20)
            + sum(h * exp(-0.5 * ((x - center) / width) ** 2) for center, width, h in peaks)
        )

    temps = [25, 50, 75, 100, 125, 150]
    labels = [f"T{t}" for t in temps]
    write(
        folder / "spectra.csv",
        ["Wavenumber", *labels],
        [(x, *[round(intensity(x, k), 6) for k in range(len(temps))]) for x in range(800, 1801, 4)],
    )
    return dict(
        source="prepared/spectra.csv",
        x="Wavenumber",
        x_unit="cm⁻¹",
        x_label="Wavenumber (cm⁻¹)",
        y_label="Intensity",
        waterfall=dict(labels="right", offset_fraction=0.75),
        layers=[dict(type="line", y=k, label=f"{t} °C") for k, t in zip(labels, temps, strict=True)]
        + [dict(type="region", axis="x", range=[1090, 1160])],
    )


def examples(folder):
    for letter, width, fn in zip(
        "abcde", WIDTHS, (raincloud, orientation, phase, ternary, spectra), strict=True
    ):
        yield dict(
            name="Fig1" + letter,
            rule_id="composite_plot",
            panel_size=f"{width}x55",
            legend=False,
            **fn(folder),
        )


def build(root):
    root.mkdir()
    with Renderer() as engine:

        def run(**req):
            return handle(root, req, renderer=engine)

        run(op="init", title="Atlas · Synthetic experiments")
        figures = list(examples(root / "prepared"))
        for request in [
            dict(kind="create", figures=figures),
            dict(kind="compose", group="Fig1", cells=CELLS),
        ]:
            result = run(op="propose", **request)
            run(op="accept", proposal_id=result["proposal_id"])
        run(op="export", formats=["pdf", "svg"])
    return figures


def publish(root, figures, target):
    folder = root / "exports/submission"
    target.mkdir(exist_ok=True, parents=True)
    for base, name in zip(
        [*(f"figures/{f['name']}" for f in figures), "plates/Figure1"],
        [*NAMES, "showcase_plate"],
        strict=True,
    ):
        for suffix in (".svg", ".pdf"):
            path = target / (name + suffix)
            payload = (folder / (base + suffix)).read_bytes()
            if not path.exists() or payload != path.read_bytes():
                path.write_bytes(payload)
    shutil.copyfile(folder / "Source Data.xlsx", target / "Source Data.xlsx")
    from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
    from io import BytesIO

    specs = [
        dict(op="propose", kind="create", figures=figures),
        dict(op="propose", kind="compose", group="Fig1", cells=CELLS),
    ]
    (target / "specs.js").write_text(
        "const requests = " + json.dumps(specs, ensure_ascii=False, indent=2) + ";\n"
    )
    archive = BytesIO()
    with ZipFile(archive, "w") as bundle:
        for path in sorted((root / "prepared").glob("*.csv")):
            bundle.writestr(
                ZipInfo("prepared/" + path.name), path.read_bytes(), compress_type=ZIP_DEFLATED
            )
        for spec in specs:
            bundle.writestr(
                ZipInfo(spec["kind"] + ".json"),
                json.dumps(spec, ensure_ascii=False, indent=2),
                compress_type=ZIP_DEFLATED,
            )
    (target / "atlas.zip").write_bytes(archive.getvalue())


if __name__ == "__main__":
    import sys

    path = Path(sys.argv[1]).resolve()
    figures = build(path)
    if len(sys.argv) > 2:
        publish(path, figures, Path(sys.argv[2]))
