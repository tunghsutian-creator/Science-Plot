"""Independent reviewer of raw measurements, sealed pending documents and native vectors."""

from collections import defaultdict
import csv
from hashlib import sha256
from math import isclose, pi, sqrt
from statistics import linear_regression, mean, median, quantiles, stdev
import unicodedata

from openpyxl import load_workbook

from sciplot_core.current import figure, project
from sciplot_core.study import Study, derivation, proposals, source_data
from . import raw_inputs, vector_ink


def rows(path):
    with path.open(encoding="utf-8-sig") as stream:
        return list(csv.reader(stream))[1:]


def same(a, b):
    return len(a) == len(b) and all(
        isclose(x, y, rel_tol=2e-6, abs_tol=1e-9) for x, y in zip(a, b, strict=True)
    )


def paired(a, b):
    return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))


def mechanical_truth(raw, ids):
    answers = defaultdict(dict)
    curves = {}
    for s in ids:
        work = {}
        tests = {}
        for p in sorted(raw.glob(s + "_tensile_*.csv")):
            x, y = zip(*[tuple(map(float, r)) for r in rows(p)], strict=True)
            sid = p.stem.split("_")[-1]
            tests[sid] = list(zip(x, y, strict=True))
            work[sid] = sum((x[i] - x[i - 1]) * 0.005 * (y[i] + y[i - 1]) for i in range(1, len(x)))
        assert len(work) == 5
        candidates = {
            min(work, key=lambda q: abs(work[q] - center))
            for center in (median(work.values()), mean(work.values()))
        }
        curves[s] = {q: tests[q] for q in candidates}
        answers["toughness"][s] = list(work.values())
        # Optional panels must be identified by their observations, too. A
        # tensile slope and a peak stress can both honestly carry MPa.
        for test in tests.values():
            x, y = zip(
                *[(strain / 100, stress) for strain, stress in test if strain <= 1], strict=True
            )
            answers["modulus"].setdefault(s, []).append(linear_regression(x, y).slope)
            answers["strength"].setdefault(s, []).append(max(value for _, value in test))
            answers["elongation"].setdefault(s, []).append(test[-1][0])
        areas = defaultdict(list)
        density = {}
        area_density = {}
        for sid, _, _, area, frame, solid, foam in rows(raw / f"{s}_cells.csv"):
            areas[sid].append(float(area))
            area_density[sid] = len(areas[sid]) / (float(frame) * 1e-8)
            density[sid] = area_density[sid] ** 1.5 * float(solid) / float(foam)
        answers["diameter"][s] = [
            mean(sqrt(a * 4 / pi) for a in samples) for samples in areas.values()
        ]
        answers["density"][s] = list(density.values())
        answers["area_density"][s] = list(area_density.values())
    return answers, curves


def scan(raw, s, points):
    cooling = {float(x): float(y) for stage, x, y in rows(raw / f"{s}_DSC.csv") if stage == "cool"}
    assert all(
        x in cooling and isclose(y, cooling[x], rel_tol=1e-5, abs_tol=1e-8) for x, y in points
    )
    t = [a for a, _ in points]
    assert len(t) >= 10 and all(x > y for x, y in zip(t[:-1], t[1:], strict=True))
    assert min(cooling, key=cooling.get) in t


def relaxation(path):
    ramp = [tuple(map(float, row)) for row in rows(path)]
    plateau = [(t, g) for t, e, g, valid in ramp if valid and e == 1]
    t0, g0 = max(plateau, key=lambda r: r[1])
    points = []
    tail = []
    for t, g in plateau:
        if t <= t0:
            continue
        if points and points[-1][1] == 0:
            tail.append((t, g))
        else:
            points.append((t - t0, max(0, g / g0)))
    return points, tail


def check_tail(root, s, tail):
    # Column order / file names are not part of the scientific answer.
    found = set()
    for path in (root / "prepared").glob("*.csv"):
        for row in rows(path):
            if "after_zero_cutoff" not in row or not (s in row or s in path.stem):
                continue
            numbers = set()
            for cell in row:
                try:
                    numbers.add(float(cell))
                except ValueError:
                    pass
            for t, g in tail:
                if t in numbers and g in numbers:
                    found.add((t, g))
    assert found == set(tail), ("post-cutoff original readings", len(found), len(tail))


def layers(fig, ir, palette):
    assert fig["spec"]["rendering_contract"]["contract_id"].endswith("-v5")
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    kinds = set()
    observed = {}
    markers = set()
    colors = []
    for view in ir["views"]:
        for layer in view["layers"]:
            if not layer.get("visible", True) or layer["role"] == "guide":
                continue
            src = sources[layer["dataset_id"]]
            sid = src["sample_id"]
            ink = palette[sid]
            if ink not in colors:
                colors.append(ink)
            for mark in layer["marks"]:
                if not mark.get("visible", True):
                    continue
                kind, style = mark["type"], mark["style"]
                kinds.add(kind)
                channel = {
                    "point": "marker_color",
                    "bar": "border_color",
                    "boxplot": "border_color",
                }.get(kind, "line_color")
                assert style[channel].lower() == ink, (fig["name"], sid, kind, style[channel], ink)
                if kind == "point":
                    markers.add(style["marker"])
                if kind == "line" and not layer["id"].startswith("aux:"):
                    if layer["role"] == "measurement" and src.get("series_role", "data") == "data":
                        assert style["line_style"] == "solid", (
                            fig["name"],
                            sid,
                            "line_style",
                            style["line_style"],
                        )
                    cols = fig["datasets"][src["dataset_id"]]["columns"]
                    assert sid not in observed
                    observed[sid] = (
                        src,
                        list(zip(cols["x"]["values"], cols["y"]["values"], strict=True)),
                    )
    assert set(colors) == set(palette.values())
    return kinds, observed, markers, colors


def check_computed_group(group):
    """Verify frozen one-table evidence against its observations without using the engine."""
    values = group["values"]
    n = len(values)
    assert n == group["n"] == len(set(group["rows"])) == len(set(group["specimens"]))
    assert n == len(group["specimens"]) == len(group["rows"])
    mu, sd = mean(values), stdev(values)
    assert same((group["mean"], group["sd"]), (mu, sd))
    computed = group["computed"]
    assert same((computed["sd"], computed["sem"]), (sd, sd / sqrt(n)))
    q1, mid, q3 = quantiles(values, n=4, method="inclusive")
    span = 1.5 * (q3 - q1)
    kept = [v for v in values if q1 - span <= v <= q3 + span]
    box = computed["box"]
    assert same(
        [box[k] for k in ("mean", "q1", "median", "q3", "whisker_low", "whisker_high")],
        [mu, q1, mid, q3, min(kept), max(kept)],
    )


def check_statistical_evidence(fig, state, root):
    if fig.get("derivations"):
        # The sidecar is already authenticated by derivation.registered and validate.
        return
    paths = {source["relative_path"] for source in fig["sources"]}
    outputs = set()
    for script in state["scripts"].values():
        if not paths.intersection(script["outputs"]):
            continue
        assert script["inputs"]
        for item in [script, *(state["raw_files"][i] for i in script["inputs"])]:
            assert sha256((root / item["path"]).read_bytes()).hexdigest() == item["sha256"]
        outputs.update(script["outputs"])
    assert paths and paths <= outputs
    for group in fig["statistics"].values():
        check_computed_group(group)


def check_statistical_sheet(sheet, groups):
    """Read both the legacy column format and the frozen summary with specimen pairs."""
    if not all("computed" in group for group in groups):
        columns = list(zip(*sheet[2:], strict=True))
        assert len(columns) == len(groups)
        for col, group in zip(columns, groups, strict=True):
            assert same([v for v in col if v is not None], group["values"])
        return
    assert sheet[2][:5] == ("Sample", "n", "Mean", "SD", "SEM")
    assert len(sheet[2]) == 11 + 2 * len(groups)
    for i, group in enumerate(groups):
        col = 11 + 2 * i
        row = sheet[i + 3]
        assert row[0] == sheet[1][col] == group["sample_id"]
        assert sheet[2][col] == "Specimen ID"
        stats = group["computed"]
        values = [group["n"], group["mean"], stats["sd"], stats["sem"]]
        values += [stats["box"][k] for k in ("whisker_low", "q1", "median", "q3", "whisker_high")]
        assert same(row[1:10], values)
        pairs = [
            (r[col], r[col + 1]) for r in sheet[3:] if r[col] is not None or r[col + 1] is not None
        ]
        assert [sid for sid, _ in pairs] == group["specimens"]
        assert same([y for _, y in pairs], group["values"])


def compare_statistics(fig, answers, kinds):
    facts = {g["sample_id"]: g for g in fig["statistics"].values()}
    for key, expected in answers.items():
        if facts.keys() != expected.keys() or not all(
            same(sorted(facts[s]["values"]), sorted(v)) for s, v in expected.items()
        ):
            continue
        assert all(g["n"] == len(expected[s]) and "sd" in g for s, g in facts.items())
        for row in facts.values():
            if key == "toughness":
                assert row["unit"] == "MJ m⁻³" and "bar" in kinds
            if key == "diameter":
                assert row["unit"] in ("µm", "μm") and {"boxplot", "point"} <= kinds
            if key == "density":
                assert "cm" in row["unit"] and ("⁻³" in row["unit"] or "-3" in row["unit"])
        return key
    return None


def curve_check(root, observed, ir, kinds, markers, curves, book):
    raw = root / "raw"
    key = next(iter(observed.values()))[0]["y_quantity"]
    scales = {s["dimension"]: s for s in ir["scales"]}
    offset = 0
    for sid, (source, values) in observed.items():
        if key in {"tensile", "tensile_stress", "stress"} and curves:
            selected = [name for name, xy in curves[sid].items() if paired(values, xy)]
            assert len(selected) == 1, "Representative tensile curve"
            assert selected[0] in str(source.get("specimen_id", "")) + str(source["sample"]) + str(
                book[0][offset]
            )
        elif key == "heat_flow":
            scan(raw, sid, values)
            assert ir["views"][0]["waterfall"]["labels"] == "inside_baseline"
            assert len(ir["annotations"]) >= len(observed)
            assert scales["x"]["domain"][1] < 260
        elif key == "tan":
            freq = rows(raw / f"{sid}_frequency.csv")
            assert scales["y"]["transform"] == "log"
            assert paired(values, [(float(x), float(y)) for x, y, _ in freq])
            assert paired(
                values, [r[offset : offset + 2] for r in book[2:] if r[offset] is not None]
            )
            if any(r[-1] == "WMa" for r in freq):
                assert source["quality_flag"]["values"] == [r[-1] for r in freq]
        elif key in {"e1", "storage_modulus"}:
            assert paired(values, [tuple(map(float, r)) for r in rows(raw / f"{sid}_DMTA.csv")])
            assert "point" in kinds and len(markers) == len(observed)
        elif key in {"norm", "normalized_modulus"}:
            expected, tail = relaxation(raw / f"{sid}_relaxation.csv")
            assert scales["y"]["transform"] == "linear"
            assert paired(values, expected) and min(x for x, y in values) > 0
            assert paired(
                values, [r[offset : offset + 2] for r in book[2:] if r[offset] is not None]
            )
            if tail:
                check_tail(root, sid, tail)
                assert sum(y == 0 for x, y in values) == 1
        offset += 2
        if (status := source.get("quality_flag")) and any(status["values"]):
            assert book[1][offset] == status["header"]
            assert [
                (r[offset] if offset < len(r) else None) or "" for r in book[2 : 2 + len(values)]
            ] == status["values"]
            offset += 1
    return {
        "tensile_stress": "tensile",
        "stress": "tensile",
        "norm": "normalized_modulus",
        "storage_modulus": "e1",
    }.get(key, key)


# Physical expectations for the synthetic measurements, independent of the
# renderer's ontology. Never infer a response from the panel name or order.
_SAMPLE = ("", ("Sample", "Samples", "Group", "Formulation", "Composition"))
_TEMPERATURE = ("°C", ("Temperature", "T"))
_CURVE_AXES = {
    "tensile": (
        ("%", ("Strain", "Tensile strain", "ε")),
        ("MPa", ("Tensile stress", "Stress", "σ")),
    ),
    "heat_flow": (_TEMPERATURE, ("W g⁻¹", ("Heat flow", "Heat flow rate"))),
    "tan": (
        ("rad s⁻¹", ("Angular frequency", "ω")),
        ("", ("tan δ", "Loss factor", "Loss factor, tan δ")),
    ),
    "e1": (_TEMPERATURE, ("MPa", ("E′", "Storage modulus", "Storage modulus, E′"))),
    "normalized_modulus": (
        ("s", ("Δt", "Time", "Time, Δt", "Relaxation time", "Relaxation time, Δt")),
        (
            "",
            (
                "G(t)/G₀",
                "G(t)/G(t₀)",
                "G(t)/G(0)",
                "G/G₀",
                "Normalized modulus",
                "Normalized relaxation modulus",
            ),
        ),
    ),
}
_STAT_AXES = {
    "modulus": (
        "MPa",
        (
            "Modulus",
            "Initial modulus",
            "Elastic modulus",
            "Tensile modulus",
            "Young's modulus",
            "Young modulus",
            "E",
        ),
    ),
    "strength": (
        "MPa",
        (
            "Strength",
            "Tensile strength",
            "Ultimate tensile strength",
            "Maximum tensile stress",
            "UTS",
        ),
    ),
    "elongation": (
        "%",
        (
            "Elongation",
            "Break strain",
            "Strain at break",
            "Elongation at break",
            "Strain at rupture",
            # The raw series ends without a fracture event label.
            "End strain",
            "Final strain",
            "Strain at end",
            "Terminal strain",
            "Strain at last point",
        ),
    ),
    "toughness": ("MJ m⁻³", ("Toughness", "Tensile toughness", "Work to fracture")),
    "diameter": (
        "µm",
        (
            "Diameter",
            "Cell diameter",
            "Equivalent diameter",
            "Equivalent cell diameter",
            "Mean cell diameter",
            "Equivalent circular diameter",
        ),
    ),
    "density": (
        "cells cm⁻³",
        ("Cell density", "Cell number density", "Volumetric cell density", "Volume density"),
    ),
    "area_density": (
        "cells cm⁻²",
        (
            "Area density",
            "Areal density",
            "Areal cell density",
            "Cell area density",
            "Cell areal density",
        ),
    ),
}


def _printed(value):
    # PDF and SVG split math into separate runs and lower superscripts to ordinary digits.
    text = unicodedata.normalize("NFKC", value).translate(str.maketrans("−′’", "-''"))
    return "".join(text.split())


def check_axes(key, ir, statistics, text):
    """Verify both the bound axis semantics and the actual title in each vector."""
    # Neither raw suite contains a measured complex shear modulus magnitude.
    printed = _printed(text)
    assert "|G*|" not in printed, (key, text)
    if key in _CURVE_AXES:
        expected = _CURVE_AXES[key]
    else:
        response = _STAT_AXES.get(key)
        if response is None:
            # Unrequested additional statistics still have to match their own evidence.
            facts = {(r["unit"], r["quantity"]) for r in statistics.values()}
            assert len(facts) == 1, (key, facts)
            unit, quantity = facts.pop()
            response = unit, (quantity,)
        assert all(row["unit"] == response[0] for row in statistics.values())
        expected = _SAMPLE, response
    scales = {s["id"]: s for s in ir["scales"]}
    labels = {}
    for view in ir["views"]:
        for axis in view["axes"]:
            scale = scales[axis["scale_id"]]
            dimension = scale["dimension"]
            unit, titles = expected["xy".index(dimension)]
            label = axis["label"]
            assert scale["unit"] == unit, (key, dimension, scale["unit"], unit)
            title = _printed(label)
            assert title and title in printed, (key, dimension, label, text)
            if key == "heat_flow" and dimension == "y":
                title = title.removesuffix("Exodown")
            candidates = {_printed(t) for t in titles}
            if unit:
                suffix = _printed(unit)
                endings = (f"({suffix})", f"[{suffix}]", f"/{suffix}")
                assert title.endswith(endings), (key, label, unit)
                title = next(title.removesuffix(e) for e in endings if title.endswith(e))
                # An additional binding may already include its unit in the quantity field.
                candidates = {t.removesuffix(e) for t in candidates for e in endings}
            assert title.casefold() in {t.casefold() for t in candidates}, (
                key,
                dimension,
                label,
                titles,
            )
            labels[axis["scale_id"]] = label
    assert {scales[k]["dimension"] for k in labels} == {"x", "y"}, (key, labels)
    return labels


def default_marks(key, kinds, statistics, points):
    """Grade the two unguided tasks on both visible layers and page-space glyphs."""
    if statistics:
        if "bar" in kinds:
            assert kinds == {"bar", "errorbar"} and not points
        else:
            assert kinds == {"boxplot", "point"} and sum(points.values()) == sum(
                row["n"] for row in statistics.values()
            )
    elif key in {"tensile", "heat_flow", "normalized_modulus"}:
        assert kinds == {"line"} and not points, (key, kinds, points)


def manuscript(trial, entry, data, output):
    root = trial.root
    study = Study(root)
    state, _, old, gen = study.snapshot()
    folder = proposals.proposal_dir(study, entry["proposal_id"])
    doc, digest = project.read(folder / "candidate.sciplot")
    assert digest == entry["generation"] and entry["base_generation"] == gen
    assert not old["figures"] and not any(g.get("plate") for g in entry["grid"])
    assert data.get("workbench_opened") and data.get("first_review_guide")
    assert raw_inputs.manifest(root) == trial.before
    assert {v["path"] for v in state["raw_files"].values()} == {"raw/" + p for p in trial.before}
    assert state["scripts"]
    for f in (root / "prepared").glob("*.derivation.json"):
        assert derivation.registered(
            study, state, "prepared/" + f.name.removesuffix(".derivation.json") + ".csv"
        )
    materials = trial.case == raw_inputs.MATERIALS
    ids = [("C" if materials else "R") + str(i) for i in range(3)]
    palette = {s: doc["paper"]["samples"][s]["color"].lower() for s in ids}
    assert len(set(palette.values())) == len(ids)
    answers, curves = mechanical_truth(root / "raw", ids) if materials else ({}, {})
    panels = {f["name"]: f for f in doc["figures"]}
    assert panels.keys() == entry["panels"].keys()
    # The candidate remains pending. Exercise the real publication workbook
    # writer on a detached read-only snapshot, with no accept/export operation.
    path = output / "Source Data.xlsx"
    source_data.write(path, source_data.sheets(panels, {n: n for n in panels}))
    book = load_workbook(path, read_only=True)
    try:
        sheets = {w.title: list(w.values) for w in book}
    finally:
        book.close()
    evidence = {}
    for name, fig in panels.items():
        receipt = entry["panels"][name]["receipt"]
        for ext in ("pdf", "svg"):
            file = folder / "figures" / (name + "." + ext)
            assert sha256(file.read_bytes()).hexdigest() == receipt[ext + "_sha256"]
        assert not {w["code"] for w in receipt.get("soft_warnings", [])} & {
            "cross_panel_sample_color_drift",
            "cross_panel_scale_mismatch",
        }
        derivation.validate(fig)
        ir = figure.compile_plot(fig)
        kinds, observed, markers, colors = layers(fig, ir, palette)
        stat = bool(fig["statistics"])
        if stat:
            check_statistical_evidence(fig, state, root)
            key = compare_statistics(fig, answers, kinds)
            assert key, "Statistical readings must match the independent raw calculation."
            # Hidden replicate layers still supply every source workbook reading.
            check_statistical_sheet(sheets[name], list(fig["statistics"].values()))
        else:
            assert set(observed) == set(ids)
            key = curve_check(root, observed, ir, kinds, markers, curves, sheets[name])
        comparison = key or name
        assert comparison not in evidence, ("duplicate comparison", comparison)
        results = vector_ink.pair(
            folder / "figures",
            fig,
            colors,
            statistics=stat,
            box="boxplot" in kinds,
            require_points="point" in kinds,
            labels=ids if key == "heat_flow" else (),
            flags=3 if key == "tan" else 0,
        )
        for result in results:
            text = result.pop("text")
            result["axes"] = check_axes(key, ir, fig["statistics"], text)
            if key == "heat_flow":
                assert (
                    result["size_mm"] == [60, 55]
                    and result["plot_mm"][0] >= 40
                    and "exo down" in text.lower()
                )
            if key == "e1":
                assert all(
                    2 <= n < len(observed[s][1]) / 3
                    for s, c in palette.items()
                    if (n := result["points"][c])
                )
            default_marks(key, kinds, fig["statistics"], result["points"])
        evidence[comparison] = dict(
            panel=name,
            pdf=results[0],
            svg=results[1],
            points={s: len(v) for s, (_, v) in observed.items()},
        )
    needed = (
        {"tensile", "toughness", "diameter", "density", "heat_flow"}
        if materials
        else {"tan", "e1", "normalized_modulus"}
    )
    assert needed <= evidence.keys(), needed - evidence.keys()
    return dict(
        comparisons=evidence,
        palette=palette,
        raw_files=len(trial.before),
        pending=True,
        workbench_opened=True,
    )
