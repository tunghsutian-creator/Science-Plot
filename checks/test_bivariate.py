"""Physical crosses and independent evidence for both material properties."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from statistics import stdev

import pytest
from sciplot_core.current import figure, project, public_data, service, view_graph
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.study import manuscript_ledger, statistical_report
from test_paper_ink import build, render


def crosses(root, kind="direct"):
    path = root / "x.csv"
    path.write_text(
        "Elongation (%),Strength (MPa),DX (%),DY (MPa),Left (%),Right (%),Bottom (MPa),Top (MPa)\n"
        "10,15,4,3,5,14,9,18\n20,9,2,0,19,25,7,11\n"
    )
    data = dict(x=0, y=1, x_err=2, y_err=3)
    definitions = dict(x_error_definition="SD", y_error_definition="SEM")
    req = dict(name="Fig1a", panel_size="90x55")
    if kind == "primitive":
        return dict(
            req,
            bindings={"trade": dict(source=str(path))},
            views=[
                dict(
                    id="main",
                    layers=[
                        dict(
                            binding_id="trade",
                            mappings=data,
                            **definitions,
                            marks=[dict(type="point"), dict(type="errorbar")],
                        )
                    ],
                )
            ],
        )
    if kind == "bounds":
        data = dict(x=0, y=1, x_low=4, x_high=5, y_low=6, y_high=7)
        definitions = dict(x_error_definition="min_max", y_error_definition="explicit_bounds")
    if kind == "composite":
        return dict(
            req,
            rule_id="composite_plot",
            layers=[dict(type="errorbar", source=str(path), **data, **definitions)],
        )
    return dict(req, source=str(path), rule_id="ordinary_xy", marks="point", **data, **definitions)


@pytest.mark.parametrize("kind", ["direct", "bounds", "primitive", "composite"])
def test_cross_geometry(tmp_path, kind):
    fig = build(crosses(tmp_path, kind))
    ir = figure.compile_plot(fig)
    [layer] = ir["views"][0]["layers"]
    assert [m["type"] for m in layer["marks"]] == ["errorbar", "point"]
    cols = fig["datasets"][layer["dataset_id"]]["columns"]
    assert cols["x_low"]["values"] == ([5, 19] if kind == "bounds" else [6, 18])
    assert cols["y_high"]["values"] == ([18, 11] if kind == "bounds" else [18, 9])
    for scale in ir["scales"]:
        d = scale["dimension"]
        lo, hi = scale["domain"]
        assert lo < min(cols[d + "_low"]["values"]) <= max(cols[d + "_high"]["values"]) < hi
    nodes = [n["settings"] for n in drawing_plan(ir) if n.get("mark_id") == layer["marks"][0]["id"]]
    assert len(nodes) == 12
    from sciplot_core.plot_backends.key_layout import Ink

    frame = ir["layout"]["panels"][0]["plot_mm"]
    x, y, width, height = frame
    bars, ends = Ink(ir, ir["views"][0], frame).groups[layer["marks"][0]["id"]]
    assert len(bars) == 4 and len(ends) == 8
    assert sum(a == u for a, _, u, _, _ in ends) == 4
    expected = layer["marks"][0]["style"]["cap_width_pt"] * 25.4 / 72
    for a, b, u, v, radius in ends:
        assert abs(u - a) + abs(v - b) == pytest.approx(expected)
        assert (
            x + radius < a <= u < x + width - radius and y + radius < b <= v < y + height - radius
        )
    shafts = [n for n in nodes if n["positioning"] == "axes"]
    assert len(shafts) == 4
    assert sum(n["xPos"] != n["xPos2"] for n in shafts) == 2
    caps = [n for n in nodes if n["positioning"] == "relative"]
    assert sum(n["xPos"] != n["xPos2"] for n in caps) == 4
    assert sum(n["yPos"] != n["yPos2"] for n in caps) == 4
    svg = render(fig, tmp_path)
    assert {s.get("data-error-axis") for s in svg.iter()} >= {"x", "y"}
    facts = list(manuscript_ledger.panel_facts(fig))
    assert [(f["channel"], f["error_definition"], f["n"]) for f in facts] == [
        ("x", "min_max" if kind == "bounds" else "SD", None),
        ("y", "explicit_bounds" if kind == "bounds" else "SEM", None),
    ]
    assert facts[0]["bounds"]["x_low"] == cols["x_low"]["values"]
    assert facts[1]["bounds"]["y_high"] == cols["y_high"]["values"]
    rows = list(public_data.sheet(fig).rows())
    assert {10, 15, *((5, 14, 9, 18) if kind == "bounds" else (6, 14, 12, 18, 4, 3))} <= set(
        rows[-2]
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(x_err=2, x_low=4, x_high=5),
        dict(x_err=3),
        dict(y_err=2),
        dict(x_error_definition="iqr"),
        dict(y_error_definition="CI"),
        dict(x_low=4),
        dict(x_high=5),
        dict(y_low=6),
        dict(y_high=7),
        dict(x_low=5, x_high=4),
        dict(y_low=7, y_high=6),
        dict(x_low=4, x_high=4),
        dict(y_low=7, y_high=7),
        dict(x_err="negative"),
        dict(y_err="negative"),
    ],
)
def test_refuse_ambiguous_or_detached_intervals(tmp_path, change):
    req = crosses(tmp_path)
    for dim in "xy":
        if dim + "_err" not in change and {dim + "_low", dim + "_high"} & change.keys():
            del req[dim + "_err"]
        if change.get(dim + "_err") == "negative":
            path = Path(req["source"])
            path.write_text(path.read_text().replace(",4,3,", ",-4,-3,"))
            change = {dim + "_err": req[dim + "_err"]}
    req.update(change)
    with pytest.raises(ValueError):
        figure.compile_plot(build(req))


def test_refresh_and_validate_half_widths(tmp_path):
    req = crosses(tmp_path)
    fig = build(req)
    path = Path(req["source"])
    path.write_text(path.read_text().replace(",4,3,", ",5,2,"))
    replacement = deepcopy(fig)
    view_graph.rebind(
        replacement,
        project.new(),
        dict(
            bindings={
                "source:0": dict(source=str(path), sha256=sha256(path.read_bytes()).hexdigest())
            }
        ),
        {},
        incremental=True,
    )
    [ds] = replacement["datasets"].values()
    assert ds["columns"]["x_low"]["values"] == [5, 18]
    assert ds["columns"]["y_high"]["values"] == [17, 9]
    ds["columns"]["y_low"]["values"][0] = 14
    with pytest.raises(ValueError):
        figure.compile_plot(replacement)


def joint(root, paired=False, ny=6, *, colored=False):
    if paired:
        ny = 5
    p = root / "summary.csv"
    xfile = root / "x_raw.csv"
    yfile = xfile if paired else root / "y_raw.csv"
    xs = [8, 9, 10, 11, 12]
    ys = [10, 12, 14, 16, 18, 20][:ny]
    sx = stdev(xs)
    sy = stdev(ys) / (1 if paired else ny**0.5)
    samples = ["A", "B", "C", "D", "E"] if colored else ["A"]
    p.write_text(
        "Sample,X (%),X SD (%),NX,Y (MPa),Y spread (MPa),NY,Temperature (°C),Size (mm)\n"
        + "".join(
            f"{name},{10 + i * 6},{sx:.7g},5,{sum(ys) / ny - i * 2},{sy:.7g},{ny},{100 + 10 * i},{i + 1}\n"
            for i, name in enumerate(samples)
        )
    )
    xfile.write_text(
        "Sample,Specimen,X (%),Y (MPa)\n"
        + "".join(
            f"{name},s{j},{v + 6 * i},{ys[j] - 2 * i}\n"
            for i, name in enumerate(samples)
            for j, v in enumerate(xs)
        )
    )
    if not paired:
        yfile.write_text(
            "Sample,Specimen,Y (MPa)\n"
            + "".join(
                f"{name},s{j},{v - 2 * i}\n"
                for i, name in reversed(list(enumerate(samples)))
                for j, v in enumerate(ys)
            )
        )
    summary = dict(source=str(p), sample_id=0)
    raw = dict(sample_id=0, specimen_id=1)
    binding = dict(
        x_quantity="Elongation",
        x_unit="%",
        y_quantity="Strength",
        y_unit="MPa",
        x_summary=dict(summary, mean=1, sd=2, n=3),
        x_replicates=dict(raw, source=str(xfile), value=2),
        y_summary=dict(summary, mean=4, n=6, **({"sd": 5} if paired else {"sem": 5})),
        y_replicates=dict(raw, source=str(yfile), value=3 if paired else 2),
    )
    if colored:
        binding.update(color=7, size=8)
    return dict(
        name="Fig1a",
        panel_size="120x65",
        bindings=dict(trade=binding),
        views=[dict(id="main", rule_id="ordinary_xy", bindings=["trade"], marks="point")],
    )


@pytest.mark.parametrize("paired,ny", [(True, 5), (False, 5), (False, 6)])
def test_per_axis_evidence(tmp_path, paired, ny):
    req = joint(tmp_path, paired, ny)
    doc = project.new()
    [fig], _, _ = service.assemble(doc, {}, [req])
    path = tmp_path / "paper.sciplot"
    project.save(path, doc, None)
    restored, _ = project.read(path)
    [fig] = restored["figures"]
    facts = list(manuscript_ledger.panel_facts(fig))
    assert [(f["channel"], f["n"], f["quantity"], f["error_definition"]) for f in facts] == [
        ("x", 5, "Elongation", "SD"),
        ("y", ny, "Strength", "SD" if paired else "SEM"),
    ]
    rows = list(public_data.sheet(fig).rows())
    cells = [v for row in rows for v in row]
    assert "s4" in cells and ("s5" in cells) == (ny == 6)
    for dim in "XY":
        assert all(
            any(str(v).startswith(f"{dim} {field}") for v in cells)
            for field in ("Mean", "Low", "High")
        )
    report = statistical_report.compile_summary({"Fig1a": fig}, {"Fig1a": "Fig 1a"}).decode()
    row = next(line for line in report.splitlines() if line.startswith("| Fig. 1a"))
    assert "Elongation (%)" in row and "Strength (MPa)" in row and "Mean ± SD" in row
    assert row.count("n = ") == (1 if paired else 2)
    if not paired:
        assert "Mean ± SEM" in row and "n = 5" in row and f"n = {ny}" in row
    render(fig, tmp_path)


@pytest.mark.parametrize(
    "which", ["x_mean", "x_n", "x_sd", "y_sem", "y_mean", "y_n", "id", "missing"]
)
def test_each_dimension_rechecked(tmp_path, which):
    req = joint(tmp_path)
    raw = req["bindings"]["trade"]
    if which == "id":
        p = Path(raw["y_replicates"]["source"])
        p.write_text(p.read_text().replace("s1", "s0"))
    elif which == "missing":
        del raw["x_replicates"]
    else:
        d, r = which.split("_")
        source = raw[d + "_summary"]
        p = Path(source["source"])
        head, row = p.read_text().splitlines()
        values = row.split(",")
        index = source[r]
        values[index] = str(float(values[index]) + 0.01)
        p.write_text(head + "\n" + ",".join(values) + "\n")
    with pytest.raises(ValueError):
        build(req)


def test_five_joint_bubbles_revised_and_frozen(tmp_path):
    req = joint(tmp_path, colored=True)
    fig = build(req)
    facts = list(manuscript_ledger.panel_facts(fig))
    assert len(facts) == 10 and facts[-1]["mean"] == 7
    opts = deepcopy(req["bindings"]["trade"])
    patch = {key: dict(source=cfg["source"]) for key, cfg in opts.items() if isinstance(cfg, dict)}
    revised = deepcopy(fig)
    view_graph.rebind(revised, project.new(), dict(bindings=dict(trade=patch)), {})
    assert list(manuscript_ledger.panel_facts(revised)) == facts
    svg = render(revised, tmp_path)
    assert len(svg.findall(".//{*}linearGradient")) == 1
    assert 140 in [v for row in public_data.sheet(fig).rows() for v in row]
    with pytest.raises(ValueError):
        view_graph.rebind(
            fig, project.new(), dict(bindings=dict(trade={"x_summary": patch["x_summary"]})), {}
        )


def test_joint_binding_names_both_pairs_on_error(tmp_path):
    req = joint(tmp_path)
    binding = req["bindings"]["trade"]
    for patch in ({"summary": binding["x_summary"]}, {"x_n": 3, "y_n": 6}):
        with pytest.raises(ValueError, match="Unsupported fields") as caught:
            build(dict(req, bindings={"trade": dict(binding, **patch)}))
        assert all(
            key in str(caught.value)
            for key in ("x_summary", "x_replicates", "y_summary", "y_replicates")
        )
    incomplete = {key: value for key, value in binding.items() if key != "x_summary"}
    with pytest.raises(ValueError, match="x_summary") as caught:
        build(dict(req, bindings={"trade": incomplete}))
    assert "y_summary" in str(caught.value)
    assert build(req)["statistics"]


@pytest.mark.usefixtures("study_home")
def test_joint_study_roundtrip(tmp_path):
    from openpyxl import load_workbook
    from sciplot_core.study import Study
    from sciplot_core.current.observations import trace_graph_rows
    from test_derivation import op, accept

    op(tmp_path, "init")
    req = joint(tmp_path / "prepared", colored=True)
    for slot in req["bindings"]["trade"].values():
        if isinstance(slot, dict):
            slot["source"] = Path(slot["source"]).relative_to(tmp_path).as_posix()
    accept(tmp_path, kind="create", figures=[req])
    facts = op(tmp_path, "manuscript_ledger")["quantitative_facts"]
    assert len(facts) == 10 and sorted(f["n"] for f in facts) == [5] * 5 + [6] * 5
    [fig] = Study(tmp_path).document()[0]["figures"]
    header, *rows = list(trace_graph_rows(fig))
    assert len(rows) == 55
    assert all(len(row) == len(header) and (row[7] is None) != (row[9] is None) for row in rows)
    summary = tmp_path / "prepared/summary.csv"
    summary.write_text(summary.read_text().replace("A,10,", "A,11,"))
    raw = tmp_path / "prepared/x_raw.csv"
    head, *lines = raw.read_text().splitlines()
    data = []
    for line in lines:
        cells = line.split(",")
        if cells[0] == "A":
            cells[2] = str(int(cells[2]) + 1)
        data.append(",".join(cells))
    raw.write_text("\n".join([head, *data]) + "\n")
    proposal = op(tmp_path, "rebuild")
    op(tmp_path, "accept", proposal_id=proposal["proposal_id"])
    fresh = op(tmp_path, "manuscript_ledger")["quantitative_facts"]
    assert next(f["mean"] for f in fresh if f["sample_id"] == "A" and f["channel"] == "x") == 11
    root = Path(op(tmp_path, "export")["path"])
    body = (root / "Statistical_Reporting_Summary.md").read_text()
    assert body == op(tmp_path, "statistical_summary")["markdown"]
    assert "n = 5 per group" in body and "n = 6 per group" in body
    book = load_workbook(root / "Source Data.xlsx", read_only=True)
    try:
        contents = list(book.active.values)
        assert sum(row.count("s5") for row in contents) == 5
        assert sum(row.count("s4") for row in contents) == 10
        assert any("A" in row and 11 in row and 15 in row and 100 in row for row in contents)
    finally:
        book.close()


@pytest.mark.parametrize("dim", ["x", "y"])
def test_joint_single_axis_manifest(tmp_path, dim):
    from sciplot_core.study import derivation
    from statistics import mean

    req = joint(tmp_path)
    cfg = req["bindings"]["trade"]
    second = tmp_path / "separate.csv"
    second.write_bytes(Path(cfg["y_summary"]["source"]).read_bytes())
    cfg["y_summary"]["source"] = str(second)
    fig = build(req)
    raw = Path(cfg[dim + "_replicates"]["source"])
    values = [float(row.split(",")[2]) for row in raw.read_text().splitlines()[1:]]
    data = dict(
        schema_version=1,
        quantity=cfg[dim + "_quantity"],
        unit=cfg[dim + "_unit"],
        script_id="check",
        script_sha256="a" * 64,
        raw_inputs=[dict(raw_id="raw", path="raw/test.csv", sha256="a" * 64)],
        method=dict(title="External result", formula="summary", parameters={}),
        specimens=[
            dict(sample_id="A", specimen_id=f"s{i}", value=v, included=True)
            for i, v in enumerate(values)
        ],
        summaries=[
            dict(
                sample_id="A",
                n=len(values),
                mean=mean(values),
                sd=stdev(values),
                sem=stdev(values) / (len(values) ** 0.5),
            )
        ],
    )
    table = "prepared/" + Path(cfg[dim + "_summary"]["source"]).name
    [record] = derivation.bindings(fig, table, data)
    assert record["channel"] == dim and record["error_definition"] == (
        "SD" if dim == "x" else "SEM"
    )
    data["specimens"][0]["specimen_id"] = "other"
    with pytest.raises(ValueError):
        derivation.bindings(fig, table, data)


def test_frozen_joint_evidence_integrity(tmp_path):
    fig = build(joint(tmp_path))
    owned = next(s for s in fig["sources"] if s["statistic_role"] == "y_replicates")
    fig["datasets"][owned["dataset_id"]]["columns"]["y"]["values"][0] = 999
    with pytest.raises(ValueError):
        view_graph.validate_graph(fig)


def test_unpaired_equal_n_equal_sd_is_independent(tmp_path):
    req = joint(tmp_path, paired=True)
    cfg = req["bindings"]["trade"]
    other = tmp_path / "other.csv"
    original = Path(cfg["x_replicates"]["source"])
    other.write_bytes(original.read_bytes())
    cfg["y_replicates"]["source"] = str(other)
    fig = build(req)
    audit = statistical_report.audit_panel(fig, "Fig 1a", [])
    assert len(audit.counts) == 2


def test_joint_statistical_axes_must_be_distinct(tmp_path):
    req = joint(tmp_path, paired=True)
    cfg = req["bindings"]["trade"]
    for role in ("summary", "replicates", "unit", "quantity"):
        cfg["y_" + role] = deepcopy(cfg["x_" + role])
    with pytest.raises(ValueError):
        build(req)


def test_crosses_use_a_single_physical_color_scale(tmp_path):
    fig = build(joint(tmp_path, paired=True, colored=True))
    ir = figure.compile_plot(fig)
    strokes = {node["settings"]["Line/color"] for node in drawing_plan(ir) if "error_axis" in node}
    assert len(strokes) == 1
    bubble = ir["views"][0]["bubble"]
    lo, hi = bubble["size_domain"]
    ticks = bubble["size_ticks"]
    assert len(ticks) == 3 and (ticks[-1] - ticks[0]) / (hi - lo) >= 0.7
    assert ticks[1] - ticks[0] in (1, 2, 5)


def test_isolated_center_without_explicit_point_mark(tmp_path):
    req = crosses(tmp_path)
    del req["marks"]
    p = Path(req["source"])
    p.write_text("\n".join(p.read_text().splitlines()[:2]) + "\n")
    fig = build(req)
    ir = figure.compile_plot(fig)
    [layer] = ir["views"][0]["layers"]
    assert [m["type"] for m in layer["marks"]] == ["errorbar", "point"]
    render(fig, tmp_path)


def test_guard_point_in_front_of_both_error_axes(tmp_path):
    fig = build(crosses(tmp_path))
    [layer] = fig["spec"]["views"][0]["layers"]
    layer["marks"].reverse()
    with pytest.raises(ValueError):
        figure.compile_plot(fig)


def test_different_axis_values_must_not_cancel_when_auditing_bounds(tmp_path):
    req = crosses(tmp_path, "bounds")
    fig = build(req)
    [ds] = fig["datasets"].values()
    ds["columns"]["y_high"]["values"][0] = 12
    with pytest.raises(ValueError):
        figure.compile_plot(fig)


@pytest.mark.parametrize(
    "name,table",
    [
        (
            "tradeoff_cross",
            "Elongation (%),Strength (MPa),Left (%),Right (%),Lower (MPa),Upper (MPa)\n10,80,8,15,76,85\n20,60,16,23,55,68\n30,57,27,34,50,62\n",
        ),
        (
            "quiver_field",
            "X (mm),Y (mm),dx (mm/s),dy (mm/s),Speed (mm/s)\n0,0,3,4,5\n30,15,0,5,5\n70,0,8,6,10\n",
        ),
        (
            "parametric_curves",
            "Time (s),Signal (V),Temperature (°C)\n0,1,25\n1,2,25\n2,2,25\n0,2,80\n1,3,80\n2,2.5,80\n",
        ),
        (
            "bubble_4d",
            "Elongation (%),Strength (MPa),Filler (wt%),Size (mm)\n10,80,5,1\n20,60,10,3\n30,57,20,4\n",
        ),
    ],
)
def test_live_templates_with_real_ink(tmp_path, name, table):
    import json
    from sciplot_core.study import mcp

    card = mcp.rules(dict(archetype=name))
    assert "status" not in card
    req = json.loads(card["template"])
    path = tmp_path / req["source"]
    path.parent.mkdir()
    path.write_text(table)
    req["source"] = str(path)
    svg = render(build(req), tmp_path)
    if name == "tradeoff_cross":
        assert len(svg.findall(".//*[@data-error-axis]")) == 18
    else:
        assert len(svg.findall(".//{*}linearGradient")) == 1
