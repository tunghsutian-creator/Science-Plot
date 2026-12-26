"""A prepared table can be diagnosed before the first proposal, even before init."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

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
    reads = []
    read_bytes = Path.read_bytes

    def count(self):
        if self == file:
            reads.append(self)
        return read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", count)
    listing = inspect(paper, "prepared/a.xlsx")
    assert listing["sheets"] == ["wrong", "measured"] and listing["selection_required"]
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


def test_stay_in_prepared(paper):
    (paper / "file.csv").write_text("x,y\n1,2\n")
    (paper / "prepared/link.csv").symlink_to(paper / "file.csv")
    (paper / "prepared/a.csv").write_text("x,y\n1,2\n")
    for source in [
        "prepared/link.csv",
        "prepared/../file.csv",
        "file.csv",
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
