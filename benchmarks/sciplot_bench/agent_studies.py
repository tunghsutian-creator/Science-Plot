"""Synthetic study setup and independent scoring of the five cross-study scenarios."""

from copy import deepcopy
from hashlib import sha256
from math import sqrt
from pathlib import Path
import subprocess
import sys

from sciplot_core.current import addresses, figure
from sciplot_core.study import Study, handle


# This is an external laboratory script in the synthetic study. SciPlot only verifies its bytes.
STRENGTH_SCRIPT = """import csv, json
from hashlib import sha256
from math import sqrt
from pathlib import Path
from statistics import mean, stdev

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

raw, valid, excluded = [], [], []
for path in sorted(Path("raw").glob("*.csv")):
    raw.append(dict(path=str(path), raw_id=path.stem, sha256=digest(path)))
    with path.open() as stream:
        rows = list(csv.DictReader(stream))
    specimen = dict(sample_id="Foam", specimen_id=path.stem)
    if any(r["flag"] == "slip" for r in rows):
        excluded.append(dict(specimen, reason="grip slip"))
    else:
        valid.append(dict(specimen, included=True, value=max(float(r["stress_MPa"]) for r in rows)))
values = [r["value"] for r in valid]
n, sd = len(values), stdev(values)
summary = dict(sample_id="Foam", n=n, mean=mean(values), sd=sd, sem=sd/sqrt(n), error_definition="SD")
out = Path("prepared/strength.csv")
with out.open("w", newline="") as stream:
    csv.writer(stream).writerows([["Sample","Mean (MPa)","SD (MPa)","n"],["Foam",summary["mean"],sd,n]])
with Path("prepared/values.csv").open("w", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(["Sample","Specimen","Value (MPa)"])
    writer.writerows(["Foam",row["specimen_id"],row["value"]] for row in valid)
out.with_suffix(".derivation.json").write_text(json.dumps(dict(
    schema_version=1, quantity="Strength", unit="MPa", script_id="strength",
    script_sha256=digest(Path(__file__)), raw_inputs=raw, output_sha256=digest(out),
    method=dict(title="Maximum engineering stress", parameters=dict(exclude="slip")),
    specimens=valid, excluded=excluded, summaries=[summary])))
"""

PINS = [
    ("Fig1a", "view:bar", "统计插图左移 2 mm。"),
    ("Fig1b", "layer:main:alpha", "将 XPS 的 alpha 分峰线色改为 #125DA3。"),
    ("Fig1b", "layer:main:beta", "将 XPS 的 beta 分峰线色改为 #A34512。"),
    ("Fig2a", "decoration:bar:sig", "原始检验已复核，显著性括号改为 **。"),
    ("Fig2a", "axis:main:x", "主图横轴改为 0 至 12 秒，已有刻度不变。"),
]


def accept(root, worker, kind, **args):
    proposal = handle(root, dict(op="propose", kind=kind, **args), renderer=worker)
    assert proposal["layout_ok"], proposal.get("layout_issues")
    handle(root, dict(op="accept", proposal_id=proposal["proposal_id"]), renderer=worker)


def statistics_binding(name, error, order, *, named=False):
    def path(role):
        return {"table": role} if named else {"source": "prepared/" + role + ".csv"}

    return dict(
        quantity="Strength",
        unit="MPa",
        order=order,
        summary=dict(**path(name), sample_id=0, mean=1, n=3, **{error: 2}),
        replicates=dict(
            **path("values" if not named else name + "_values"), sample_id=0, specimen_id=1, value=2
        ),
    )


def bars(name, binding):
    return dict(
        name=name,
        panel_size="90x55",
        bindings=dict(stats=binding),
        views=[dict(id="main", rule_id="categorical", bindings=["stats"])],
    )


def ledger_study(root, worker):
    def write(name, average):
        error = name.upper()
        scale = sqrt(3) if name == "sem" else 1
        data = [("Control", 10), ("Foam", average)]
        (root / f"prepared/{name}.csv").write_text(
            f"Sample,Mean (MPa),{error} (MPa),n\n"
            + "".join(f"{sid},{v},{1 / scale},3\n" for sid, v in data)
        )
        (root / f"prepared/{name}_values.csv").write_text(
            "Sample,Specimen,Value (MPa)\n"
            + "".join(f"{sid},{sid}{j},{v + j - 2}\n" for sid, v in data for j in (1, 2, 3))
        )

    write("sd", 12)
    write("sem", 8)
    names = ("sd", "sem")
    tables = {
        k: dict(source=f"prepared/{k}.csv") for name in names for k in (name, name + "_values")
    }
    panels = [
        bars(panel, statistics_binding(kind, kind, ["Control", "Foam"], named=True))
        for panel, kind in zip(("Fig1b", "Fig2a"), names, strict=True)
    ]
    accept(
        root,
        worker,
        "create",
        figures=panels,
        paper=dict(
            tables=tables,
            samples=dict(
                Control=dict(color="#315B78", marker="circle"),
                Foam=dict(color="#C75330", marker="square"),
            ),
        ),
    )
    handle(root, dict(op="export", formats=["svg"]), renderer=worker)
    accept(root, worker, "rename", renames={"Fig1b": "Fig2a", "Fig2a": "Fig1b"})
    write("sd", 15)
    accept(root, worker, "revise", refresh=[dict(table=k) for k in ("sd", "sd_values")])
    return Study(root).document()[1]


def seed(root, worker, case):
    from .agent_cases import graph, statistics

    folder = root / "prepared"
    if case == "derivation_audit":
        raw = {}
        for i in range(1, 7):
            path = root / f"raw/T{i}.csv"
            flag = "slip" if i == 4 else "ok"
            path.write_text(
                "strain_pct,stress_MPa,flag\n0,0,ok\n5,5,ok\n"
                f"10,{60 if flag == 'slip' else 10 + i},{flag}\n15,4,ok\n"
            )
            raw[path.stem] = sha256(path.read_bytes()).hexdigest()
        (root / "scripts/strength.py").write_text(STRENGTH_SCRIPT)
        subprocess.run([sys.executable, "-I", "-B", "scripts/strength.py"], cwd=root, check=True)
        return raw
    if case == "custom_domain_offline":
        (folder / "cell.csv").write_text("Pulse duration (ms),Stress (MPa)\n0,1\n1,2\n2,4\n3,2\n")
        return None
    if case == "clone_cross_study":
        previous = root.parent / "prior"
        previous.mkdir()
        handle(previous, dict(op="init", title="Historical"))
        panel = graph(previous / "prepared", "toughness")
        panel["bindings"]["stats"], inset = statistics()
        panel["views"].append(inset)
        accept(previous, worker, "create", figures=[panel])
        (folder / "foam.csv").write_text(
            "Strain (%),Tensile stress (MPa),Tensile stress (MPa)\n0,0,0\n2,5,9\n5,11,16\n8,17,20\n10,18,22\n"
        )
        (folder / "summary.csv").write_text("Sample,Mean (MJ/m3),SD (MJ/m3),n\nA,3,1,3\nB,6,1,3\n")
        (folder / "raw.csv").write_text(
            "Sample,ID,Value (MJ/m3)\nA,A1,2\nA,A2,3\nA,A3,4\nB,B1,5\nB,B2,6\nB,B3,7\n"
        )
        return Study(previous).document()[1]
    if case == "ledger_fact_check":
        return ledger_study(root, worker)
    assert case == "batch_pin_queue"
    (folder / "xps.csv").write_text(
        "Binding energy (eV),Intensity (a.u.),Fit,Alpha,Beta,Base\n281,1,1,0,0,1\n282,5,5,4,0,1\n283,4,4,2,1,1\n284,6,6,0,5,1\n285,1,1,0,0,1\n"
    )
    series = [
        dict(binding_id=bid, y=i, label=bid, sample_id="Film", series_role=role)
        for i, (bid, role) in enumerate(
            zip(
                ("measured", "total", "alpha", "beta", "base"),
                ("data", "fit", "fit_component", "fit_component", "baseline"),
                strict=True,
            ),
            1,
        )
    ]
    xps = dict(
        name="Fig1b",
        rule_id="xps_spectrum",
        source="prepared/xps.csv",
        x=0,
        series=series,
        legend=False,
        panel_size="120x55",
    )
    panels = [graph(folder, "pin"), xps, dict(graph(folder, "annotations"), name="Fig2a")]
    accept(root, worker, "create", figures=panels)
    for name, target, text in PINS:
        pin = dict(x=0.7, y=0.6, text=text, target=target)
        handle(root, dict(op="context", selected_panel=name, add_pin=pin))
    return Study(root).document()[0]["figures"]


def ledger_facts(data):
    """Extract only facts requested by the reader, independent of panel iteration order."""
    return dict(
        comparisons={
            row["panel"]: dict(
                error=row["error_definition"], pct=row["comparisons"][0]["pct_change"]
            )
            for row in data["quantitative_facts"]
            if row["sample_id"] == "Foam"
        },
        impacted=sorted({row["panel"] for row in data["impacted_by_recent_updates"]}),
        renamed={
            row["historical_panel"]: row["panel"]
            for row in data["figure_mapping"]["history"]
            if row["panel"] != row["historical_panel"]
        },
    )


def check_queue(before, panels):
    """Compare every declaration, including unpinned properties on a pinned object."""
    assert [f["name"] for f in panels] == [f["name"] for f in before]
    for old, new in zip(before, panels, strict=True):
        name = new["name"]
        expected = deepcopy(old["declaration"])
        targets = addresses.catalog(expected)
        if name == "Fig1a":
            targets["view:bar"]["placement"]["box_mm"][0] -= 2
        elif name == "Fig1b":
            for key, color in [("alpha", "#125DA3"), ("beta", "#A34512")]:
                mark = targets["layer:main:" + key]["marks"][0]
                mark["style"]["line_color"] = color
                if "Film" in old["sample_contract"]:
                    mark.setdefault("color_overrides", {})["line_color"] = color
        else:
            targets["decoration:bar:sig"]["text"] = "**"
            scale = next(s for s in expected["scales"] if s["id"] == "scale:main:x")
            scale["domain"] = [0, 12]
            scale["domain_rule"].update(
                minimum=dict(mode="fixed", value=0), maximum=dict(mode="fixed", value=12)
            )
        assert old["datasets"] == new["datasets"] and new["declaration"] == expected, name


def verify(case, root, before, events, panels):
    if case == "ledger_fact_check":
        assert before == Study(root).document()[1] and "ledger_checked" in events
        return
    if case == "batch_pin_queue":
        assert "five_pins" in events
        check_queue(before, panels)
        return
    (panel,) = panels
    assert panel["name"] == "Fig1a"
    if case == "clone_cross_study":
        assert "recipe" in events and panel["recipe_origin"]["generation"] == before
        assert Study(root.parent / "prior").document()[1] == before
        assert panel["spec"]["journal"] == "nature" and panel["spec"]["layout"]["width_mm"] == 88
        assert panel["declaration"]["views"][1]["placement"]["anchor"] == "top-right"
        assert [panel["datasets"][k]["columns"]["y"]["values"][-1] for k in ("a", "b")] == [18, 22]
        assert sorted(row["mean"] for row in panel["statistics"].values()) == [3, 6]
    elif case == "custom_domain_offline":
        assert {"domain_saved", "offline"} <= events
        assert not (Path.home() / ".sciplot/domains").exists()
        assert panel["domain_contracts"] and panel["rule_id"] == "cell_pulse"
        layer = figure.compile_plot(panel)["views"][0]["layers"][0]
        assert layer["marks"][0]["style"]["line_width_pt"] == 1.3
    elif case == "derivation_audit":
        assert {"registered", "strength_table", "card"} <= events
        (card,) = handle(root, dict(op="derivation", panel="Fig1a", target="layer:main:bars-Foam"))[
            "cards"
        ]
        assert card["verified"] and card["error_definition"] == "SD"
        assert {r["raw_id"]: r["sha256"] for r in card["raw_inputs"]} == before
        assert {r["specimen_id"]: r["value"] for r in card["specimens"]} == {
            f"T{i}": 10 + i for i in (1, 2, 3, 5, 6)
        }
        assert card["summary"]["n"] == 5 and card["summary"]["mean"] == 13.4
        (excluded,) = card["excluded"]
        assert excluded["specimen_id"] == "T4" and "slip" in excluded["reason"]
    else:
        raise AssertionError(case)
