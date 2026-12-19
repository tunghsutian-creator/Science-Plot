"""Exercise XY traces, preview tickets and archives in disposable paper projects."""

from hashlib import sha256
import json

import pytest

from sciplot_core.study import archive, handle, local
from test_study_live import next_frame, request, running
from test_study_local_redraw import _image, _png, _post, _proposal, _switch
from test_study_local_selection import fingerprint, post
from test_study_panelseries import workbook
from test_study_plotdata import run
from test_study_waiting import cli


BOOK = "收件箱/Example_Example_Inputs.xlsx"
PICTURE = "收件箱/Figure.png"
AXES = ["Strain (%)", "Tensile stress (MPa)"]


def _rows():
    return [
        ["Fig. 5a Tensile curves"],
        ["A, 33% relative change", None, "A, 50% relative change"],
        AXES * 2,
        [0, 0, 0, 0],
        [1, 11.25, 2, 10.25],
        [1, 11.5, 3, 13.75],
        [2, 12.25],
        [1.5, 9.125],
        [4, 8.875],
        [],
        ["Fig. 5e Literature"],
        [
            "Material",
            "Group",
            "Density (g cm⁻³)",
            "Specific impact strength (kJ m⁻² cm³ g⁻¹)",
        ],
        ["A", "Series", 0.7, 200],
        ["B", "Series", 0.8, 180],
        ["C", "Literature", 1.1, 80],
    ]


def _study(tmp_path, rows):
    root = tmp_path.resolve() / "测试"
    handle(root, dict(op="init", title="Test"))
    (root / BOOK).write_bytes(workbook(rows, sheet="Figure 5"))
    (root / PICTURE).write_bytes(_png("white"))
    run(
        root,
        "paper",
        entries=[
            dict(
                kind="figure",
                number="5",
                title="Test",
                refs=[BOOK],
                layout=["ae"],
                panels=[
                    dict(label="a", text="Tensile curves"),
                    dict(label="e", text="Literature"),
                ],
            )
        ],
    )
    run(
        root,
        "canvas",
        number="5",
        aspect=1.8,
        reference=PICTURE,
        tiles=[
            dict(label=label, asset=PICTURE, crop=[x, 0, 0.5, 1], x=x, y=0, w=0.5, h=1)
            for label, x in [("a", 0), ("e", 0.5)]
        ],
    )
    return root


@pytest.fixture
def study(tmp_path):
    return _study(tmp_path, _rows())


@pytest.fixture
def rendered(monkeypatch):
    # Use the real workbook parser and recipe. Substitute only the final PNG,
    # so the tests run without the Mac's drawing libraries.
    from sciplot_core.study import curveart

    calls = []

    def render(data, style, label, aspect):
        calls.append(style)
        return _png((len(calls), 3, 7))

    monkeypatch.setattr(curveart, "render", render)
    return calls


def _payload(folder, label="a", style="curve", number="5"):
    return dict(
        action="preview",
        generation=local._index(folder)["generation"],
        number=number,
        label=label,
        style=style,
    )


def test_trace_only_returns_short_xy_excerpt_on_demand(study, capsys, monkeypatch):
    before = fingerprint(study)
    query = dict(op="trace", number="5", panel="a")
    for params in [{}, {"sources": True}]:
        code, result = cli(study, query | params, capsys, monkeypatch)
        assert code == 0 and result["kind"] == "curve" and result["status"] == "可重绘"
        assert [result["xheading"], result["heading"]] == AXES
        assert result["xlog"] is False and result["ylog"] is False
        assert [g["n"] for g in result["groups"]] == [6, 3]
        assert [g["locator"] for g in result["groups"]] == [
            "Figure 5!A4:B9",
            "Figure 5!C4:D6",
        ]
        assert all(
            not {"x", "values", "preview"}.intersection(g) for g in result["groups"]
        )
    code, detail = cli(study, dict(query, values=True), capsys, monkeypatch)
    assert code == 0
    with running(study) as server:
        body = dict(generation=detail["generation"], number="5", panel="a")
        status, response = post(server, body, "trace")
        assert status == 200 and response["groups"] == detail["groups"]
        g, h = response["groups"]
        assert g["preview"] == [[0, 0], [1, 11.25], [1, 11.5], [2, 12.25]]
        assert h["preview"] == [[0, 0], [2, 10.25], [3, 13.75]]
        assert not {"x", "values"}.intersection(g)
        status, scatter = post(server, dict(body, panel="e"), "trace")
        assert status == 200 and scatter["kind"] == "scatter"
        assert scatter["xlog"] is True and scatter["ylog"] is True
        assert scatter["groups"][0]["preview"] == [[0.7, 200, "A"], [0.8, 180, "B"]]
        assert scatter["groups"][1]["preview"] == [[1.1, 80, "C"]]
    assert fingerprint(study) == before


@pytest.mark.parametrize(
    "style,alternate", [("curve", "curve-points"), ("curve-points", "curve")]
)
def test_switch_and_archive_preserve_exact_xy_order_and_the_other_tile(
    study, rendered, style, alternate
):
    initial = fingerprint(study)
    with running(study) as server, request(server, "live/5") as stream:
        original = next_frame(stream)["canvas"]
        preview, accept = _proposal(server, _payload(study, style=style))
        assert preview["source"] == "ExamplePlots表" and preview["canAccept"]
        assert preview["kind"] == "curve" and preview["style"] == style
        assert [preview["xheading"], preview["heading"]] == AXES
        assert [g["n"] for g in preview["groups"]] == [6, 3]
        assert not any(
            k in json.dumps(preview, ensure_ascii=False)
            for k in (BOOK, "values", "11.25", str(study))
        )
        other = preview["alternate"]
        assert other["style"] == alternate and other["digest"] != preview["digest"]
        png = _image(server, other)
        assert png != _image(server, preview)
        assert _post(server, dict(accept, style=alternate))[0] == 409
        assert _post(server, dict(accept, digest=other["digest"]))[0] == 409
        assert fingerprint(study) == initial
        switched = _switch(accept, preview)
        status, saved = _post(server, switched)
        assert status == 200, saved
        assert rendered == [style, alternate]
        frame = next_frame(stream)
        assert (
            frame["canvas"] == saved["canvas"]
            and frame["generation"] == saved["generation"]
        )
        left, right = original["tiles"]
        asset = saved["canvas"]["tiles"][0]["asset"]
        assert saved["canvas"] == original | {
            "tiles": [dict(left, asset=asset, crop=[0, 0, 1, 1]), right]
        }
        assert (study / asset).read_bytes() == png
        for ticket in (preview, other):
            _image(server, ticket, 409)
        assert _post(server, switched)[0] == 409
        (record,) = archive.history(study)
        (meta,) = [f for f in record["files"] if f["path"].endswith(".json")]
        recipe = json.loads((study / meta["path"]).read_text())
        assert recipe["style"] == alternate
        a, b = recipe["data"]["groups"]
        assert a["x"] == [0, 1, 1, 2, 1.5, 4] and a["values"] == [
            0,
            11.25,
            11.5,
            12.25,
            9.125,
            8.875,
        ]
        assert b["x"] == [0, 2, 3] and b["values"] == [0, 10.25, 13.75]
        draft = local._index(study)["config"]["redraws"][asset]
        assert draft["tables"] == {
            BOOK: sha256((study / BOOK).read_bytes()).hexdigest()
        }
        status, impact = post(
            server, dict(key=BOOK, generation=saved["generation"]), "impact"
        )
        assert status == 200
        assert {e["target"] for e in impact["direct"]} == {"5a"}
        assert {e["target"] for e in impact["review"]} == {"5"}
        assert not handle(study, dict(op="impact"))["total"]
    after = fingerprint(study)
    for source in (BOOK, PICTURE):
        assert after[source] == initial[source]


def test_scatter_is_not_a_line_or_replicate_series(study, rendered):
    before = fingerprint(study)
    with running(study) as server:
        for panel, invalid in [
            ("a", "scatter"),
            ("a", "mean-sd"),
            ("e", "curve"),
            ("e", "curve-points"),
            ("e", "points"),
        ]:
            status, error = _post(server, _payload(study, panel, invalid))
            assert status == 400 and "digest" not in error
        preview, accept = _proposal(server, _payload(study, "e", "scatter"))
        assert (
            preview["style"] == preview["kind"] == "scatter"
            and "alternate" not in preview
        )
        assert preview["xlog"] and preview["ylog"] and preview["canAccept"]
        assert [g["n"] for g in preview["groups"]] == [2, 1]
        assert rendered == ["scatter"] and fingerprint(study) == before
        assert _post(server, accept)[0] == 200
        (record,) = archive.history(study)
        (meta,) = [f for f in record["files"] if f["path"].endswith(".json")]
        stored = json.loads((study / meta["path"]).read_text())
        assert [g["labels"] for g in stored["data"]["groups"]] == [["A", "B"], ["C"]]


@pytest.mark.parametrize("accept_first", [False, True])
def test_workbook_change_blocks_open_tickets_and_marks_saved_curve_for_review(
    study, rendered, accept_first
):
    with running(study) as server:
        preview, accept = _proposal(server, _payload(study))
        if accept_first:
            assert _post(server, accept)[0] == 200
        rows = _rows()
        rows[4][1] = 99
        (study / BOOK).write_bytes(workbook(rows, sheet="Figure 5"))
        changed = fingerprint(study)
        for action in [accept, _switch(accept, preview)]:
            assert _post(server, action)[0] == 409
        status, stale = post(
            server,
            dict(generation=preview["generation"], number="5", panel="a"),
            "trace",
        )
        assert status == 409 and "groups" not in stale
        read = handle(study, dict(op="trace", number="5", panel="a", values=True))
        assert read["status"] == "待复核" and not read["groups"]
        changes = handle(study, dict(op="impact"))
        assert BOOK in {s["key"] for s in changes["sources"] if s["status"] == "stale"}
        assert fingerprint(study) == changed
        if accept_first:
            assert {e["target"] for e in changes["direct"]} == {"5a"}
            assert post(server, b"", "refresh")[0] == 200
            with request(server, "live/5") as stream:
                assert next_frame(stream)["canvas"]["reviewPanels"] == ["a"]


@pytest.mark.parametrize(
    "row,col,value",
    [
        (2, 3, "Tensile stress (Pa)"),
        (4, 3, None),
        (4, 2, None),
        (1, 2, "A, 33% relative change"),
    ],
)
def test_broken_series_are_never_partially_previewed(
    tmp_path, rendered, row, col, value
):
    rows = _rows()
    rows[row][col] = value
    study = _study(tmp_path, rows)
    before = fingerprint(study)
    with running(study) as server:
        for style in ("curve", "curve-points"):
            status, error = _post(server, _payload(study, style=style))
            assert status == 400 and "digest" not in error
    assert not rendered and fingerprint(study) == before


def _csv_study(tmp_path, count=2):
    root = tmp_path.resolve() / "synthetic"
    handle(root, dict(op="init", title="Test"))
    run(
        root,
        "paper",
        entries=[
            dict(
                kind="figure",
                number="S7",
                title="A 与 B 的流变频率扫描",
                panels=[dict(label="d", text="复数黏度的模 |η*|（Pa·s）")],
            )
        ],
    )
    # One input per series, matching the panel through explicit links only.
    keys = []
    for i, name in enumerate("AB"[:count]):
        key = f"收件箱/test-{i}.csv"
        (root / key).write_text(
            "Angular frequency,Complex viscosity magnitude\n"
            "rad s⁻¹,Pa s\n"
            f"{name},{name}\n100,{30 + i}\n0.1,{4000 + i}\n"
        )
        keys.append(key)
    run(
        root,
        "link",
        links={key: dict(category="绘图数据", figure="S7d") for key in keys},
    )
    return root, keys


def test_csv_tables_remain_linked_after_acceptance_and_follow_file_changes(
    tmp_path, rendered
):
    study, keys = _csv_study(tmp_path)
    body = _payload(study, "d", number="S7")
    with running(study) as server:
        preview, accept = _proposal(server, body)
        assert preview["source"] == "分图绘图表" and preview["canAccept"]
        assert preview["xlog"] and preview["ylog"]
        status, saved = _post(server, accept)
        assert status == 200, saved
        assert not saved["canvas"].get("reviewPanels")
        asset = saved["canvas"]["tiles"][0]["asset"]
        draft = local._index(study)["config"]["redraws"][asset]
        assert draft["tables"] == {
            k: sha256((study / k).read_bytes()).hexdigest() for k in keys
        }
        assert not handle(study, dict(op="impact"))["total"]
        _, pending = _proposal(server, dict(body, generation=saved["generation"]))
        (study / keys[1]).write_text("changed")
        changed = fingerprint(study)
        assert _post(server, pending)[0] == 409
        report = handle(study, dict(op="impact"))
        assert {r["target"] for r in report["direct"]} == {"S7d"}
        assert {r["key"] for r in report["sources"]}.intersection(keys) == {keys[1]}
        assert not handle(study, dict(op="trace", number="S7", panel="d", values=True))[
            "groups"
        ]
        assert fingerprint(study) == changed
        assert post(server, b"", "refresh")[0] == 200
        with request(server, "live/S7") as stream:
            assert next_frame(stream)["canvas"]["reviewPanels"] == ["d"]


def test_csv_insufficient_coverage_cannot_be_saved(tmp_path, rendered):
    study, _ = _csv_study(tmp_path, count=1)
    initial = fingerprint(study)
    with running(study) as server:
        preview, accept = _proposal(server, _payload(study, "d", number="S7"))
        assert not preview["canAccept"] and preview["warning"]
        for action in [accept, _switch(accept, preview)]:
            assert _post(server, action)[0] == 400
    assert fingerprint(study) == initial


MATRIX = "收件箱/secondary.csv"
# Secondary Y columns are reversed as a whole, never row-by-row. The worksheet
# remains the authority for series names, sample IDs and plotting order.
MATRIX_TEXT = "Modulus,Diameter_25,Diameter_50\nPa,μm,μm\n0.1,100,90\n100,70,75\n"


def _matrix_study(tmp_path, text):
    headings = ["Sample", "G′ at 1 rad s⁻¹ (Pa)", "Diameter (µm)"]
    root = tmp_path.resolve() / "matrix"
    handle(root, dict(op="init", title="Test"))
    (root / BOOK).write_bytes(
        workbook(
            [
                ["Fig. 3g Diameter"],
                ["50%", None, None, "25%"],
                headings * 2,
                ["A", 0.1, 90, "A", 0.1, 100],
                ["B", 100, 75, "B", 100, 70],
            ],
            sheet="Figure 3",
        )
    )
    (root / MATRIX).write_text(text)
    run(
        root,
        "paper",
        entries=[
            dict(
                kind="figure",
                number="3",
                title="Diameter",
                refs=[BOOK],
                panels=[dict(label="g", text="Diameter")],
            )
        ],
    )
    run(
        root,
        "link",
        links={
            BOOK: dict(figure="3g"),  # A link need not carry a category.
            MATRIX: dict(figure="3g", category="绘图数据"),
        },
    )
    return root


def test_shared_x_crosscheck_preserves_primary_order_and_tracks_secondary_input(
    tmp_path, rendered
):
    study = _matrix_study(tmp_path, MATRIX_TEXT)
    with running(study) as server:
        preview, accept = _proposal(server, _payload(study, "g", "scatter", "3"))
        assert preview["source"] == "ExamplePlots表" and preview["canAccept"]
        assert [g["name"] for g in preview["groups"]] == ["50%", "25%"]
        status, saved = _post(server, accept)
        assert status == 200 and not saved["canvas"].get("reviewPanels")
        assert rendered == ["scatter"]
        (record,) = archive.history(study)
        (meta,) = [f for f in record["files"] if f["path"].endswith(".json")]
        data = json.loads((study / meta["path"]).read_text())["data"]
        assert [g["values"] for g in data["groups"]] == [[90, 75], [100, 70]]
        assert data["linked"] == {
            MATRIX: sha256((study / MATRIX).read_bytes()).hexdigest()
        }
        assert handle(study, dict(op="impact"))["total"] == 0
        (study / MATRIX).write_text(MATRIX_TEXT.replace("100,70,75", "100,75,70"))
        impact = handle(study, dict(op="impact"))
        assert MATRIX in {
            row["key"] for row in impact["sources"] if row["status"] == "stale"
        }
        assert {row["target"] for row in impact["direct"]} == {"3g"}
        assert post(server, b"", "refresh")[0] == 200
        with request(server, "live/3") as stream:
            assert next_frame(stream)["canvas"]["reviewPanels"] == ["g"]


@pytest.mark.parametrize(
    "old,new",
    [
        ("Pa", "MPa"),
        ("100,70,75", "100,75,70"),
        ("100,70,75", "101,70,75"),
        ("100,70,75", ""),
        ("100,70,75", "100,nan,75"),
        ("100,70,75", "100,70,75\n200,10,10"),
        ("Diameter_25", "Diameter_50"),
    ],
)
def test_shared_x_must_match_units_row_count_and_whole_columns(
    tmp_path, rendered, old, new
):
    study = _matrix_study(tmp_path, MATRIX_TEXT.replace(old, new))
    before = fingerprint(study)
    query = _payload(study, "g", "scatter", "3")
    with running(study) as server:
        status, data = post(
            server, dict(generation=query["generation"], number="3", panel="g"), "trace"
        )
        assert status == 200 and data["status"] == "待复核" and not data["groups"]
        status, error = _post(server, query)
        assert status == 400 and "digest" not in error
        assert not rendered and fingerprint(study) == before


def test_same_files_but_changed_declared_series_require_review(tmp_path, rendered):
    study, _ = _csv_study(tmp_path)
    with running(study) as server:
        _, accept = _proposal(server, _payload(study, "d", number="S7"))
        assert _post(server, accept)[0] == 200
    run(
        study,
        "paper",
        entries=[
            dict(
                kind="figure",
                number="S7",
                title="A 与 C 的流变频率扫描",
                panels=[dict(label="d", text="复数黏度的模 |η*|（Pa·s）")],
            )
        ],
    )
    data = handle(study, dict(op="trace", number="S7", panel="d"))
    assert data["status"] == "待复核"
    assert handle(study, dict(op="impact"))["total"] == 1


def test_each_pinned_duplicate_can_be_inspected_without_combining(tmp_path, rendered):
    study, keys = _csv_study(tmp_path)
    other = "收件箱/alternate.csv"
    (study / other).write_bytes((study / keys[0]).read_bytes())
    run(study, "link", links={other: dict(category="绘图数据", figure="S7d")})

    def read():
        return handle(study, dict(op="trace", number="S7", panel="d", values=True))

    card = read()
    assert (
        card["status"] == "待复核" and not card["groups"] and "同名" in card["warning"]
    )
    assert len(card["files"]) == 3 and all(t.get("preview") for t in card["files"])
    with running(study) as server:
        assert _post(server, _payload(study, "d", number="S7"))[0] == 400
    (study / other).write_text("changed")
    assert not any(t.get("preview") for t in read()["files"])
    assert not rendered
