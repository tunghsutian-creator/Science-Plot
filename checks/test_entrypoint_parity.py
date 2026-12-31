"""Exercise the selected command, Study JSON and real newline-framed stdio transport."""

from base64 import b64decode
import json
import os
from pathlib import Path
import subprocess

import pytest

from sciplot_core.current import color_review, project, service
from sciplot_core.study import Study, handle, recent

CLI = Path(
    os.environ.get(
        "SCIPLOT_TEST_COMMAND", Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"
    )
)
SWEEP = "rheology_frequency_sweep"
SAMPLES = ("R3", "R1", "R4", "R2")
COLORS = ["#1F242B", "#2B5C8F", "#C83E4D", "#1E8E7E"]
pytestmark = pytest.mark.usefixtures("study_home")


def cli(*args):
    return json.loads(subprocess.check_output([CLI, *args, "--json"]))


def study(root, **request):
    return cli("study", root, "--request", json.dumps(request))


def stdio(root, calls):
    messages = [
        dict(
            jsonrpc="2.0",
            id=i,
            method="tools/call",
            params=dict(name="sciplot_" + op, arguments=args),
        )
        for i, (op, args) in enumerate(calls)
    ]
    data = "".join(json.dumps(m) + "\n" for m in messages)
    raw = subprocess.check_output([CLI, "mcp", *([root] if root else [])], input=data, text=True)
    rows = [json.loads(line) for line in raw.splitlines()]
    assert [row["id"] for row in rows] == list(range(len(calls)))
    assert all("result" in r and not r["result"].get("isError") for r in rows), rows
    return [r["result"] for r in rows]


def test_same_catalog_from_all_entrypoints(tmp_path):
    queries = [
        ("--domain", "rheology_dma"),
        ("--query", "relaxation"),
        ("--rule-id", SWEEP),
        ("--archetype", "raincloud"),
    ]
    calls = [("rules_catalog", {key[2:].replace("-", "_"): value}) for key, value in queries]
    for (key, value), (op, kwargs), response in zip(
        queries, calls, stdio(None, calls), strict=True
    ):
        filtered = cli("rules", key, value)
        assert (
            filtered
            == study(tmp_path, op=op, **kwargs)
            == {"ok": True, **response["structuredContent"]}
        )
        if key == "--domain":
            assert len(filtered["rules"]) == 13
            assert {r["domain"] for r in filtered["rules"]} == {value}
    assert len(cli("rules")["rules"]) == 57
    assert (
        cli("rules", "--rule-id", "compressive_curve")["rules"][0]["rule_id"] == "compression_curve"
    )
    assert not list(tmp_path.iterdir())


def test_recent_isolation_and_local_stdio_selection(tmp_path, monkeypatch):
    monkeypatch.delenv("SCIPLOT_NO_RECENT", raising=False)
    sentinel = Path.home() / ".sciplot/recent.json"
    sentinel.parent.mkdir(exist_ok=True)
    original = b'[{"path":"unused","title":"keep"}]\n'
    sentinel.write_bytes(original)
    changed = sentinel.stat().st_mtime_ns
    a, b = tmp_path / ".tmp_verify/A", tmp_path / "B"
    assert recent.temporary(a) and recent.temporary(b)
    assert all(recent.temporary(x) for x in ("/tmp/p", "/private/tmp/p", "/var/folders/a/b/T/p"))
    assert not recent.temporary("/tmp-paper/p")
    study(a, op="init")
    rows = stdio(
        None,
        [
            ("study_init", dict(paper=str(b), title="Second")),
            ("study_brief", {}),
            ("study_switch", dict(paper=str(a))),
            ("study_brief", {}),
            ("study_list", {}),
        ],
    )
    assert rows[1]["structuredContent"]["title"] == "Second"
    assert rows[3]["structuredContent"]["title"] == "A"
    assert rows[4]["structuredContent"]["papers"] == []
    assert sentinel.read_bytes() == original and sentinel.stat().st_mtime_ns == changed
    monkeypatch.setattr(recent, "temporary", lambda folder: False)
    monkeypatch.setenv("SCIPLOT_NO_RECENT", "1")
    Study(b).init()
    assert not recent.papers() and sentinel.read_bytes() == original
    assert sentinel.stat().st_mtime_ns == changed


def table(source, **options):
    return dict(source=str(source), layout="records", **options)


def sweep(**options):
    return dict(name="A", rule_id=SWEEP, table="r", panel_size="90x55", **options)


def build(path, item, *, settings=None, **paper):
    doc = project.new()
    config = dict(tables=dict(r=table(path, **(settings or {}))), **paper)
    (fig,), unused, _ = service.assemble(doc, dict(paper=config), [item])
    assert not unused
    return doc, fig


@pytest.fixture
def frequency(tmp_path):
    f = tmp_path / "freq.csv"
    f.write_text(
        "Sample,Angular frequency (rad/s),G' (Pa),G'' (Pa),tan δ (1)\n"
        + "".join(
            f"{s},{j},{3 * j + k + 10},{j + k + 4},{(j + k) / 100}\n"
            for k, s in enumerate(SAMPLES)
            for j in range(1, 17)
        )
    )
    return f


@pytest.mark.parametrize(
    "x,y", [("omega", "g1"), ("Angular frequency", "G' (Pa)"), (1, 2), ("omega", "Storage modulus")]
)
def test_real_headings_and_index_preserve_binding(frequency, x, y):
    doc, fig = build(
        frequency,
        sweep(
            x=x,
            y=y,
            limits=dict(x=[0.7, 20], y=[1, 200]),
            x_label="Angular frequency, ω",
            y_label="Storage modulus, G′",
            legend=dict(location="top-right", columns=2, frame_visible=False),
        ),
    )
    assert [src["sample_id"] for src in fig["sources"]] == list(SAMPLES)
    assert [s["color"] for s in doc["paper"]["samples"].values()] == COLORS
    assert [s["marker"] for s in doc["paper"]["samples"].values()] == [
        "circle",
        "square",
        "triangle",
        "diamond",
    ]
    assert [s["domain"] for s in fig["spec"]["scales"]] == [[0.7, 20], [1, 200]]
    assert [a["label"] for a in fig["spec"]["views"][0]["axes"]] == [
        "Angular frequency, ω (rad s⁻¹)",
        "Storage modulus, G′ (Pa)",
    ]
    (guide,) = fig["spec"]["guides"]
    assert (guide["location"], guide["columns"], guide["style"]["frame_visible"]) == (
        "top-right",
        2,
        False,
    )
    for k, src in enumerate(fig["sources"]):
        assert (src["link"]["x"], src["link"]["y"]) == ("omega", "g1")
        d = fig["datasets"][src["dataset_id"]]
        assert d["columns"]["y"]["values"] == [3 * j + k + 10 for j in range(1, 17)]
        assert not d["provenance"]["transforms"]
        assert d["provenance"]["sources"][0]["column_indices"] == {"x": 1, "y": 2}
    assert all(
        w["code"] != "off_palette_color" for w in color_review.review(fig, doc)["soft_warnings"]
    )


@pytest.mark.parametrize(
    "options",
    [
        dict(y="G' (MPa)"),
        dict(y=1),
        dict(y=-1),
        dict(y=True),
        dict(y=99),
        dict(y="tan", y_unit="Pa"),
        dict(y="tan", y_label="Storage modulus"),
        dict(y="g1", legend={"location": "north"}),
        dict(y="tan", legend={"columns": False}),
        dict(y="tan", legend={"visible": "false"}),
        dict(y="tan", legend={"framed": False}),
        dict(y="g1", limits={"x": [0, 100]}),
        dict(y="g1", limits={"y": [9, 2]}),
        dict(y="g1", limits={"y": [False, 20]}),
        dict(y="g1", limits={"x": ["1", "2"]}),
        dict(y="g1", limits={"y": [2, 90]}, y_limits=[1, 80]),
    ],
)
def test_untrusted_inputs_never_relabel_measurements(frequency, options):
    with pytest.raises(ValueError):
        build(frequency, sweep(x="omega", **options))


def test_partial_profile_and_table_order(frequency):
    doc, fig = build(
        frequency,
        sweep(x=1, y=4),
        settings=dict(samples=list(reversed(SAMPLES))),
        palette=["#234567", "#EC4365"],
        samples={"R1": dict(label="Alpha"), "R4": dict(marker="star")},
    )
    styles = doc["paper"]["samples"]
    assert list(styles) == list(reversed(SAMPLES))
    assert [s["color"] for s in styles.values()] == ["#234567", "#EC4365"] * 2
    assert styles["R1"]["label"] == "Alpha" and styles["R4"]["marker"] == "star"
    assert all(
        w["code"] != "off_palette_color" for w in color_review.review(fig, doc)["soft_warnings"]
    )
    with pytest.raises(ValueError, match="undeclared sample"):
        build(frequency, sweep(x=1, y=4), settings=dict(samples=list(SAMPLES[:-1])))


def test_unit_evidence_is_required(frequency):
    frequency.write_text(frequency.read_text().replace("tan δ (1)", "tan δ"))
    with pytest.raises(ValueError, match=r'\(1\).*y_unit="1"'):
        build(frequency, sweep(x=1, y="tan δ"))
    for unit in ("1", ""):
        _, fig = build(frequency, sweep(x=1, y="tan δ", y_unit=unit))
        assert fig["spec"]["views"][0]["axes"][1]["label"] == "tan δ"
        assert fig["spec"]["scales"][1]["unit"] == ""


def test_records_batch_review_and_read_only_aliases(tmp_path, frequency):
    root = tmp_path / "review"
    study(root, op="init")
    frequency.rename(root / "prepared/freq.csv")
    counts = [106, 260, 171, 260]
    # Every supplied point, including the terminal zero, must remain present.
    rows = {
        s: [1.0, *[0.75 if j % 2 else 0.25 for j in range(2, n)], 0.0]
        for s, n in zip(SAMPLES, counts, strict=True)
    }
    (root / "prepared/relax.csv").write_text(
        "Sample,Time (s),G(t)/G(t₀) (1)\n"
        + "".join(f"{s},{j},{v}\n" for s, vals in rows.items() for j, v in enumerate(vals, 1))
    )
    steps = [
        dict(
            kind="create",
            paper_config=dict(tables=dict(r=table("prepared/freq.csv"))),
            figures=[
                sweep(
                    x="omega",
                    y="G' (Pa)",
                    limits=dict(x=[0.8, 20], y=[1, 200]),
                    legend=dict(location="top-right", columns=2),
                )
            ],
        ),
        dict(
            kind="create",
            paper=dict(tables=dict(d=table("prepared/relax.csv"))),
            figures=[
                dict(
                    name="B",
                    table="d",
                    rule_id="rheology_stress_relaxation",
                    x=1,
                    y="G(t)/G(t₀)",
                    y_unit="1",
                    y_label="Normalized relaxation modulus, G(t)/G(t₀)",
                    x_scale="log",
                    y_scale="linear",
                    panel_size="90x55",
                )
            ],
        ),
    ]
    (reply,) = stdio(root, [("study_propose", dict(kind="batch", steps=steps))])
    proposal = reply["structuredContent"]
    assert proposal["status"] == "pending" and proposal["layout_ok"] and len(proposal["steps"]) == 2
    assert not (root / "Paper.sciplot").exists()
    with pytest.raises(ValueError, match="No accepted panels"):
        handle(root, dict(op="statistical_summary"))
    key = proposal["proposal_id"]
    preview = study(root, op="proposal_preview", proposal_id=key)
    assert b64decode(preview["image"]["data"]).startswith(b"\x89PNG")
    assert not (root / "Paper.sciplot").exists()
    # A simulated human review inside this disposable fixture only.
    handle(root, dict(op="accept", proposal_id=key))
    stored = Study(root)
    before = stored.file.read_bytes()
    doc, gen = stored.document()
    assert len(doc["figures"]) == 2
    first, second = doc["figures"]
    for f in (first, second):
        assert [s["sample_id"] for s in f["sources"]] == list(SAMPLES)
        assert all(
            w["code"] != "off_palette_color" for w in color_review.review(f, doc)["soft_warnings"]
        )
    for src in second["sources"]:
        data = second["datasets"][src["dataset_id"]]
        assert data["columns"]["y"]["values"] == rows[src["sample_id"]]
        assert not data["provenance"]["transforms"]
    calls = [
        ("study_impact", dict(panel="A")),
        ("panel_inspect", dict(panel="A", detail="compact")),
        ("study_milestone", dict(action="list")),
        ("manuscript_ledger", {}),
        ("statistical_summary", dict(expected=gen)),
        ("table_inspect", dict(source="prepared/freq.csv")),
        ("panel_crop", dict(panel="B", box=[0.1, 0.1, 0.6, 0.7])),
    ]
    for (op, args), result in zip(calls, stdio(root, calls), strict=True):
        cli_result = study(root, op=op, **args)
        if op == "panel_crop":
            assert cli_result["image"] == result["content"][0]
        else:
            assert cli_result == {"ok": True, **result["structuredContent"]}
    with pytest.raises(ValueError, match="mapping is a result field"):
        handle(root, dict(op="table_inspect", source="prepared/freq.csv", mapping={"x": 1}))
    assert before == stored.file.read_bytes()


@pytest.mark.parametrize(
    "rule,x,y,z",
    [
        ("slope_map", "Thickness position", "Sample", "S (decades/mm)"),
        ("slope_map", 1, 0, 2),
        ("heatmap", 1, 0, 2),
    ],
)
def test_measured_grid_columns(tmp_path, rule, x, y, z):
    source = tmp_path / "slope.csv"
    source.write_text("Sample,Thickness position (mm),S (decades/mm)\nA,0,1\nB,0,2\nA,1,4\nB,1,3\n")
    _, fig = build(source, dict(name="Map", rule_id=rule, table="r", x=x, y=y, z=z))
    data = fig["datasets"][fig["sources"][0]["dataset_id"]]
    assert data["columns"]["z"]["values"] == [1, 2, 4, 3]


def test_heading_not_position_is_frozen_on_refresh(tmp_path):
    from test_paper_study import apply

    path = tmp_path / "P.sciplot"
    source = tmp_path / "series.csv"
    source.write_text("Sample,ω (rad/s),G′ (Pa),Storage modulus (Pa)\nA,1,2,20\nA,2,3,30\n")
    with pytest.raises(ValueError, match="found 2"):
        build(source, sweep(x="omega", y="g1"))
    state = service.create(
        dict(project_file=path, paper=dict(tables=dict(r=table(source))), figures=[sweep(x=1, y=3)])
    )
    source.write_text("Sample,Storage modulus (Pa),G′ (Pa),ω (rad/s)\nA,21,2,1\nA,31,3,2\n")
    apply(path, state, dict(table="r", source=str(source)))
    doc, _ = project.read(path)
    data = doc["figures"][0]["datasets"]["source:0"]
    assert data["columns"]["y"]["values"] == [21, 31]
    assert data["columns"]["x"]["values"] == [1, 2]
    assert data["provenance"]["sources"][0]["column_indices"] == {"x": 3, "y": 1}


def test_theme_order_frozen_under_roundtrip(frequency, tmp_path):
    from sciplot_core.current import linked

    path = tmp_path / "Theme.sciplot"
    service.create(
        dict(
            project_file=path,
            paper=dict(theme="minimal", tables=dict(r=table(frequency))),
            figures=[sweep(x=1, y=2)],
        )
    )
    doc, _ = project.read(path)
    fig = doc["figures"][0]
    assert [doc["paper"]["samples"][sid]["color"] for sid in SAMPLES] == [
        "#1D1D1F",
        "#0072B2",
        "#D55E00",
        "#009E73",
    ]
    assert not any(
        w["code"] == "off_palette_color" for w in color_review.review(fig, doc)["soft_warnings"]
    )
    linked.preflight(doc)


def test_declared_conditions_do_not_admit_unknown_rows(tmp_path):
    p = tmp_path / "condition.csv"
    p.write_text(
        "Sample,Condition,ω (rad/s),tan δ (1)\nA,cold,1,0.2\nA,cold,2,0.3\nA,hot,1,0.4\nA,hot,2,0.6\n"
    )
    item = sweep(x=2, y=3)
    settings = dict(conditions=["cold", "hot"])
    doc, fig = build(p, item, settings=settings)
    assert doc["paper"]["samples"]["A"]["conditions"] == dict(cold="#c0c2c4", hot="#43474d")
    assert len(fig["sources"]) == 2
    with p.open("a") as out:
        out.write("A,unknown,3,0.4\n")
    with pytest.raises(ValueError, match="undeclared sample or condition"):
        build(p, item, settings=settings)


def test_more_samples_use_the_theme_marker_cycle(frequency):
    with frequency.open("a") as out:
        out.write("R5,1,3,2,0.25\nR5,2,4,3,0.31\n")
    doc, _ = build(frequency, sweep(x="omega", y="g1", legend=False))
    assert doc["paper"]["samples"]["R5"] == dict(color="#D9822B", marker="triangledown")


def test_named_records_share_paper_shades_and_keep_explicit_strokes(tmp_path):
    from sciplot_core.current import figure, themes
    from sciplot_core.rendering_contract.projection import tint

    p = tmp_path / "runs.csv"
    p.write_text(
        "Sample,Condition,ω (rad/s),tan δ (1)\nA,cold,1,0.2\nA,cold,2,0.3\nA,hot,1,0.4\nA,hot,2,0.6\n"
    )
    order = ["hot", "cold"]
    doc, _ = build(
        p,
        sweep(x=2, y=3, line_only=True, line_style="dashed"),
        settings=dict(conditions=order[::-1]),
        conditions=order,
    )
    for switch in (False, True):
        if switch:
            themes.switch_palette(doc, "nature_npg", [])
        replay, _ = project.unpack(project.pack(doc)[0])
        [fig] = replay["figures"]
        base = replay["paper"]["samples"]["A"]["color"]
        shades = {"hot": tint(base, 0.42), "cold": tint(base, 0)}
        for layer, src in zip(
            figure.compile_plot(fig)["views"][0]["layers"], fig["sources"], strict=True
        ):
            style = layer["marks"][0]["style"]
            assert style["line_color"] == shades[src["link"]["condition"]]
            assert style["line_style"] == "dashed"
    with pytest.raises(ValueError, match="paper.conditions"):
        service.assemble(doc, dict(paper=dict(conditions=order[::-1])), [])
