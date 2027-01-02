"""Independent proposal, native geometry, interchange and source-evidence checks."""

from collections import Counter
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import load_workbook
import pymupdf

from sciplot_core.current import figure, project
from sciplot_core.study import handle, Study
from sciplot_core.studio_core.svg_interop_audit import audit

from . import atlas_data as data


def expected_rejection(trial, args, error):
    controls = {
        data.ENERGY: ("co2.csv", "expected 0.60 eV", "0.88"),
        data.FLOW: ("draft.csv", "Unbalanced flow at Viscous", "in − out = 1"),
    }
    if trial.case not in controls or "negative_control" in trial.events:
        return False
    file, *parts = controls[trial.case]
    message = error.get("structuredContent", {}).get("message", "")
    if file not in str(args.get("figures")) or not all(p in message for p in parts):
        return False
    study = Study(trial.root)
    assert not study.document()[0]["figures"] and not list(study.proposals.iterdir())
    trial.events.add("negative_control")
    trial.row["negative_control"] = message
    return True


def _columns(f, layer, keys):
    cols = f["datasets"][layer["dataset_id"]]["columns"]
    return list(zip(*(cols[k]["values"] for k in keys), strict=True))


def _batch(old, events, panels, intermediate):
    a, b = panels
    assert a["datasets"] == old["datasets"]
    line = figure.compile_plot(a)["views"][0]["layers"][0]["marks"][0]
    assert line["style"]["line_width_pt"] == 1.2
    if not intermediate:
        assert {"batch", "retarget", "measurements_unchanged", "refreshed"} <= events
        assert all(
            p["spec"]["journal"] == "wiley" and p["spec"]["layout"]["width_mm"] == 80
            for p in panels
        )
    v = b["spec"]["views"][0]
    assert len(v["layers"]) == 2
    assert all(layer["marks"][0]["type"] == "bar" for layer in v["layers"])
    assert any(
        d.get("type") == "bracket" and d["text"] == "***" and d["y"] == 10 for d in v["decorations"]
    )
    assert b["spec"]["scales"][1]["domain_rule"]["auto_headroom"]["maximum"] > 12.25


def check_local_edit(old, candidate, drift):
    """Only the requested stroke width and its explicit provenance may change."""
    wanted = deepcopy(old["declaration"])
    current = deepcopy(candidate["declaration"])
    for declaration in (wanted, current):
        style = declaration["views"][0]["layers"][0]["marks"][0]["style"]
        style.pop("line_width_pt", None)
        origin = declaration.setdefault("preference_origin", {}).setdefault("main", {})
        origin.pop("line_width_pt", None)
    if current != wanted or old["datasets"] != candidate["datasets"]:
        drift.append("batch_nontarget_change")
        raise ValueError("Unrequested change to the previously accepted panel.")


def inspect_batch(trial, doc, entry):
    if trial.case != data.BATCH:
        return
    old = trial.before
    a = doc["figures"][0]
    if entry["kind"] == "batch":
        assert [s["kind"] for s in entry["steps"]] == ["adjust", "create", "compose"]
        assert "layout_repair" in entry["panels"]["Fig1b"]
        if trial.benchmark_version == 7:
            from .layer_contract import check_width

            try:
                check_width(
                    [old], doc["figures"], "Fig1a", "layer:main:signal", 1.2, added=("Fig1b",)
                )
            except (ValueError, KeyError):
                trial.row["unexpected_drift"].append("batch_nontarget_change")
                raise
        else:
            check_local_edit(old, a, trial.row["unexpected_drift"])
        _batch(old, trial.events, doc["figures"], True)
        trial.row["verified_reports"] += 1
    else:
        proof = entry["retarget"]
        original = Study(trial.root).document()[0]["figures"]
        before = {p["name"]: p["datasets"] for p in original}
        actual = {p["name"]: p["datasets"] for p in doc["figures"]}
        if before != actual or proof["unexpected_drift"]:
            trial.row["unexpected_drift"].append("retarget_datasets")
            raise ValueError("Retarget changed frozen evidence.")
        assert proof["target_journal"] == "wiley" and proof["verified_panels"] == 2
        if trial.benchmark_version == 7:
            for prior, candidate in zip(original, doc["figures"], strict=True):
                for field in ("name", "plot_id", "bindings", "statistics", "sources"):
                    assert project.encode(prior[field]) == project.encode(candidate[field])
                for field in ("views", "preference_origin"):
                    assert prior["declaration"].get(field) == candidate["declaration"].get(field)
        trial.row["frozen_sha256"] = project.digest(actual)
        trial.events.add("measurements_unchanged")
        _batch(old, trial.events | {"retarget"}, doc["figures"], False)
        trial.row["verified_reports"] += 1
    assert old["datasets"] == a["datasets"]
    group = entry["grid"][0]
    assert [(c["panel"], c["col"], c["row"]) for c in group["plate"] if "panel" in c] == [
        ("Fig1a", 0, 0),
        ("Fig1b", 3, 0),
    ]
    assert group["tracks"]["columns_mm"] == (
        [44, 44, 4, 44, 44] if entry["kind"] == "batch" else [40, 40, 10, 40, 40]
    )


def check(case, before, events, panels):
    assert [p["name"] for p in panels] == (
        ["Fig1a", "Fig1b"] if case in (data.MIRROR, data.BATCH) else ["Fig1a"]
    )
    if case == data.BATCH:
        return _batch(before, events, panels, False)
    f = panels[0]
    ir = figure.compile_plot(f)
    views = ir["views"]
    first = views[0]
    layer = first["layers"][0]
    coord = first.get("coordinate", {})
    if case in (data.ENERGY, data.FLOW):
        assert "negative_control" in events
    if case in (data.CURTAIN, data.SURFACE, data.SHADOW):
        assert coord["kind"] == "cartesian_3d" and (case == data.CURTAIN or first["continuous"])
        if case == data.CURTAIN:
            assert coord["waterfall_curtain"] and 0 < coord["fill_opacity"] <= 0.45
            assert _columns(f, layer, "xyz") == data.SCANS
        elif case == data.SURFACE:
            assert coord["floor_contour"]["enabled"] and coord["drop_lines"] == "floor"
            assert sorted(_columns(f, layer, "xyz")) == sorted(data.GRID)
            assert _columns(f, first["layers"][1], "xyz") == data.OBS
        else:
            assert all(coord["wall_projections"][k] for k in ("xy", "yz", "xz", "drop_lines"))
            assert _columns(f, layer, ["x", "y", "z", "color"]) == data.CATS
    elif case == data.ENERGY:
        info = first["pathway"]
        assert set(info["series"]) == {"Cu (eV)", "Ag (eV)"}
        (badge,) = info["barriers"]
        assert (
            badge["from"] == "*COOH"
            and badge["to"] == "TS1"
            and "Cu" in str(badge["series"])
            and "0.60" in badge["text"]
        )
    elif case == data.ROSE:
        assert coord["span_deg"] == 180 and coord["radial_scaling"] == "area"
    elif case == data.MATRIX:
        info = first["matrix_plot"]
        assert info["triangle"] == "split" and info["diagonal"] == "labels"
        assert first["continuous"]["color_range"] == [-1, 1]
    elif case == data.JOINT:
        frames = {p["view_id"].split(":")[-1]: p["plot_mm"] for p in ir["layout"]["panels"]}
        triplet = {v["id"].split(":")[-1]: v for v in views}
        assert set(frames) == {"main", "top", "right"}
        assert (
            frames["main"][::2] == frames["top"][::2]
            and frames["main"][1::2] == frames["right"][1::2]
        )
        marks = {k: v["layers"][0]["marks"][0] for k, v in triplet.items()}
        assert marks["main"]["type"] == "point" and marks["top"]["type"] == "bar"
        assert marks["right"]["area_fill"] and triplet["right"]["orientation"] == "vertical"
        for id, vals in zip(("main", "top", "right"), data.TABLES[case], strict=True):
            assert _columns(f, triplet[id]["layers"][0], "xy") == vals[2]
    elif case == data.FACET:
        assert len(views) == 6 and len(f["datasets"]) == 6
        assert all(
            v["facet_strip"]["context_traces"] and v["facet_strip"]["style"] == "bar" for v in views
        )
        assert len({p["plot_mm"][0] for p in ir["layout"]["panels"]}) == 3
        assert len({p["plot_mm"][1] for p in ir["layout"]["panels"]}) == 2
    elif case == data.MIRROR:
        assert [v["mirror_side"] for v in views] == ["top", "bottom"]
        sy = {s["id"]: s for s in ir["scales"]}
        assert sy[views[1]["layers"][0]["y_scale"]]["direction"] == "descending"
        b = figure.compile_plot(panels[1])
        assert sorted(s["domain"] for s in b["scales"] if s["dimension"] == "y") == [
            [0, 10],
            [35, 50],
            [80, 100],
        ]
    elif case == data.FLOW:
        info = first["record_plot"]
        assert info["kind"] == "alluvial_flow" and not info["allow_unbalanced_nodes"]
        assert info["node_labels"] == "value" and info["fill_opacity"] <= 0.42
    elif case == data.PARALLEL:
        info = first["record_plot"]
        assert [(a["name"], a["unit"]) for a in info["axes"]] == data.AXES
        assert set(info["highlight_samples"]) == {"S07", "S12"}
    else:
        raise ValueError("Unknown case")


def artifacts(trial):
    case = trial.case
    out = Path(handle(trial.root, dict(op="export"), renderer=trial.worker)["path"])
    figures = sorted((out / "figures").glob("*.svg"))
    counters = []
    for path in figures:
        tree = ET.parse(path).getroot()
        audit(tree)
        assert not tree.findall(".//{*}image")
        with pymupdf.open(path.with_suffix(".pdf")) as doc:
            assert not doc[0].get_images(full=True) and doc[0].get_drawings()
        counters.append(Counter(n.get("data-kind") for n in tree.iter() if n.get("data-kind")))
    trial.events.add("svg_audited")
    with closing(load_workbook(out / "Source Data.xlsx", read_only=True)) as book:
        assert (
            len(figures) == len(book.sheetnames) == (2 if case in (data.MIRROR, data.BATCH) else 1)
        )
        tables = [list(s.values) for s in book]
    rows = tables[0][2:]
    parts = counters[0]
    if case == data.CURTAIN:
        assert rows == data.SCANS and parts["ridge"] == 44 and parts["curtain"] == 88
        # All spans of one curtain precede the next one, from the far wall forward.
        sheets = [n[0].get("fill") for n in tree.findall(".//*[@data-kind='curtain']")]
        assert len(set(sheets)) == 4 and all(
            len(set(sheets[i : i + 22])) == 1 for i in range(0, 88, 22)
        )
        facts = dict(observations=len(rows), curtains=4, triangles=parts["curtain"])
    elif case == data.SURFACE:
        assert [r[:3] for r in rows[1:]] == data.GRID
        assert [r[4:7] for r in rows[1:] if len(r) > 4 and r[4] is not None] == data.OBS
        assert (
            parts["floor-contour"]
            and parts["drop-floor"] >= 3
            and parts["surface"]
            and parts["point"] == 3
        )
        assert len(tree.findall(".//{*}linearGradient")) == 1
        facts = dict(grid_points=12, samples=3, floor_contours=parts["floor-contour"])
    elif case == data.SHADOW:
        assert rows == data.CATS and parts["point"] == len(rows)
        for plane in ("xy", "xz", "yz"):
            assert parts[plane] == len(rows) and parts["drop-" + plane] >= len(rows)
        facts = dict(observations=len(rows), projections=len(rows) * 3)
    elif case == data.ENERGY:
        assert [(r[0], r[1], r[2], r[5]) for r in rows] == data.STEPS
        assert parts["barrier-head"] == parts["transition"] == 2 and parts["state"] == 8
        facts = dict(barrier_eV=0.6, states=8, transitions=2)
    elif case == data.ROSE:
        assert parts["rose_sector"] == 6 and rows == data.TABLES[case][0][2]
        facts = dict(sectors=6, span_deg=180, scaling="area")
    elif case == data.MATRIX:
        assert [list(r[1:]) for r in rows] == data.CORR
        assert parts["bubble"] == parts["value"] == 15 and parts["variable"] == 6
        colors = {
            t.get("fill", "").lower()
            for n in tree.findall(".//*[@data-kind='value']")
            for t in n.iter()
        }
        assert {"#171717", "#ffffff"} <= colors
        facts = dict(cells=36, bubbles=15, contrast_labels=15)
    elif case == data.JOINT:
        assert rows == data.TABLES[case][0][2]
        facts = dict(points=len(rows), alignment_error_mm=0)
    elif case == data.FACET:
        points = [
            (r[i], int(r[i + 1]), r[i + 2], r[i + 3]) for r in rows[1:] for i in range(0, len(r), 5)
        ]
        assert sorted(points) == sorted(data.TRACES)
        assert parts["context-trace"] >= 30 and parts["facet-strip"] == 5
        assert "6 traces shown" in (out / "Statistical_Reporting_Summary.md").read_text()
        facts = dict(measured_rows=len(points), facets=6, context_traces=parts["context-trace"])
    elif case == data.MIRROR:
        assert [(r[0], r[1], r[4]) for r in rows[1:]] == data.TABLES[case][0][2]
        assert tables[1][2:] == data.TABLES[case][1][2] and counters[1]["break-slash"] == 4
        facts = dict(positive_reference_points=4, breaks=2)
    elif case == data.FLOW:
        assert rows == data.EDGES and parts["ribbon"] == 5 and parts["flow-label"] == 6
        facts = dict(links=len(rows), imbalance=0)
    elif case == data.PARALLEL:
        assert [list(r) for r in rows] == data.SAMPLES
        assert parts["profile"] == 15 and parts["unit"] == parts["quantity"] == parts["ruler"] == 8
        assert parts["sample"] == 2 and parts["tick-value"] >= 16
        facts = dict(profiles=len(rows), rulers=8, tick_labels=parts["tick-value"])
    elif case == data.BATCH:
        assert rows == data.TABLES[case][0][2] and tables[1][2:] == data.TABLES[case][1][2]
        assert list((out / "plates").glob("*.svg"))
        facts = dict(verified_panels=2, track_mm=170, data_drift=0)
    else:
        raise ValueError("Unknown case")
    trial.row["facts"] = facts
    trial.events.add("source_data_audited")
