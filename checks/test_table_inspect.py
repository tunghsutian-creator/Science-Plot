"""A prepared table can be diagnosed before the first proposal, even before init."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote

from openpyxl import Workbook
import pytest

from sciplot_core.study import handle, mcp


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "paper"
    (root / "prepared").mkdir(parents=True)
    return root


def inspect(root, source="prepared/a.csv", **opts):
    return handle(root, dict(op="table_inspect", source=source, **opts))


def test_read_only_finite_gaps_and_cycles(paper):
    file = paper / "prepared/a.csv"
    file.write_text(
        "Strain (%),Tensile stress (MPa),Temp (degC)\n"
        "0,1,11\n1,2,10\n2,,9\n1,NaN,8\n0,Inf,7\n1,6,6\n"
    )
    result = inspect(paper, rule_id="tensile_curve")
    assert result["sha256"] == sha256(file.read_bytes()).hexdigest()
    assert (result["total_rows"], result["row_count"]) == (7, 6)
    x, y, temp = result["columns"]
    assert x["turns"] == 2 and x["monotonicity"] == "non_monotonic" and not x["all_positive"]
    assert (y["index"], y["raw_header"], y["title"], y["unit"]) == (
        1,
        "Tensile stress (MPa)",
        "Tensile stress",
        "MPa",
    )
    assert (y["numeric_count"], y["blank_count"], y["invalid_count"]) == (3, 1, 2)
    assert y["range"] == [1, 6] and y["monotonicity"] == "non_monotonic"
    assert y["examples"] == [
        dict(row=3, value=""),
        dict(row=4, value="NaN"),
        dict(row=5, value="Inf"),
    ]
    assert temp["monotonicity"] == "strictly_decreasing" and temp["canonical_unit"] == "°C"
    assert result["mapping"] == {} and result["diagnostics"][0]["code"] == "incomplete_column"
    assert not (paper / ".sciplot").exists()


def test_workbook_inventory_and_contracts(paper, monkeypatch):
    book = Workbook()
    page = book.active
    page.title = "wrong"
    page.append(["Strain (%)", "Stress (s)"])
    page.append([0, 5])
    page = book.create_sheet("measured")
    for row in [["Stress", "Strain"], ["MPa", "%"], ["A", "A"], [1, 0], [3, 2]]:
        page.append(row)
    file = paper / "prepared/a.xlsx"
    book.save(file)
    from sciplot_core.current import tables

    reads = []
    read_scoped = tables.read_scoped

    def count(root, path, **kw):
        if path == file:
            reads.append(path)
        return read_scoped(root, path, **kw)

    monkeypatch.setattr(tables, "read_scoped", count)
    listing = inspect(paper, "prepared/a.xlsx")
    assert listing["sheets"] == ["wrong", "measured"] and listing["selection_required"]
    assert not listing["binding_ready"] and listing["missing_roles"] == ["sheet"]
    assert listing["sheet_rows"] == {"wrong": 2, "measured": 5}
    assert reads == [file]
    bad = inspect(paper, "prepared/a.xlsx", sheet="wrong", rule_id="tensile_curve")
    assert bad["mapping"] == {}
    issue = bad["diagnostics"][0]
    assert (issue["code"], issue["axis"], issue["index"]) == ("unit_conflict", "y", 1)
    assert "MPa" in issue["message"] and "s" in issue["message"]
    ok = inspect(
        paper,
        "prepared/a.xlsx",
        sheet="measured",
        rule_id="tensile_curve",
        unit_row=1,
        sample_row=2,
    )
    assert reads == [file] * 3 and ok["sha256"] == listing["sha256"]
    assert ok["mapping"] == {"x": 1, "y": 0} and not ok["diagnostics"]
    assert ok["row_count"] == 2 and ok["columns"][0]["sample"] == "A"
    assert ok["columns"][0]["all_positive"] and ok["columns"][0]["unit"] == "MPa"
    assert ok["binding"]["figures"][0]["sheet"] == "measured"
    check_binding(paper, ok)


@pytest.mark.parametrize(
    "head,first,code",
    [
        ("Strain (%),Temperature (°C)", "1,2", "quantity_conflict"),
        ("Strain (%),Stress (MPa),Stress (MPa)", "1,2,3", "ambiguous_column"),
        ("Strain (%),Stress (MPa)", "%,s\n1,2", "unit_conflict"),
    ],
)
def test_reject_guessing(paper, head, first, code):
    (paper / "prepared/a.csv").write_text(f"{head}\n{first}\n")
    result = inspect(paper, rule_id="tensile_curve")
    assert not result["mapping"]
    assert any(d["code"] == code and d["axis"] == "y" for d in result["diagnostics"])


def test_grid_and_zero_based_rows(paper):
    (paper / "prepared/a.csv").write_text("z,x,y\n2,1,3\n4,2,3\n")
    report = inspect(paper, rule_id="heatmap")
    assert report["mapping"] == {"x": 1, "y": 2, "z": 0}
    assert report["columns"][2]["monotonicity"] == "non_monotonic"
    assert report["columns"][2]["turns"] == 0
    for fields in [
        dict(unit_row=2),
        dict(sample_row=2),
        dict(sheet="main"),
        dict(rule_id="not_a_rule"),
    ]:
        with pytest.raises(ValueError):
            inspect(paper, **fields)


def test_mcp_read_only_no_qt_no_recent(paper):
    (paper / "prepared/a.csv").write_text("Strain (%),Stress (MPa)\n0,1\n2,3\n")
    spec = next(t for t in mcp.TOOLS if t["name"] == "sciplot_table_inspect")
    assert spec["annotations"]["readOnlyHint"]
    args = dict(source="prepared/a.csv", rule_id="tensile_curve")
    code = """
import json,sys
from sciplot_core.study import mcp
def run(**kwargs):
    return mcp.call(None,None,dict(name="sciplot_table_inspect",arguments=kwargs))
args = json.loads(sys.argv[2])
assert run(**args)["isError"]
assert run(paper="missing",**args)["isError"]
answer=run(paper=sys.argv[1],**args)
assert not answer['isError'],answer
assert not any(n.startswith(('PyQt','PySide','veusz.')) for n in sys.modules)
print(json.dumps(answer["structuredContent"]))
"""

    def state():
        return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in paper.parent.rglob("*")}

    before = state()
    out = subprocess.check_output(
        [sys.executable, "-B", "-c", code, str(paper), json.dumps(args)], env=os.environ
    )
    assert json.loads(out)["mapping"] == {"x": 0, "y": 1}
    assert before == state()


def test_stay_in_explicit_study(paper):
    (paper / "file.csv").write_text("x,y\n1,2\n")
    (paper / "prepared/link.csv").symlink_to(paper / "file.csv")
    (paper / "prepared/a.csv").write_text("x,y\n1,2\n")
    assert inspect(paper, "file.csv")["source"] == "file.csv"
    for source in [
        "prepared/link.csv",
        "prepared/../file.csv",
        str(paper / "prepared/a.csv"),
    ]:
        with pytest.raises(ValueError):
            inspect(paper, source)


def test_preflight_diagnoses_ragged_rows_without_relaxing_binding(paper):
    from sciplot_core.current.tables import snapshot

    path = paper / "prepared/a.csv"
    path.write_text("  x (s) ,y (V)\n1,2\n2\n3,4,extra\n")
    info = inspect(paper, rule_id="ordinary_xy")
    assert not info["mapping"]
    issue = info["diagnostics"][0]
    assert issue["code"] == "row_width_mismatch" and issue["rows"] == [2, 3]
    assert info["columns"][1]["blank_count"] == 1
    assert info["columns"][0]["raw_header"] == "  x (s) "
    assert info["columns"][0]["title"] == "x"
    with pytest.raises(ValueError, match="rectangular"):
        snapshot(path, None, {})


def test_log_axes_and_ambiguous_rule(paper):
    path = paper / "prepared/a.csv"
    path.write_text("ω (rad/s),G′ (Pa)\n0,2\n1,3\n2,4\n")
    result = inspect(paper, rule_id="rheology_frequency_sweep")
    assert not result["mapping"] and result["diagnostics"][0]["code"] == "log_nonpositive"
    path.write_text("Time (s),Temperature (°C)\n1,2\n2,3\n")
    result = inspect(paper, rule_id="tensile_curve")
    assert not result["mapping"] and {d["code"] for d in result["diagnostics"]} == {
        "quantity_conflict"
    }
    path.write_text("a,a\n1,2\n2,3\n")
    result = inspect(paper, rule_id="ordinary_xy")
    assert not result["mapping"] and result["diagnostics"][0]["code"] == "ambiguous_column"


def test_same_preflight_through_cli_and_mcp_stdio(paper):
    (paper / "prepared/a.csv").write_text("Strain (%),Stress (MPa)\n0,0\n1,3\n")
    cli = os.environ.get(
        "SCIPLOT_TEST_COMMAND", Path(__file__).parents[1] / "skill/scripts/sciplot"
    )
    args = dict(source="prepared/a.csv", rule_id="tensile_curve")
    payload = json.dumps(dict(op="table_inspect", **args))
    via_cli = json.loads(
        subprocess.check_output([cli, "study", paper, "--request", payload, "--json"])
    )
    msg = dict(
        id=7,
        jsonrpc="2.0",
        method="tools/call",
        params=dict(name="sciplot_table_inspect", arguments=args),
    )
    raw = subprocess.check_output([cli, "mcp", paper], input=(json.dumps(msg) + "\n").encode())
    via_mcp = json.loads(raw)["result"]["structuredContent"]
    assert via_mcp["mapping"] == dict(x=0, y=1) and all(via_cli[k] == v for k, v in via_mcp.items())
    assert sorted(p.name for p in paper.iterdir()) == ["prepared"]
    assert not (Path.home() / ".sciplot").exists()


def check_binding(paper, result):
    assert result["binding_ready"], result
    assert not result.get("missing_roles") and not result.get("unresolved_units")
    assert not (paper / ".sciplot").exists()
    handle(paper, dict(op="init"))
    reply = handle(paper, dict(op="study_preflight", **result["binding"]))
    assert reply["status"] == "ready", reply
    assert not reply.get("unresolved_units")
    assert not (paper / "Paper.sciplot").exists()


def test_wide_binding_reuses_the_selected_pair_and_explicit_scales(paper):
    path = paper / "prepared/a.csv"
    path.write_text("Stress,Strain,Stress\nMPa,%,MPa\nB,A,A\n1,1,4\n2,2,6\n")
    args = dict(rule_id="tensile_curve", sample_row=2, x_scale="log")
    report = inspect(paper, **args)
    assert not report["binding_ready"] and "y" in report["missing_roles"]
    assert report["diagnostics"][0]["candidates"] == [0, 2]
    assert "y" not in report["binding"]["figures"][0]
    mismatch = inspect(paper, y=0, **args)
    assert not mismatch["binding_ready"] and "sample" in mismatch["binding_hint"]
    selected = inspect(paper, y=2, **args)
    [spec] = selected["binding"]["figures"]
    assert spec == dict(source="prepared/a.csv", x=1, y=2, unit_row=1, **args)
    check_binding(paper, selected)


@pytest.mark.parametrize(
    "csv,options,missing,units",
    [
        ("Time (s),Output (V)\n1,4\n2,8", {}, ["x", "y"], []),
        ("X,Mass\n1,2\n2,3", {}, [], [0, 1]),
        ("X,Temperature\n1,2\n2,3", dict(x_unit_unreported=True), [], [0, 1]),
        ("X (s),Y (N),Specimen\n1,4,A\n2,8,B", dict(group_by="Specimen"), ["sample_id"], []),
        ("X (s),Y (N),Sample\n1,4,A\n2,8,", {}, ["sample_id"], []),
        ("X (s),Y (N)\n1,4", {}, [], []),
    ],
)
def test_trial_mapping_alone_is_not_confirmation(paper, csv, options, missing, units):
    (paper / "prepared/a.csv").write_text(csv + "\n")
    report = inspect(paper, rule_id="ordinary_xy", **options)
    assert not report["binding_ready"]
    assert set(missing) <= set(report.get("missing_roles", []))
    assert report.get("unresolved_units", []) == units
    [fig] = report["binding"]["figures"]
    assert not set(missing) & fig.keys()
    assert not {"x_unit", "y_unit", "sample_id", "group_by"} & fig.keys()
    assert report.get("binding_hint") or missing or units


def test_long_binding_preserves_sample_rows_without_inventing_ids(paper):
    path = paper / "prepared/a.csv"
    path.write_text("Sample,Force (N),Time (s)\nB,4,1\nA,5,1\nB,5,2\nA,7,2\n")
    report = inspect(paper, rule_id="ordinary_xy", x=2, y=1)
    body = report["binding"]
    [fig] = body["figures"]
    assert fig == dict(rule_id="ordinary_xy", x=2, y=1, table=fig["table"])
    assert body["paper_config"]["tables"][fig["table"]] == dict(
        layout="records", source="prepared/a.csv"
    )
    check_binding(paper, report)
    other = paper / "prepared/b.csv"
    other.write_text(path.read_text().replace("A,7,2", "A,8,2"))
    second = inspect(paper, "prepared/b.csv", rule_id="ordinary_xy", x=2, y=1)
    assert second["binding_ready"]
    second = second["binding"]
    assert fig["table"] != second["figures"][0]["table"]
    body["paper_config"]["tables"].update(second["paper_config"]["tables"])
    body["figures"].extend(second["figures"])
    fig["name"], body["figures"][1]["name"] = "Fig1a", "Fig1b"
    combined = handle(paper, dict(op="study_preflight", **body))
    assert combined["status"] == "ready", combined


def test_merged_bindings_keep_workbook_and_literal_hash_csv_separate(paper):
    book = Workbook()
    page = book.active
    page.title = "B.csv"
    page.append(["Sample", "Time (s)", "Force (N)"])
    for row in [("A", 1, 4), ("B", 1, 5), ("A", 2, 6), ("B", 2, 7)]:
        page.append(row)
    book.save(paper / "prepared/A.xlsx")
    (paper / "prepared/A.xlsx#B.csv").write_text(
        "Sample,Time (s),Force (N)\nA,1,14\nB,1,15\nA,2,16\nB,2,17\n"
    )
    sources = [("prepared/A.xlsx", "B.csv"), ("prepared/A.xlsx#B.csv", None)]
    tables, figures = {}, []
    for source, sheet in sources:
        options = {"sheet": sheet} if sheet is not None else {}
        result = inspect(paper, source, rule_id="ordinary_xy", x=1, y=2, **options)
        assert result["binding_ready"]
        body = result["binding"]
        tables.update(body["paper_config"]["tables"])
        figures.append(dict(body["figures"][0], name=f"Fig{len(figures) + 1}"))
    handle(paper, dict(op="init"))
    request = dict(kind="create", figures=figures, paper_config=dict(tables=tables))
    assert handle(paper, dict(op="study_preflight", **request))["status"] == "ready"
    bound = [tables[f["table"]] for f in figures]
    assert [(t["source"], t.get("sheet")) for t in bound] == sources
    assert figures[0]["table"] == "A.xlsx#B.csv"


def test_generated_table_ids_round_trip_paths_and_tabs(paper):
    book = Workbook()
    book.remove(book.active)
    rows = "Sample,Time (s),Force (N)\nA,1,4\nA,2,5\nB,1,6\nB,2,7\n"
    for name in ("测量 1", "B#C", "B%23C", "B%25C", "B "):
        page = book.create_sheet(name)
        for row in rows.splitlines():
            page.append(row.split(","))
    prepared = paper / "prepared"
    book.save(prepared / "A.xlsx")
    identities = set()
    for folder in ("first", "second", "A#B", "A%23B", " A"):
        (prepared / folder).mkdir()
        for file in ("data.csv", "data#1.csv", "data%231.csv", "data%251.csv"):
            path = prepared / folder / file
            path.write_text(rows)
            identities.add((f"{folder}/{file}", None))
        (prepared / folder / "A.xlsx").write_bytes((prepared / "A.xlsx").read_bytes())
        identities.update((f"{folder}/A.xlsx", name) for name in book.sheetnames)
    keys = set()
    for path, sheet in sorted(identities):
        options = {"sheet": sheet} if sheet is not None else {}
        result = inspect(paper, f"prepared/{path}", rule_id="ordinary_xy", x=1, y=2, **options)
        assert result["binding_ready"]
        key = result["binding"]["figures"][0]["table"]
        assert key == key.strip() and key not in keys
        keys.add(key)
        file, separator, tab = key.partition("#")
        assert "#" not in tab
        assert (unquote(file), unquote(tab) if separator else None) == (path, sheet)
    assert {"first/data.csv", "second/A.xlsx#测量 1"} <= keys


@pytest.mark.parametrize(
    "csv,key",
    [
        ("Sample,Specimen,Value (MPa)\nA,1,3\nA,2,5\nB,1,4\nB,2,6", "replicates"),
        ("Sample,Mean (MPa),SD (MPa),n\nA,4,1,2\nB,5,1,2", "summary"),
    ],
)
def test_statistics_stay_explicit_and_reuse_existing_selectors(paper, csv, key):
    (paper / "prepared/a.csv").write_text(csv + "\n")
    report = inspect(paper)
    assert not report["binding_ready"] and "quantity" in report["missing_roles"]
    assert "categorical" in report["applicable_rules"]
    [spec] = report["binding"]["figures"]
    assert set(spec) == {key} and spec[key]["source"] == "prepared/a.csv"
    handle(paper, dict(op="init"))
    spec["quantity"] = "Strength"
    assert handle(paper, dict(op="study_preflight", **report["binding"]))["status"] == "ready"


def test_rule_hints_do_not_choose_the_experiment(paper):
    (paper / "prepared/a.csv").write_text("ω (rad/s),G′ (Pa)\n1,1\n2,3\n")
    report = inspect(paper)
    assert "rheology_frequency_sweep" in report["applicable_rules"]
    assert "rule_id" in report["missing_roles"] and not report["binding_ready"]
    assert not report["mapping"] and "rule_id" not in report["binding"]["figures"][0]


@pytest.mark.parametrize(
    "name,csv,fields",
    [
        (
            "matrix_plot",
            "Col,Row,Estimate (1)\nA,A,1\nB,A,0\nA,B,0\nB,B,1",
            dict(row_var=1, col_var=0, value=2),
        ),
        ("scatter_3d", "Y (N),Z (V),X (s)\n2,3,1\n3,4,2\n5,8,3", dict(x=2, y=0, z=1)),
        (
            "energy_pathway",
            "Step,StateKind,Energy (eV)\nP,state,1\nQ,state,2",
            dict(x=0, kind_column=1, y=2),
        ),
        (
            "alluvial_flow",
            "value (g),source_node,target_node\n3,A,B\n3,B,C",
            dict(source_node=1, target_node=2, value=0),
        ),
    ],
)
def test_specialist_fields_belong_in_the_figure(paper, name, csv, fields):
    (paper / "prepared/a.csv").write_text(csv + "\n")
    discovery = inspect(paper)
    assert name in discovery["applicable_rules"]
    assert not discovery["binding_ready"] and "rule_id" in discovery["missing_roles"]
    if name != "scatter_3d":
        assert not {"x", "y"} & set(discovery["missing_roles"])
    report = inspect(paper, rule_id=name)
    assert report["mapping"] == {}
    [spec] = report["binding"]["figures"]
    assert spec == dict(source="prepared/a.csv", rule_id=name, **fields)
    with pytest.raises(ValueError) as exc:
        inspect(paper, rule_id=name, x=0, y=1)
    message = str(exc.value)
    if name == "scatter_3d":
        assert "x/y/z together" in message
        mapped = inspect(paper, rule_id=name, **fields)
        assert mapped["mapping"] == fields
        check_binding(paper, mapped)
        return
    assert name in message and "figures" in message and all(k in message for k in fields)
    failed = mcp.call(
        paper,
        None,
        dict(
            name="sciplot_table_inspect", arguments=dict(source="prepared/a.csv", rule_id=name, z=2)
        ),
    )
    assert failed["isError"] and failed["structuredContent"]["reason_code"] == "invalid_request"
    assert failed["structuredContent"]["message"] == message
    assert all(k in message for k in ("source", "rule_id", "omit x/y/z", "figures[]"))
    assert "\n" not in message
    check_binding(paper, report)


def test_no_positional_xyz_guess_or_partial_flow(paper):
    path = paper / "prepared/a.csv"
    path.write_text("Force (N),Time (s),Temperature (K)\n1,2,3\n4,5,6\n")
    result = inspect(paper, rule_id="surface_3d")
    assert not result["binding_ready"] and set("xyz") <= set(result["missing_roles"])
    assert not set("xyz") & result["binding"]["figures"][0].keys()
    path.write_text("source_node,target_node,value (g)\nA,B,1\nB,A,1\n")
    flow = inspect(paper, rule_id="alluvial_flow")
    assert not flow["binding_ready"] and flow["binding_hint"]
    path.write_text("sample,amount\nA,1\nB,2\n")
    missing = inspect(paper, rule_id="alluvial_flow")
    assert set(missing["missing_roles"]) >= {"source_node", "target_node", "value"}


def test_specialist_input_error_reaches_mcp_before_lookup(paper):
    with pytest.raises(ValueError) as exc:
        mcp.validated(
            "sciplot_table_inspect",
            dict(paper=str(paper), rule_id="matrix_plot", row_var=0, col_var=1),
        )
    message = str(exc.value)
    for key in ("source", "figures", "row_var", "col_var", "value"):
        assert key in message


def test_declaring_a_scale_preserves_the_source_unit_review(paper):
    (paper / "prepared/a.csv").write_text("X,Y\n1,4\n2,8\n")
    report = inspect(paper, x=0, y=1, x_unit="s", y_unit="V", y_direction="descending")
    assert not report["binding_ready"] and report["unresolved_units"] == [0, 1]
    [spec] = report["binding"]["figures"]
    assert (spec["x_unit"], spec["y_unit"], spec["y_direction"]) == ("s", "V", "descending")


def test_records_never_collapse_into_a_single_spatial_series(paper):
    path = paper / "prepared/a.csv"
    path.write_text("Sample,X (s),Y (N),Z (V)\nA,1,2,3\nB,2,3,4\n")
    report = inspect(paper, rule_id="scatter_3d")
    assert not report["binding_ready"] and "sample_id" in report["missing_roles"]
    path.write_text("sample,X (s),Y (N),Z (V)\nA,1,2,3\nB,2,3,4\n")
    report = inspect(paper, rule_id="scatter_3d")
    assert not report["binding_ready"] and "sample_id" in report["missing_roles"]
    path.write_text("Sample,Value (MPa)\nA,4\nA,5\n")
    report = inspect(paper)
    assert not report["binding_ready"] and "replicates" not in report["binding"]["figures"][0]
    category = inspect(paper, rule_id="categorical")
    assert not category["binding_ready"]
    assert "replicates" not in category.get("missing_roles", [])
    assert "Sample" in category["binding_hint"] and "Value" in category["binding_hint"]


@pytest.mark.parametrize("rule", ["heatmap", "slope_map"])
def test_grid_records_bind_the_sample_dimension(paper, rule):
    (paper / "prepared/a.csv").write_text(
        "Sample,Thickness position (mm),S (decades/mm)\nA,0,1\nB,0,2\nA,1,4\nB,1,3\n"
    )
    report = inspect(paper, rule_id=rule, x=1, y=0, z=2)
    assert report["mapping"] == dict(x=1, y=0, z=2)
    check_binding(paper, report)


def test_matrix_variants_and_parallel_axes_need_the_authors_choices(paper):
    path = paper / "prepared/a.csv"
    path.write_text("ID,A,B\nA,1,0\nB,0,1\n")
    matrix = inspect(paper, rule_id="matrix_plot")
    assert not matrix["binding_ready"] and matrix["missing_roles"] == ["value_label"]
    assert "value_label" in matrix["binding_hint"]
    path.write_text("Y/X,1,2\n5,7,9\n6,8,10\n")
    surface = inspect(paper, rule_id="surface_3d")
    assert not surface["binding_ready"] and "matrix" in surface["binding_hint"]
    path.write_text("Sample,Time (s),Power,Mass (g),Force (N)\nA,1,2,3,4\nB,5,6,7,8\n")
    parallel = inspect(paper, rule_id="parallel_coordinates")
    assert not parallel["binding_ready"] and parallel["missing_roles"] == ["axes"]
    assert parallel["unresolved_units"] == [2]
    assert "axes" not in parallel["binding"]["figures"][0]


def test_only_confirmed_binding_reaches_compact_text(paper):
    path = paper / "prepared/a.csv"
    path.write_text("X (s),Y (V)\n1,4\n2,8\n")
    args = dict(paper=str(paper), rule_id="ordinary_xy", source="prepared/a.csv")

    def call():
        result = mcp.call(None, None, dict(name="sciplot_table_inspect", arguments=args))
        return result["structuredContent"], json.loads(result["content"][0]["text"])

    report, text = call()
    assert text["binding_ready"] and text["binding"] == report["binding"]
    path.write_text("X (s),Y\n1,4\n2,8\n")
    report, text = call()
    assert text["unresolved_units"] == [1] and text["binding_ready"] is False
    assert "binding" not in text and not report["binding_ready"]


def test_correct_both_misplaced_fields_and_missing_selectors(paper):
    (paper / "prepared/a.csv").write_text("X (s),Y (V)\n1,4\n2,8\n")
    with pytest.raises(ValueError) as exc:
        inspect(paper, x="time", y="signal")
    assert "time" in str(exc.value) and "signal" in str(exc.value)
    report = inspect(paper, rule_id="ordinary_xy")
    for op in ("study_preflight", "study_propose"):
        with pytest.raises(ValueError) as wrong:
            handle(paper, dict(op=op, binding=report["binding"]))
        assert all(k in str(wrong.value) for k in ("binding", "kind", "figures"))
    assert not (paper / ".sciplot").exists()


def test_no_automatic_statistics_or_unbound_condition(paper):
    path = paper / "prepared/a.csv"
    path.write_text("Condition,X (s),Y (V)\nWet,1,2\nDry,2,3\n")
    report = inspect(paper, rule_id="ordinary_xy")
    assert not report["binding_ready"] and "condition" in report["missing_roles"]
    path.write_text("Sample,Mean (N),SD (N),SEM (N)\nA,1,2,3\nB,2,3,4\n")
    report = inspect(paper)
    assert not report["binding_ready"] and "summary" in report["missing_roles"]
    assert report["binding"]["figures"] == [{"source": "prepared/a.csv"}]
    path.write_text("Sample,Specimen,Value (N),Mean (N)\nA,1,4,3\nA,2,2,3\n")
    report = inspect(paper)
    assert not report["binding_ready"]
    assert report["binding"]["figures"] == [{"source": "prepared/a.csv"}]
    assert "summary" in report["binding_hint"] and "replicates" in report["binding_hint"]
    path.write_text("Sample,Group,Value (N)\nA,Gold,1\nB,Silver,2\n")
    report = inspect(paper, rule_id="categorical", x=1, y=2)
    assert not report["binding_ready"] and "sample_id" in report["missing_roles"]


def test_specialist_does_not_ignore_an_explicit_axis_choice(paper):
    (paper / "prepared/a.csv").write_text("Step,Energy (eV)\nP,1\nQ,2\n")
    report = inspect(paper, rule_id="energy_pathway", y_scale="log")
    assert not report["binding_ready"]
    assert "linear" in report["binding_hint"]
