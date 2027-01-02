"""Public data are measurements with published names. Only the trace holds lineage."""

from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

from sciplot_core.current import public_data, workbook
from sciplot_core.current.publication import Panel
from sciplot_core.study import source_data
from test_view_graph import make, synthetic


def test_inset_and_raw_trace_round_trip(tmp_path):
    req = synthetic(tmp_path)["hidden"]
    req["bindings"]["a"]["specimen_id"] = "E0_21"
    raw = tmp_path / "raw.csv"
    raw.write_text(raw.read_text().replace("A1", "E0_21"))
    req["samples"]["A"]["legend_label"] = "unmodified"
    doc, fig = make(req)
    name = fig["name"]
    mapping = {name: "Fig 1a"}
    panels = {name: Panel.capture(doc, "test", fig)}
    plan = public_data.scope(panels)
    file = tmp_path / public_data.PUBLIC
    buf = BytesIO()
    layouts = source_data.sheets({name: fig}, mapping)
    source_data.write(buf, layouts)
    assert public_data.write(tmp_path, panels, plan) == {}
    assert file.read_bytes() == buf.getvalue()
    assert (
        workbook.check(doc, file, [dict(panel=name, sheet="Fig 1a", start="A1", layout="public")])[
            "checked_blocks"
        ]
        == 1
    )
    assert public_data.verify(tmp_path, panels, plan, {})["checked_numbers"] == 34
    with ZipFile(file) as archive:
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in archive.infolist())
        xml = archive.read("xl/worksheets/sheet1.xml")
        for val in (
            "Binding",
            "Specimen",
            "Quantity",
            "X unit",
            "Y unit",
            "Z unit",
            "E0_21",
            "Category",
            "Alpha",
            "<f>",
            "hyperlink",
        ):
            assert val.encode() not in xml
    ws = load_workbook(file).active
    assert ws.freeze_panes == "A4"
    assert set(map(str, ws.merged_cells.ranges)) == {"A1:D1", "F1:G1", "A2:B2", "C2:D2", "F2:G2"}
    assert ws["A2"].value == ws["F3"].value == "unmodified"
    assert all(c.value is None for c in ws["E"])
    assert [c.value for c in ws["F"][3:]] == [3, 4, 5, None, None, None, None]
    trace = tmp_path / "trace.xlsx"
    workbook.write_book(trace, panels)
    assert workbook.verify_book(trace, panels)["checked_values"] > 0
    private = load_workbook(trace)
    assert private["Trace"]["R2"].value == "a"
    assert private["Trace"]["S2"].value == "E0_21"
    assert private["Trace"]["T2"].value == "2-8"
    assert private["Fig1a"]["A2"].value == "Binding"
    signature = source_data.signature(layouts)
    updated = deepcopy(fig)
    updated["sample_contract"]["A"]["color"] = "#111111"
    assert source_data.signature(source_data.sheets({name: updated}, mapping)) == signature
    updated["sample_contract"]["A"]["legend_label"] = "Changed"
    assert source_data.signature(source_data.sheets({name: updated}, mapping)) != signature


def test_no_shifted_dsc_data_or_guessed_sign(tmp_path):
    data = tmp_path / "dsc.csv"
    data.write_text(
        "Temperature (°C),Offset heat flow (W/g),Heat flow (W/g)\n120,4,1\n130,3,2\n140,6,-1\n"
    )
    request = dict(
        name="Fig2d",
        rule_id="dsc_offset_curve",
        source=str(data),
        x=0,
        y=1,
        label="Control",
        endotherm="up",
    )
    _, ambiguous = make(request)
    with pytest.raises(ValueError, match="raw_y"):
        list(source_data.rows(ambiguous))
    _, fig = make(dict(request, raw_y=2))
    assert list(source_data.rows(fig)) == [
        ["Control", None],
        ["Temperature (°C)", "Heat flow (W g⁻¹)"],
        [120, 1],
        [130, 2],
        [140, -1],
    ]
    assert fig["datasets"]["source:0"]["columns"]["y"]["values"] == [4, 3, 6]
    data.write_text(data.read_text().replace("140,6,-1", "140,6,-2"))
    with pytest.raises(ValueError, match="sign and offset"):
        make(dict(request, raw_y=2))
    data.write_text(data.read_text().replace("Heat flow (W/g)", "Heat flow (mW/g)"))
    with pytest.raises(ValueError, match="matching units"):
        make(dict(request, raw_y=2))


def test_interleaved_flagged_points_and_raw_bounds(tmp_path):
    from test_scientific_modules import make as linked

    data = "Sample,Condition,ω (rad/s),tan δ (1)\nA,,2,.2\nA,gray,1,.5\nA,,4,.1\nB,,1,.4\nB,,2,.3\n"
    styles = dict(
        A=dict(label="Control", marker="circle", color="#113355", conditions={"gray": "#999999"}),
        B=dict(label="Treated", marker="square", color="#319E75"),
    )
    groups = [
        dict(table="q", samples=["A", "B"]),
        dict(table="q", samples=["A"], condition="gray", series_role="masked"),
    ]
    spec = dict(name="Fig2a", rule_id="rheology_frequency_sweep", groups=groups, x="omega", y="tan")
    _, (fig,) = linked(tmp_path, {"q": data}, [spec], styles)
    rows = list(source_data.rows(fig))
    assert rows[0] == ["Control", None, "Treated", None]
    assert rows[2:] == [[2, 0.2, 1, 0.4], [1, 0.5, 2, 0.3], [4, 0.1, None, None]]
    raw = tmp_path / "observations.csv"
    raw.write_text(
        "Strain (%),Tensile stress (MPa),Low,High,Base\n0,2,1,4,0\n1,5,3,7,0\n2,8,6,11,0\n"
    )
    _, fig = make(
        dict(
            name="Fig1a",
            source=str(raw),
            rule_id="tensile_curve",
            x=0,
            series=[
                dict(label="=Control", y=1, low=2, high=3),
                dict(label="Background", y=4, series_role="baseline"),
            ],
        )
    )
    sheet = public_data.sheet(fig)
    assert sheet.headers[0] == ["=Control", None, None, None]
    assert list(sheet.rows())[2:] == [[0, 2, 1, 4], [1, 5, 3, 7], [2, 8, 6, 11]]
    buf = BytesIO()
    workbook.write(buf, {"Fig 1a": sheet})
    assert workbook.verify(buf, {"Fig 1a": sheet}) == 12
    cell = load_workbook(buf).active["A1"]
    assert cell.value == "=Control" and cell.data_type == "s"


@pytest.mark.parametrize("linked", [False, True])
def test_rebuild_preserves_raw_scan_when_display_is_identical(tmp_path, study_home, linked):
    from sciplot_core.study import handle

    def run(op, **kwargs):
        return handle(tmp_path, dict(op=op, **kwargs))

    run("init")
    source = tmp_path / "prepared/scan.csv"

    def scan(q):
        source.write_text(
            "Sample,Temperature (°C),Offset heat flow (W/g),Heat flow (W/g)\n"
            + "".join(f"A,{t},{y},{q - y}\n" for t, y in [(120, 4), (130, 3), (140, 6)])
        )

    scan(5)
    panel = dict(name="Fig1a", rule_id="dsc_offset_curve", endotherm="up", panel_size="120x55")
    options = {}
    if linked:
        panel.update(table="scan")
        options["paper"] = dict(
            samples={"A": dict(color="#335588", marker="circle")},
            tables={"scan": dict(source="prepared/scan.csv", samples=["A"], layout="records")},
        )
    else:
        panel.update(x=1, y=2, raw_y=3, label="Control", source="prepared/scan.csv")
    proposal = run("propose", kind="create", figures=[panel], **options)
    run("accept", proposal_id=proposal["proposal_id"])
    run("export", formats=["pdf"])

    def raw():
        ws = load_workbook(tmp_path / "exports/submission/Source Data.xlsx").active
        return [r[1] for r in list(ws.values)[2:]]

    assert raw() == [1, 2, -1]
    scan(7)
    proposal = run("rebuild")
    assert proposal["status"] == "pending" and raw() == [1, 2, -1]
    run("accept", proposal_id=proposal["proposal_id"])
    assert raw() == [3, 4, 1]
    assert run("rebuild")["status"] == "current"


def test_distinct_specimens_with_identical_measurements(tmp_path):
    req = synthetic(tmp_path)["column"]
    req["bindings"]["b"].update(y=1)
    _, fig = make(req)
    rows = list(source_data.rows(fig))
    assert rows[0] == ["Control", None, "Treated", None]
    assert rows[2] == [0, 62, 0, 62]
    assert all(a == b and c == d for a, c, b, d in rows[2:])


@pytest.mark.parametrize(
    "name",
    [
        "Binding",
        "Specimen",
        "Quantity",
        "X unit",
        "Y unit",
        "Z unit",
        "binding_id",
        "sample_id",
        "specimen_id",
    ],
)
def test_reserved_headings_never_escape(name):
    with pytest.raises(ValueError, match="public legend"):
        workbook.Sheet([workbook.Block("Main", [("Control", [(name, [1, 2])])])])


@pytest.mark.parametrize("case", ["ternary", "field", "interval"])
@pytest.mark.parametrize("banner", [None, "Mechanical properties"])
def test_data_start_is_sheet_wide_for_all_channel_counts(tmp_path, case, banner):
    from test_coordinate_views import coordinate, field

    if case == "field":
        request = field(tmp_path)
        # The measured grid has X, Y and Z. Its two margins each have two channels.
        groups = ["A{r}:C{r}", "E{r}:F{r}", "H{r}:I{r}"]
        gaps = [4, 7]
    elif case == "ternary":
        request = coordinate(tmp_path, case)
        groups = ["A{r}:C{r}", "D{r}:F{r}", "H{r}:I{r}"]
        gaps = [7]
    else:
        request = synthetic(tmp_path)["hidden"]
        path = tmp_path / "curve.csv"
        rows = [r.split(",") for r in path.read_text().splitlines()[1:]]
        path.write_text(
            "Time (s),Signal (V),Other (V),Low,High\n"
            + "".join(f"{x},{y},{other},{int(y) - 1},{int(y) + 2}\n" for x, y, other in rows)
        )
        request["bindings"]["a"].update(low=3, high=4)
        groups = ["A{r}:D{r}", "E{r}:F{r}", "H{r}:I{r}"]
        gaps = [7]
    _, fig = make(request)
    # Export must require no reads of the original experiment.
    for csv in tmp_path.glob("*.csv"):
        csv.unlink()
    sheet = public_data.sheet(fig, title=banner)
    buf = BytesIO()
    workbook.write(buf, {"Fig 1a": sheet})
    workbook.verify(buf, {"Fig 1a": sheet})
    ws = load_workbook(buf).active
    first = 4 if banner is None else 5
    assert ws.freeze_panes == f"A{first}"
    assert ws.sheet_view.showGridLines
    assert ws.max_column == 9
    assert [
        i for i, col in enumerate(ws.columns, 1) if all(c.value is None for c in col[first - 1 :])
    ] == gaps
    assert {g.format(r=first - 2) for g in groups} <= set(map(str, ws.merged_cells.ranges))
    if banner:
        assert ws["A1"].value == banner and "A1:I1" in ws.merged_cells
    assert all(
        c.font.bold and c.alignment.horizontal == "center" and c.border.bottom.style == "thin"
        for row in ws.iter_rows(max_row=first - 1)
        for c in row
        if c.value is not None
    )
    assert all(
        type(c.value) in (int, float) and not c.font.bold for c in ws[first] if c.column not in gaps
    )
    row = [c.value for c in ws[first]]
    if case == "field":
        assert row[0:2] == [0, 0] and row[4] == 0 and row[8] == 0
        assert row[2] == pytest.approx(fig["datasets"]["field"]["columns"]["z"]["values"][0])
    else:
        assert row[-3:] == [None, 3, 5]
        assert row[:6] == (
            [65, 10, 25, 50, 32, 18] if case == "ternary" else [0, 62, 61, 64, 0, 68]
        )
        assert [c.value for c in ws[first + 3]][-2:] == [None, None]


def test_unfamiliar_measured_channels_are_not_hardcoded_or_padded(tmp_path):
    _, fig = make(synthetic(tmp_path)["column"])
    cols = fig["datasets"]["a"]["columns"]
    cols.update(
        detector=dict(label="Detector", unit="V", values=[None, 0, 2, 3, 4, 5, 6]),
        current=dict(label="Current", unit="A", values=[0] * 7),
        missing=dict(label="Unavailable", unit="", values=[None] * 7),
        specimen_id=dict(label="Replicate", unit="", values=["E0_21"] * 7),
    )
    layout = public_data.sheet(fig)
    assert layout.merges == ["A1:D1", "E1:F1"]
    assert set(layout.headers[1][2:4]) == {"Detector (V)", "Current (A)"}
    assert len(layout.columns) == 6
    assert layout.columns[layout.headers[1].index("Detector (V)")] == [None, 0, 2, 3, 4, 5, 6]
    assert layout.columns[layout.headers[1].index("Current (A)")] == [0] * 7
    buf = BytesIO()
    workbook.write(buf, {"Measurements": layout})
    assert workbook.verify(buf, {"Measurements": layout}) == 41


@pytest.mark.parametrize("visibility", [dict(visible=False), dict(label_visible=False)])
def test_grid_hidden_label_never_renames_a_source_column(tmp_path, visibility):
    source = tmp_path / "strip.csv"
    source.write_text(
        "Position (mm),Strip coordinate,S (decades/mm)\n-1,.25,-.3\n-1,.75,-.3\n0,.25,6\n0,.75,6\n"
    )
    _, fig = make(
        dict(
            name="Strip",
            panel_size="120x55",
            bindings=dict(a=dict(source=str(source), x=0, y=1, z=2)),
            views=[
                dict(
                    id="a",
                    rule_id="heatmap",
                    bindings=["a"],
                    y_label="SampleA",
                    axis_layout=dict(y=visibility),
                )
            ],
        )
    )
    assert fig["spec"]["views"][0]["axes"][1]["label"] == "SampleA"
    layout = public_data.sheet(fig)
    assert layout.headers[-1] == ["Position (mm)", "Strip coordinate", "S (decades mm⁻¹)"]
    assert layout.columns[1] == [0.25, 0.75, 0.25, 0.75]
