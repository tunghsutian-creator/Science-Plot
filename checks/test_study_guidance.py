"""Run compact authoring advice through the same public path as a subsequent proposal."""

import json
import pytest
from sciplot_core.current import project, service
from sciplot_core.study import mcp, handle
from sciplot_core.plot_backends.managed import Renderer

pytestmark = pytest.mark.usefixtures("study_home")


def ask(root, tool, worker=None, **args):
    result = mcp.call(root, worker, dict(name="sciplot_" + tool, arguments=args))
    assert not result["isError"], result
    return result["structuredContent"], json.loads(result["content"][0]["text"])


def test_order_needs_confirmation_but_template_runs(tmp_path):
    handle(tmp_path, dict(op="init"))
    source = "prepared/values.csv"
    path = tmp_path / source
    path.write_text(
        "Sample,Condition,Cell density (cells cm⁻³)\nB,Wet,5000\nA,Dry,2000\nB,Dry,1000\nA,Wet,8000\n"
    )
    _, report = ask(tmp_path, "table_inspect", source=source, rule_id="cell_density")
    assert not report["binding_ready"]
    body = report["binding_example"]
    body["figures"][0].update(name="Density", connect=True)
    result, _ = ask(tmp_path, "study_preflight", measure=True, **body)
    panel = result["panels"]["Density"]
    assert panel["size_mm"] == "60x55" and list(panel["binding_rows"].values()) == [1] * 4
    body["figures"][0].update(y_label="N₀ (cells cm⁻³)")
    assert ask(tmp_path, "study_preflight", **body)[0]["status"] == "ready"
    body["figures"][0].update(y_label="N₀ (cells mm⁻³)")
    _, problem = ask(tmp_path, "study_preflight", **body)
    issue = problem["issues"][0]
    assert issue["path"] == "figures[0].y_label"
    assert issue["expected"] == "Cell density (cells cm⁻³)"
    path.write_text(path.read_text() + "B,Wet,4000\n")
    report, _ = ask(tmp_path, "table_inspect", source=source, rule_id="cell_density")
    assert "binding_example" not in report


def test_table_and_series_share_remedy_without_repeating_one_title(tmp_path):
    handle(tmp_path, dict(op="init"))
    source = "prepared/data.csv"
    (tmp_path / source).write_text("Strain (%),Tensile stress (MPa)\n0,0\n1,25\n2,50\n")
    settings = dict(rule_id="tensile_curve", x_label="Wrong (%)")
    _, report = ask(tmp_path, "table_inspect", source=source, **settings)
    a = report["diagnostics"][0]
    panel = dict(
        name="Curves",
        series=[dict(source=source, x=0, y=1, label=str(i)) for i in range(8)],
        **settings,
    )
    other = dict(
        name="Other",
        bindings={"a": dict(source=source, x=0, y=1)},
        views=[dict(id="main", rule_id="tensile_curve", layers=[dict(binding="a")])],
    )
    raw, brief = ask(tmp_path, "study_preflight", kind="create", figures=[panel, other])
    assert len(raw["issues"]) == 9
    b, c = brief["issues"]
    for key in ("code", "field", "path", "expected", "actual", "repair"):
        assert a[key] == b[key]
    assert b["bindings"] == list(range(1, 9)) and b["expected"] == "Strain (%)"
    assert c["path"] == "figures[1].views[0].layers[0].binding_id" and c["expected"] == ["a"]
    _, brief = ask(
        tmp_path,
        "study_preflight",
        kind="create",
        paper_config=dict(samples=dict(A=dict(marker="invalid"))),
        figures=[panel],
    )
    marker = brief["issues"][0]
    assert marker["path"] == "paper_config.samples.A.marker" and "circle" in marker["expected"]
    assert marker["affected_panels"] == ["Curves"]


def test_run_independent_replicate_inset_from_catalog(tmp_path):
    handle(tmp_path, dict(op="init"))
    _, catalog = ask(tmp_path, "rules_catalog", rule_id="multi_view")
    contract = catalog["rules"][0]["contract"]
    for path, content in contract["files"].items():
        (tmp_path / path).write_text(content)
    body = dict(kind="create", **contract["example"])
    (tmp_path / "raw/run.csv").write_text("x,y\n1,2\n")
    ask(tmp_path, "study_register", raw=[dict(id="run", path="raw/run.csv")])
    view = body["figures"][0]["views"][0]
    view["x_label"] = "Distance (s)"
    _, brief = ask(tmp_path, "study_preflight", **body)
    issue = brief["issues"][0]
    assert issue["path"] == "figures[0].views[0].x_label" and issue["expected"] == "Strain (%)"
    del view["x_label"]
    with Renderer() as worker:
        raw, _ = ask(tmp_path, "study_preflight", worker, measure=True, **body)
        assert raw["status"] == "ready", raw
        receipt, _ = ask(tmp_path, "study_propose", worker, return_preview=False, **body)
        assert receipt["unlinked_tables"] == {"Fig1": sorted(contract["files"])}
        assert receipt["layout_ok"] and receipt["size_mm"] == {"Fig1": "90x78"}


def test_affordances_on_table_and_explicit_bindings_preserve_rows(tmp_path):
    path = tmp_path / "profile.csv"
    path.write_text(
        "Sample,Thickness position (mm),Storage modulus (Pa)\nA,-2,1500\nA,-1,700\nA,0,800\nB,0,900\n"
    )
    paper = dict(tables=dict(obs=dict(source=str(path), layout="records")))
    region = dict(type="region", axis="x", range=[-2, -1.6], label="Edge")
    spec = dict(rule_id="modulus_profile", decorations=[region])
    short = dict(table="obs", samples=["A"], x=1, y=2)
    panels = [
        dict(name="Raw", rule_id="modulus_profile", **short),
        dict(name="Short", **spec, **short),
        dict(
            name="Explicit",
            bindings={"a": dict(table="obs", sample_id="A", x=1, y=2)},
            views=[dict(id="main", bindings=["a"], **spec)],
        ),
    ]
    figures, _, _ = service.assemble(project.new(), dict(paper=paper), panels)
    sources = [next(iter(f["datasets"].values())) for f in figures]
    assert all(ds["columns"] == sources[0]["columns"] for ds in sources)
    assert all(len(ds["provenance"]["sources"][0]["rows"]) == 3 for ds in sources)
    assert all(f["spec"]["views"][0]["decorations"][0]["type"] == "region" for f in figures[1:])


def test_replicates_offer_the_source_without_guessing_a_quantity(tmp_path):
    handle(tmp_path, dict(op="init"))
    source = "prepared/trials.csv"
    (tmp_path / source).write_text("Sample,Specimen,Value (MPa)\nA,a,11\nA,b,13\nB,c,15\nB,d,12\n")
    raw, text = ask(tmp_path, "table_inspect", source=source)
    assert not text["binding_ready"] and text["missing_roles"] == ["quantity"]
    assert "figures[0].quantity" in text["binding_hint"]
    body = text["binding_example"]
    assert body == raw["binding"] and body["figures"] == [dict(replicates=dict(source=source))]
    body["figures"][0].update(name="Stress", quantity="Tensile strength")
    result, _ = ask(tmp_path, "study_preflight", **body)
    assert result["status"] == "ready"


def test_catalog_only_supplies_the_requested_binding_choice(tmp_path):
    from sciplot_core.study import Study, source_data, statistical_report

    handle(tmp_path, dict(op="init"))
    for search in ({}, dict(domain="general"), dict(query="heatmap")):
        result, _ = ask(tmp_path, "rules_catalog", **search)
        assert not {"example", "view_example"} & result.keys()
    with Renderer() as worker:
        for query in (
            "single_values",
            "connected_means",
            "external_boxes",
            "minmax",
            "warning_display",
            "color_scale_id",
        ):
            info, brief = ask(tmp_path, "rules_catalog", query=query)
            assert info == brief
            data = info.get("csv")
            if query == "color_scale_id":
                data = "Time (s),Pressure (MPa),Temperature (K)\n1,2,1\n2,2,2\n1,3,3\n2,3,4\n"
                v = info["view_example"]
                views = [
                    dict(v, facet_strip=dict(top="First", style="minimal", context_traces=False)),
                    dict(v, id="b", bindings=["b"], colorbar_visible=True),
                ]
                inputs = {
                    k: dict(source="prepared/" + k + ".csv", x=0, y=1, z=2) for k in ("a", "b")
                }
                (tmp_path / "prepared/b.csv").write_text(data)
                body = dict(
                    kind="create", figures=[dict(bindings=inputs, views=views, panel_size="180x55")]
                )
            else:
                body = info["example"]
                if query == "external_boxes":
                    data = "Sample,Value (MPa)\nA,1\nA,2\nA,3\nA,4\nA,5\n"
                if query == "warning_display":
                    data = "Time (s),Stress (MPa),Status\n1,1,ok\n2,4,WMa\n3,3,ok\n"
            (tmp_path / "prepared/a.csv").write_text(data)
            result, _ = ask(tmp_path, "study_preflight", worker, measure=True, **body)
            assert result["status"] == "ready", result
            result, _ = ask(tmp_path, "study_propose", worker, **body)
            assert result["status"] == "pending"
            path = Study(tmp_path).proposals / result["proposal_id"] / "candidate.sciplot"
            (fig,) = project.read(path)[0]["figures"]
            rows = list(source_data.rows(fig))
            assert rows
            if query in ("external_boxes", "minmax"):
                method = "unverified" if query == "external_boxes" else "min–max"
                assert (
                    method
                    in statistical_report.compile_summary({"Fig1": fig}, {"Fig1": "Fig 1"}).decode()
                )
            elif query == "warning_display":
                assert any("WMa" in row for row in rows)
            elif query == "color_scale_id":
                expected = [[1, 2, 1], [2, 2, 2], [1, 3, 3], [2, 3, 4]]
                assert [row[:3] for row in rows[-4:]] == expected
                assert [row[4:] for row in rows[-4:]] == expected
                views[1]["color_range"] = [1, 5]
                assert ask(tmp_path, "study_preflight", worker, **body)[0]["status"] == "blocked"


def test_status_choice_is_a_missing_fact_not_a_default(tmp_path):
    handle(tmp_path, dict(op="init"))
    path = tmp_path / "prepared/a.csv"
    path.write_text("Time (s),Stress (MPa),Status,Quality flag\n1,1,ok,ok\n2,4,WMa,ok\n3,3,ok,ok\n")
    result, brief = ask(
        tmp_path, "table_inspect", source="prepared/a.csv", rule_id="ordinary_xy", x=0, y=1
    )
    assert not result["binding_ready"]
    assert result["missing_roles"] == brief["missing_roles"] == ["quality_flag"]
    assert result["diagnostics"][0]["expected"] == [2, 3]
    assert "binding_example" not in result


def test_shared_profile_axis_reports_one_omission_without_changing_fixed_ticks(tmp_path):
    handle(tmp_path, dict(op="init"))
    source = "prepared/map.csv"
    (tmp_path / source).write_text(
        "Sample,Thickness position (mm),S (decades/mm)\n"
        + "".join(
            f"{s},{x},{z}\n" for s in "ABCD" for x, z in ((-1.7, -0.31), (-0.3, 7), (0, 21.21))
        )
    )
    fig = dict(
        name="Field",
        rule_id="slope_map",
        table="p",
        facet="horizontal",
        panel_size="180x55",
        limits=dict(x=[-2, 0]),
        ticks=dict(x=[-2, -1.996, -1.99, -1.98, -1.96, -1, 0]),
    )
    req = dict(
        kind="create",
        measure=True,
        paper_config=dict(tables=dict(p=dict(source=source, layout="records"))),
        figures=[fig],
    )
    with Renderer() as worker:
        result, _ = ask(tmp_path, "study_preflight", worker, **req)
        assert result["status"] == "blocked"
        (issue,) = result["issues"]
        assert issue["code"] == "tick_labels_omitted"
        assert issue["path"] == "figures[0].ticks.x"
        assert issue["expected"] == len(fig["ticks"]["x"]) == 7
        assert len(issue["actual"]) == 4 and max(issue["actual"].values()) < 7
        assert "axis:main:x.ticks" in issue["fixed_fields"]
        fig["ticks"]["x"] = [-2, -1.25, 0]
        assert ask(tmp_path, "study_preflight", worker, **req)[0]["status"] == "ready"
