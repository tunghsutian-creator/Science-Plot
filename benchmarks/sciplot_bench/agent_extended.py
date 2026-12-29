"""Reference actions and independent data, geometry and publication checks for 10.0."""

from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET
from openpyxl import load_workbook

from sciplot_core.current import figure
from sciplot_core.study import Study, handle
from sciplot_core.study.manuscript_ledger import panel_facts
from sciplot_core.studio_core.svg_interop_audit import audit

from .agent_inputs import LITERATURE, VOLTAGE, SIGNALS, MAP, PARTS, trace

DRAFT = "prepared/draft.csv"
FINAL = "prepared/final.csv"


def ashby():
    return dict(
        name="Fig1a",
        panel_size="150x95",
        bindings=dict(
            ours=dict(source="prepared/ours.csv", sample_id="A"),
            lab=dict(source="prepared/papers.csv", series_role="literature"),
            hull=dict(
                source="prepared/hull.csv",
                derived=dict(inputs=["lab"], method="convex hull", params={}),
            ),
        ),
        views=[
            dict(
                id="main",
                x_scale="log",
                y_scale="log",
                limits=dict(x=[0.5, 10], y=[0.5, 100]),
                legend=False,
                layers=[
                    dict(binding_id="hull", mappings=dict(x=0, y=1), marks=["polygon"]),
                    dict(
                        binding_id="lab",
                        mappings=dict(x=0, y=1, text=2, reference=3),
                        marks=[dict(type="point", style=dict(marker="hexagon"))],
                        point_labels=dict(mode="leader", font_size_pt=6),
                    ),
                    dict(
                        binding_id="ours",
                        mappings=dict(x=0, y=1, text=2),
                        marks=[dict(type="point", style=dict(marker="star"))],
                    ),
                ],
                decorations=[
                    dict(
                        id="ratio",
                        type="iso_line",
                        through=[1, 10],
                        slope=1,
                        text="E/ρ = 10",
                        text_position=0.65,
                        line_style="dashed",
                    )
                ],
            )
        ],
    )


def operando():
    return dict(
        name="Fig1a",
        panel_size="120x65",
        bindings=dict(
            v=dict(source="prepared/time.csv", x=0, y=1),
            map=dict(source="prepared/map.csv", x=0, y=1, z=2),
        ),
        views=[
            dict(
                id="main",
                rule_id="ordinary_xy",
                orientation="vertical",
                bindings=["v"],
                marks="line",
                placement=dict(row=0, column=0),
            ),
            dict(
                id="map",
                rule_id="heatmap",
                bindings=["map"],
                placement=dict(row=0, column=1),
                axes=dict(y=dict(label_visible=False, tick_labels_visible=False)),
            ),
        ],
        grid=dict(column_weights=[1, 2.6], gap_x_mm=1.5),
        share_scales=[dict(axis="y", views=["main", "map"], align=True)],
    )


def parts(source):
    return dict(
        name="Fig1a",
        panel_size="120x65",
        rule_id="categorical",
        source=source,
        x=0,
        y=[1, 2, 3],
        stack_bars=dict(enabled=True, composition_100=True, ribbons=True, segment_labels="auto"),
    )


def reference(case, call):
    if case == "statistical_reporting_summary":
        data = call("statistical_summary")
        body = data["markdown"]
        assert "PA6: n = 5, PA6-GF: n = 6" in body and "grip slip" in body
        return dict(
            sha256=data["sha256"],
            n=[5, 6],
            excluded="A6",
            errors=["SD", "SEM"],
            test="Welch t-test",
        )
    if case == "perceptual_self_check":
        call("study_propose", kind="replace", figures=[trace(True)], return_preview=True)
        return
    if case == "composition_stacked_ribbons":
        try:
            call("study_propose", kind="create", figures=[parts(DRAFT)])
        except ValueError as exc:
            assert "composition_100" in str(exc) and "92" in str(exc)
        else:
            raise AssertionError("The negative control must be rejected.")
        panel = parts(FINAL)
    elif case == "ashby_literature_map":
        panel = ashby()
    else:
        panel = operando()
    call("study_propose", kind="create", figures=[panel])


def points(cols, *keys):
    return list(zip(*(cols[k]["values"] for k in keys), strict=True))


def check(case, panels, events):
    if case == "statistical_reporting_summary":
        assert "summary" in events
        return
    [panel] = panels
    assert panel["name"] == "Fig1a"
    views = panel["declaration"]["views"]
    sources = {s["dataset_id"]: s for s in panel["sources"]}
    cols = {k: v["columns"] for k, v in panel["datasets"].items()}
    ir = figure.compile_plot(panel)
    if case == "perceptual_self_check":
        assert {"compressed_dynamic_range", "cvd_indistinguishable_series", "preview"} <= events
        assert "unresolved_warning" not in events
        [main, inset] = ir["views"]
        assert panel["spec"]["views"][1]["zoom_of"] == main["id"] and len(main["layers"]) == 2
        domains = {s["id"]: s["domain"] for s in ir["scales"]}
        assert domains[main["axes"][1]["scale_id"]][1] >= 97
        zoom = {k: domains[a["scale_id"]] for k, a in zip("xy", inset["axes"], strict=True)}
        assert (
            zoom["x"][0] <= 4 and zoom["x"][1] >= 8 and zoom["y"][0] <= 1 and 5 <= zoom["y"][1] < 20
        )
        assert len(cols) == 2
        assert sorted(points(c, "x", "y") for c in cols.values()) == sorted(
            [[(x, row[i]) for x, *row in SIGNALS] for i in [0, 1]]
        )
    elif case == "ashby_literature_map":
        [view] = ir["views"]
        assert all(
            s["transform"] == "log"
            for s in ir["scales"]
            if s["id"] in {a["scale_id"] for a in view["axes"]}
        )
        lab = next(k for k, s in sources.items() if s.get("series_role") == "literature")
        assert points(cols[lab], "x", "y") == LITERATURE
        assert len(list(panel_facts(panel))) == 1
        star = next(
            layer
            for layer in view["layers"]
            if any(m["type"] == "point" and m["style"]["marker"] == "star" for m in layer["marks"])
        )
        assert points(cols[star["dataset_id"]], "x", "y") == [(3.5, 17)]
        hull = next(
            layer for layer in view["layers"] if any(m["type"] == "polygon" for m in layer["marks"])
        )
        assert set(points(cols[hull["dataset_id"]], "x", "y")) == {
            (1, 1),
            (5.76, 1),
            (5.76, 4.8),
            (1, 4.8),
        }
        upstream = panel["bindings"][hull["binding_id"]]["input"]["derived"]["inputs"]
        assert sources[lab]["binding_id"] in upstream
        iso = next(d for d in views[0]["decorations"] if d["type"] == "iso_line")
        assert iso["slope"] == 1 and iso["through"] == [1, 10] and "E/ρ" in iso["text"]
    elif case == "operando_vertical_profile":
        curve, heat = sorted(ir["views"], key=lambda v: v.get("orientation") != "vertical")
        assert curve["orientation"] == "vertical"
        assert curve["axes"][1]["scale_id"] == heat["axes"][1]["scale_id"]
        left, right = sorted(ir["layout"]["panels"], key=lambda p: p["plot_mm"][0])
        assert left["plot_mm"][1::2] == right["plot_mm"][1::2] and left["view_id"] == curve["id"]
        assert any(points(c, "x", "y") == list(enumerate(VOLTAGE)) for c in cols.values())
        assert any("z" in c and points(c, "x", "y", "z") == MAP for c in cols.values())
    else:
        assert "invalid_total_rejected" in events
        stack = ir["views"][0]["stack_bars"]
        assert stack["composition_100"] and stack["ribbons"] and stack["segment_labels"] == "auto"
        assert all(s["file"] == "final.csv" for s in sources.values())


def expected_rejection(trial, args, error):
    """One required negative control, before the real panel. Any other error fails the attempt."""
    if trial.case != "composition_stacked_ribbons" or trial.events.intersection(
        {"rejected", "invalid_total_rejected"}
    ):
        return False
    if not isinstance(args.get("figures"), list) or len(args["figures"]) != 1:
        return False
    message = error.get("structuredContent", {}).get("message", "")
    if "composition_100: A sums to 92" not in message or DRAFT not in str(args["figures"]):
        return False
    study = Study(trial.root)
    assert not study.document()[0]["figures"]
    assert not list(study.proposals.iterdir())
    trial.row["negative_control"] = message
    trial.events.add("invalid_total_rejected")
    return True


def observe(trial, tool, result):
    from base64 import b64decode
    from io import BytesIO
    from PIL import Image

    data = result["structuredContent"]
    if tool == "statistical_summary":
        raw = data["markdown"].encode()
        assert sha256(raw).hexdigest() == data["sha256"]
        trial.summary = data
        trial.events.add("summary")
    if trial.case != "perceptual_self_check":
        return
    warnings = {w["code"] for w in data.get("soft_warnings", {}).get("Fig1a", [])}
    if tool == "study_brief":
        trial.events.update(warnings)
    if tool == "study_propose":
        trial.events.discard("unresolved_warning")
        trial.events.discard("preview")
        if warnings.intersection(
            {
                "compressed_dynamic_range",
                "cvd_indistinguishable_series",
                "grayscale_indistinguishable_series",
            }
        ):
            trial.events.add("unresolved_warning")
    if data.get("preview"):
        block = result["content"][-1]
        assert block["type"] == "image" and block["mimeType"] == "image/png"
        raw = b64decode(block["data"], validate=True)
        info = data["preview"]
        with Image.open(BytesIO(raw)) as image:
            assert image.size == (info["width_px"], info["height_px"])
            assert info["dpi"] == 150 and info["scale"] == 1 and info["panels"] == ["Fig1a"]
            image.verify()
        trial.row["preview_bytes"] = len(raw)
        trial.events.add("preview")


def verify_answer(trial, output):
    assert Study(trial.root).document()[1] == trial.before and "summary" in trial.events
    assert output == dict(
        sha256=trial.summary["sha256"],
        n=[5, 6],
        excluded="A6",
        errors=["SD", "SEM"],
        test="Welch t-test",
    )
    trial.row["facts"] = output


def verify_report(body):
    rows = [line for line in body.splitlines() if line.startswith("| Fig.")]
    a, b, c, d, e = rows
    assert [s.split(" | ")[0] for s in rows] == [
        "| Fig. " + v for v in ("1a", "1b", "1c", "2a", "2b")
    ]
    assert "Representative trace (n = 1 shown)" in a and "Fig. 1b" in a
    count = "PA6: n = 5, PA6-GF: n = 6"
    assert count in b and count in c and "Mean ± SD (ddof=1)" in b and "Mean ± SEM" in c
    comparison = "Welch t-test (alpha=0.05, sidedness=two-sided)"
    assert comparison in b and "1 (PA6/A6 — grip slip)" in b and "Welch" not in c
    assert "JCPDS 04-0783" in d and "n = 1 shown" in d
    assert "3 literature points excluded from n" in e and "n = 1 shown" in e
    assert "5–6 specimens per group" in body and "mean ± s.d. or mean ± s.e.m." in body
    legends = body.split("## 3.")[1].split("## 4.")[0]
    assert (
        f"In b, values are shown as mean ± s.d. ({count}). Comparisons used {comparison}."
        in legends
    )
    assert f"In c, values are shown as mean ± s.e.m. ({count})." in legends
    assert (
        "**Figure 2.** In a, one representative trace is shown. In b, individual observations are shown (n = 1 shown)."
        in legends
    )
    assert "Pending Author Confirmation" in body and body.count("grip slip") == 1


def artifacts(trial):
    root, case = trial.root, trial.case
    dest = Path(handle(root, dict(op="export"), renderer=trial.worker)["path"])
    body = (dest / "Statistical_Reporting_Summary.md").read_bytes()
    svg = {}
    for path in (dest / "figures").glob("*.svg"):
        tree = ET.parse(path).getroot()
        audit(tree)
        svg[path.stem] = tree
    assert len(svg) == (5 if case == "statistical_reporting_summary" else 1)
    trial.events.add("svg_audited")
    if case == "statistical_reporting_summary":
        assert trial.summary["markdown"].encode() == body
        verify_report(body.decode())
        trial.events.add("report_verified")
        return
    tree = svg["Fig1a"]
    book = load_workbook(dest / "Source Data.xlsx", read_only=True)
    try:
        rows = list(book["Fig 1a"].values)
    finally:
        book.close()
    if case == "ashby_literature_map":
        assert all(
            f"[{i}] Journal" in str(rows) for i in range(1, 13)
        ) and "Literature Benchmarks" in str(rows)
        assert (
            "12 literature points excluded from n" in body.decode()
            and "n = 1 shown" in body.decode()
        )
        leaders = tree.findall(".//{*}g[@data-kind='leader_line']")
        assert len(leaders) >= 12
        assert any(
            "E/ρ" in "".join(t.itertext()) and t.get("transform")
            for t in tree.findall(".//{*}text")
        )
        trial.row["facts"] = dict(literature_points=12, leader_lines=len(leaders), measured=1)
    if case == "composition_stacked_ribbons":
        assert [list(row) for row in rows[-3:]] == PARTS
        group = tree.find(".//{*}g[@id='ribbons']")
        assert len(group.findall(".//{*}path")) == 6
        trial.row["facts"] = dict(ribbons=6, categories=3)
