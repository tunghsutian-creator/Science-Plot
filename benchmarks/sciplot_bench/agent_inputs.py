"""Synthetic prepared inputs and reviewed baseline panels for the 10.0 exercises."""

from pathlib import Path
import subprocess
import sys

from sciplot_core.study import Study, handle

from .agent_studies import accept, bars, statistics_binding

VOLTAGE = [2.6, 3.3, 3.8, 3.6, 3.1, 2.7]
PARTS = [["A", 35, 20, 45], ["B", 24, 56, 20], ["C", 54, 36, 10]]
LITERATURE = [(x, y) for y in [1.0, 2.2, 4.8] for x in [1, 1.8, 3.2, 5.76]]
SIGNALS = [
    (i, 97 if i == 29 else 3 if i == 8 else 1, 93 if i == 26 else 5 if i == 4 else 2)
    for i in [*range(25), 25.95, 26, 26.05, 28.95, 29, 29.05, 30]
]
MAP = [(x, y, (x - y) % 5) for y in range(6) for x in range(20, 28)]


def csv(root, name, headers, rows):
    (root / "prepared" / (name + ".csv")).write_text(
        headers + "\n" + "".join(",".join(map(str, row)) + "\n" for row in rows)
    )


def external(root, name, source):
    path = Path("scripts") / name
    (root / path).write_text(source)
    subprocess.run([sys.executable, "-B", path], cwd=root, check=True)


# The engine only reads the resulting vertices. This external script operates on synthetic points.
HULL = """import csv
from pathlib import Path
def half(points):
    result=[]
    for x,y in points:
        while len(result)>1:
            (a,b),(c,d)=result[-2:]
            if (c-a)*(y-b)>(d-b)*(x-a):
                break
            result.pop()
        result.append((x,y))
    return result
p=Path("prepared")
points=sorted((float(x),float(y)) for x,y,*_ in list(csv.reader((p/"papers.csv").read_text().splitlines()))[1:])
with (p/"hull.csv").open("w",newline="") as out:
    csv.writer(out).writerows([["Density","Modulus"],*half(points)[:-1],*half(reversed(points))])
"""

STATS = """import csv, json
from pathlib import Path
from hashlib import sha256
from statistics import mean, stdev
def sha(p):
    return sha256(p.read_bytes()).hexdigest()
raw=Path("raw/strength.csv")
records=list(csv.DictReader(raw.read_text().splitlines()))
valid=[dict(sample_id=r['Sample'],specimen_id=r['Specimen'],value=float(r['Strength']),included=True) for r in records if not r['Flag']]
excluded=[dict(sample_id=r['Sample'],specimen_id=r['Specimen'],reason=r['Flag']) for r in records if r['Flag']]
groups=[]
for sid in ("PA6","PA6-GF"):
    values=[s['value'] for s in valid if s['sample_id']==sid]
    groups.append(dict(sample_id=sid,mean=mean(values),n=len(values),sd=stdev(values),sem=stdev(values)/len(values)**0.5))
folder=Path("prepared")
with (folder/"values.csv").open("w",newline="") as stream:
    csv.writer(stream).writerows([["Sample","Specimen","Value (MPa)"],*[[s["sample_id"],s["specimen_id"],s["value"]] for s in valid]])
for kind in ("sd","sem"):
    out=folder/(kind+".csv")
    with out.open("w",newline="") as stream:
        csv.writer(stream).writerows([["Sample","Mean (MPa)",kind.upper()+" (MPa)","n"],*[[g["sample_id"],g["mean"],g[kind],g["n"]] for g in groups]])
    if kind=="sd":
        valid[0]["trace_ref"]={"panel":"Fig1a","source":"prepared/trace.csv"}
        out.with_suffix(".derivation.json").write_text(json.dumps(dict(
            schema_version=1,quantity="Strength",unit="MPa",script_id="stats",script_sha256=sha(Path(__file__)),
            raw_inputs=[dict(raw_id="strength",path=str(raw),sha256=sha(raw))],output_sha256=sha(out),
            method=dict(title="Mean tensile strength",parameters=dict(ddof=1)),specimens=valid,excluded=excluded,summaries=groups)))
"""


def reporting(root, worker):
    (root / "raw/strength.csv").write_text(
        "Sample,Specimen,Strength,Flag\n"
        + "".join(
            f"{sid},{prefix}{i},{value},\n"
            for sid, prefix, values in [
                ("PA6", "A", [8, 9, 10, 11, 12]),
                ("PA6-GF", "B", [12, 13, 14, 14, 15, 16]),
            ]
            for i, value in enumerate(values, 1)
        )
        + "PA6,A6,3,grip slip\n"
    )
    external(root, "stats.py", STATS)
    handle(
        root,
        dict(
            op="register",
            raw=[dict(id="strength", path="raw/strength.csv")],
            scripts=[
                dict(
                    id="stats",
                    path="scripts/stats.py",
                    inputs=["strength"],
                    outputs=["prepared/sd.csv", "prepared/sem.csv", "prepared/values.csv"],
                )
            ],
        ),
    )
    csv(root, "trace", "Strain (%),Tensile stress (MPa)", [(0, 0), (1, 3), (2, 8), (3, 7)])
    csv(root, "xrd", "2theta (°),Intensity (a.u.)", [(10, 1), (20, 11), (25, 1), (30, 10), (40, 2)])
    csv(root, "card", "2theta (°),Intensity (a.u.)", [(20, 99), (30, 50)])
    csv(root, "prior", "Density,Modulus,Reference", [(1, 2, "[1]"), (2, 3, "[2]"), (3, 5, "[3]")])
    csv(root, "ours", "Density,Modulus", [(2, 6)])
    order = ["PA6", "PA6-GF"]
    sd = bars("Fig1b", statistics_binding("sd", "sd", order))
    sd["views"][0].update(
        decorations=[
            dict(
                type="bracket",
                id="test",
                text="**",
                x1=1,
                x2=2,
                y=18,
                tip_mm=1.1,
                derived=dict(
                    inputs=["stats"],
                    method="Welch t-test",
                    params=dict(sidedness="two-sided", alpha=0.05),
                ),
            )
        ]
    )
    figures = [
        dict(
            name="Fig1a",
            rule_id="tensile_curve",
            sample_id="PA6",
            source="prepared/trace.csv",
            x=0,
            y=1,
            panel_size="90x55",
        ),
        sd,
        bars("Fig1c", statistics_binding("sem", "sem", order)),
        dict(
            name="Fig2a",
            panel_size="120x85",
            bindings=dict(
                scan=dict(source="prepared/xrd.csv", x=0, y=1, sample_id="PA6"),
                card=dict(
                    source="prepared/card.csv",
                    x=0,
                    y=1,
                    series_role="reference",
                    label="JCPDS 04-0783",
                ),
            ),
            views=[
                dict(id="main", rule_id="xrd_pattern", bindings=["scan"], reference_tracks=["card"])
            ],
        ),
        dict(
            name="Fig2b",
            panel_size="90x55",
            bindings=dict(
                prior=dict(source="prepared/prior.csv", series_role="literature"),
                ours=dict(source="prepared/ours.csv", sample_id="PA6"),
            ),
            views=[
                dict(
                    id="main",
                    layers=[
                        dict(
                            binding_id="prior",
                            mappings=dict(x=0, y=1, reference=2),
                            marks=["point"],
                        ),
                        dict(
                            binding_id="ours",
                            mappings=dict(x=0, y=1),
                            marks=[dict(type="point", style=dict(marker="star"))],
                        ),
                    ],
                )
            ],
        ),
    ]
    accept(root, worker, "create", figures=figures)
    accept(
        root,
        worker,
        "grid",
        grid=[
            dict(id="Fig1", title="Mechanical", panels=["Fig1a", "Fig1b", "Fig1c"]),
            dict(id="Fig2", title="Comparison", panels=["Fig2a", "Fig2b"]),
        ],
    )
    return Study(root).document()[1]


def seed(root, worker, case):
    if case == "perceptual_self_check":
        csv(root, "signal", "Time (s),Signal (V),Signal (V)", SIGNALS)
        accept(root, worker, "create", figures=[trace(False)])
        return Study(root).document()[0]["figures"][0]
    if case == "ashby_literature_map":
        csv(root, "ours", "Density,Modulus,Label", [(3.5, 17, "This work")])
        csv(
            root,
            "papers",
            "Density,Modulus,Label,Reference",
            [(x, y, f"R{i}", f"[{i}] Journal") for i, (x, y) in enumerate(LITERATURE, 1)],
        )
        external(root, "hull.py", HULL)
    elif case == "operando_vertical_profile":
        csv(root, "time", "Time (h),Voltage (V)", enumerate(VOLTAGE))
        csv(root, "map", "Diffraction angle (°),Time (h),Intensity (a.u.)", MAP)
    elif case == "composition_stacked_ribbons":
        for name, rows in [("draft", [["A", 35, 20, 37], *PARTS[1:]]), ("final", PARTS)]:
            csv(root, name, "Category,Glass (%),Binder (%),Filler (%)", rows)
    elif case == "statistical_reporting_summary":
        return reporting(root, worker)


def trace(fixed):
    def layer(name, j, color):
        return dict(
            binding_id=name,
            mappings=dict(x=0, y=j),
            marks=[dict(type="line", style=dict(line_color=color))],
        )

    main = dict(
        id="main",
        layers=[
            layer("A", 1, "#222222" if fixed else "#ff0000"),
            layer("B", 2, "#3568C0" if fixed else "#00a000"),
        ],
        limits=dict(y=[0, 100]),
        ticks=dict(y=[0, 50, 100], x=[0, 15, 30]),
        legend=False,
    )
    views = [main]
    if fixed:
        views.append(
            dict(
                id="detail",
                zoom=dict(view="main", x=[0, 12], y=[0, 6]),
                placement=dict(
                    parent_view="main",
                    anchor="top-left",
                    size_mm=[30, 19],
                    margins_mm=[6, 2, 2, 5],
                    padding_mm=2,
                ),
                axis_layout=dict(
                    x=dict(label_visible=False, tick_labels_visible=False),
                    y=dict(label_visible=False, tick_labels_visible=False),
                ),
            )
        )
    return dict(
        name="Fig1a",
        panel_size="60x47",
        bindings={k: dict(source="prepared/signal.csv", sample_id=k) for k in "AB"},
        views=views,
    )
