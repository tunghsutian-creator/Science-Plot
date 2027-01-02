"""The simulated client measures the real MCP outcomes and fails closed on drift."""

import pytest

from benchmarks.sciplot_bench import agent_bench


def test_report_counts_retries_and_blocks_drift():
    first = dict(
        attempts=[False, True],
        local=True,
        unexpected_drift=[],
        payload_tokens=20,
        latency_ms=650,
        completed=True,
    )
    second = dict(
        attempts=[True],
        local=False,
        unexpected_drift=[],
        payload_tokens=80,
        latency_ms=350,
        completed=True,
    )
    result = agent_bench.report([first, second])
    assert result["first_pass_rate"] == 0.5 and result["mean_correction_turns"] == 0.5
    assert result["unintended_change_rate"] == 0.0 and result["passed"]
    budget = result["token_and_latency_budget"]
    assert budget["payload_tokens"] == 100 and budget["median_latency_ms"] == 500
    first["unexpected_drift"] = ["axis:main:x"]
    result = agent_bench.report([first, second])
    assert result["unintended_change_rate"] == 1.0 and not result["passed"]
    first.update(unexpected_drift=[], completed=False)
    assert not agent_bench.report([first, second])["passed"]


def test_agent_bench_public_workflows(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "empty"))
    result = agent_bench.run(tmp_path, counter=len, benchmark_version=7)
    assert result["benchmark_version"] == 7
    assert len(result["tasks"]) == len(set(t["prompt"] for t in result["tasks"])) == 50
    for task in result["tasks"]:
        assert task["completed"] and task["attempts"] and task["attempts"][-1], task
        assert len(task["tools"]) >= 2 and task["payload_tokens"] > 0 and task["latency_ms"] > 0
        if task["local"]:
            assert task["verified_reports"] and not task["unexpected_drift"]
    assert result["first_pass_rate"] == 1.0 and result["mean_correction_turns"] == 0
    rows = {r["case"]: r for r in result["tasks"]}
    assert "card" in rows["derivation_audit"]["events"]
    assert "recipe" in rows["clone_cross_study"]["events"]
    assert "offline" in rows["custom_domain_offline"]["events"]
    assert rows["batch_pin_queue"]["verified_reports"] == 3
    assert rows["batch_pin_queue"]["tools"].count("sciplot_study_propose") == 1
    assert rows["ledger_fact_check"]["facts"]["impacted"] == ["Fig2a"]
    assert result["passed"] and result["unintended_change_rate"] == 0.0
    assert rows["arrhenius_top_axis"]["facts"]["max_relative_error"] < 1e-4
    assert "measurements_only" in rows["xrd_reference_sticks"]["events"]
    assert rows["cross_panel_scale_lock"]["facts"]["domain"][1] >= 54
    assert "protected_svg" in rows["illustrator_live_link"]["events"]
    assert rows["rebuttal_milestone_diff"]["facts"]["Foam_mean"] == [12, 15]
    assert "rebuttal_isolated" in rows["rebuttal_milestone_diff"]["events"]
    assert rows["perceptual_self_check"]["preview_bytes"] > 0
    assert rows["ashby_literature_map"]["facts"]["leader_lines"] >= 12
    assert "svg_audited" in rows["operando_vertical_profile"]["events"]
    assert "92" in rows["composition_stacked_ribbons"]["negative_control"]
    assert rows["composition_stacked_ribbons"]["facts"]["ribbons"] == 6
    assert "report_verified" in rows["statistical_reporting_summary"]["events"]
    assert rows["screenshot_palette_grouped_archetype"]["facts"]["groups"] == 9
    assert rows["window_span_and_raincloud"]["facts"]["minimum_clearance_pt"] >= 0
    assert rows["bubble_4d_tradeoff_cross"]["facts"]["error_strokes"] == 30
    assert rows["parametric_curves_step_zoom_callout"]["facts"]["step_measurements"] == 6
    assert rows["waterfall_3d_operando_spectra"]["facts"]["observations"] == 48
    for key in ("reaction_free_energy_pathway", "alluvial_energy_conservation"):
        assert rows[key]["negative_control"] and rows[key]["attempts"] == [True, True]
    assert rows["parallel_coordinates_screening"]["facts"]["rulers"] == 8
    assert rows["joint_marginal_coupling"]["facts"]["alignment_error_mm"] == 0
    assert rows["facet_grid_ghost_traces"]["facts"]["measured_rows"] == 48
    final = rows["batch_and_whole_paper_retarget"]
    assert final["verified_reports"] == 2 and final["facts"]["data_drift"] == 0
    assert final["tools"].count("sciplot_study_propose") == 2
    assert rows["box_pin_spatial_revision"]["facts"]["box_pins_retired"] == 2
    final = rows["dirty_rheometer_records_and_relaxation"]
    assert (
        final["audited_panels"] == 5
        and final["attempts"] == [True]
        and not final.get("tool_errors")
    )
    assert final["facts"]["relaxation_points"] == 797 and final["facts"]["verified_subscript"]
    assert {"tail_detected", "cutoff_checked", "svg_audited"} <= set(final["events"])
    assert rows["raw_utf16_multiblock_rheometer"]["facts"]["headers"] == [26, 34, 42, 50]
    legend = rows["six_curve_ordered_palette_compact_legend"]["facts"]
    assert legend["series"] == 6 and legend["color_warnings"] == len(legend["color_review"])
    assert {mode for w in legend["color_review"] for mode in w["vision_modes"]} == {
        "tritanopia",
        "grayscale",
    }
    assert rows["group_meeting_png_and_onboarding"]["facts"]["dpi"] == 300
    meeting = rows["consolidate_three_group_meetings_to_paper"]
    assert meeting["facts"]["verified_cards"] == 3 and meeting["facts"]["data_drift"] == 0
    assert meeting["audited_panels"] == 5 and "inventory_verified" in meeting["events"]
    assert rows["workbench_palette_switch_roundtrip"]["facts"]["inherited_changed"] == 3
    assert result["token_and_latency_budget"]["legacy_43_payload_tokens"] == sum(
        r["payload_tokens"] for r in result["tasks"][:43]
    )
    assert not any(tmp_path.iterdir())


def test_no_false_positive_on_empty_suite():
    with pytest.raises(ValueError):
        agent_bench.report([])


def test_publication_cannot_substitute_for_a_correct_report(tmp_path, monkeypatch):
    from benchmarks.sciplot_bench import agent_extended as suite
    from sciplot_core.study import handle

    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "Study"
    with agent_bench.Renderer() as worker:
        agent_bench.seed(root, worker, "statistical_reporting_summary")
        text = handle(root, {"op": "statistical_summary"})["markdown"]
    suite.verify_report(text)
    for old, new in [
        (": n = 6", ": n = 5"),
        ("two-sided", "one-sided"),
        ("Mean ± SEM", "Mean ± SD"),
        ("grip slip", ""),
        ("JCPDS 04-0783", ""),
        ("3 literature points", "4 literature points"),
        ("In b, values", "In c, values"),
    ]:
        assert old in text
        with pytest.raises(AssertionError):
            suite.verify_report(text.replace(old, new))


def test_negative_control_needs_an_actual_rejection(tmp_path, monkeypatch):
    from benchmarks.sciplot_bench import agent_extended as suite

    monkeypatch.setenv("HOME", str(tmp_path))
    with agent_bench.Renderer() as worker:
        trial = agent_bench.Trial(tmp_path / "Study", worker, "composition_stacked_ribbons")
        trial.before = agent_bench.seed(trial.root, worker, trial.case)
        req = dict(kind="create", figures=[suite.parts(suite.DRAFT)])
        # An invalid schema is a real failed attempt, even before the expected rejection.
        with pytest.raises(ValueError):
            trial.call("study_propose", **req, unexpected=True)
        assert trial.row["attempts"] == [False] and "invalid_total_rejected" not in trial.events
        with pytest.raises(ValueError, match="composition_100"):
            trial.call("study_propose", **req)
        with pytest.raises(ValueError, match="composition_100"):
            trial.call("study_propose", **req)
        assert trial.row["attempts"] == [False, True, False]
        assert len(trial.row["tool_errors"]) == 2


@pytest.mark.parametrize("registered", [False, True])
def test_vertical_spans_need_real_endpoint_labels(tmp_path, monkeypatch, registered):
    from benchmarks.sciplot_bench import spatial_cases

    monkeypatch.setenv("HOME", str(tmp_path))

    def vertical(prompt, call):
        brief = call("study_brief")

        def propose(tool, **args):
            view = args["figures"][0]["views"][0]
            del view["orientation"]
            if registered:
                args["paper_config"] = dict(samples={s: {} for s in spatial_cases.SAMPLES[:4]})
            with pytest.raises(ValueError):
                call(tool, **args)
            view["endpoint_labels"] = "auto"
            return call(tool, **args)

        return spatial_cases.reference(spatial_cases.CLOUD, brief, propose)

    with agent_bench.Renderer() as worker:
        trial = agent_bench.Trial(tmp_path / "Study", worker, spatial_cases.CLOUD)
        row = trial.execute(vertical, len)
    assert row["completed"], row.get("failure")
    assert "endpoint_labels" in trial.events and row["attempts"] == [False, True]


def test_batch_drift_detects_unrequested_style_or_evidence_change():
    from copy import deepcopy
    from benchmarks.sciplot_bench.atlas_checks import check_local_edit

    mark = dict(style=dict(line_width_pt=0.8, color="#000000"))
    old = dict(
        declaration=dict(views=[dict(layers=[dict(marks=[mark])])]),
        datasets={"signal": [1, 3, 5]},
    )
    candidate = deepcopy(old)
    style = candidate["declaration"]["views"][0]["layers"][0]["marks"][0]["style"]
    style["line_width_pt"] = 1.2
    candidate["declaration"]["preference_origin"] = {"main": {"line_width_pt": "panel"}}
    drift = []
    check_local_edit(old, candidate, drift)
    assert not drift
    style["color"] = "#00ff00"
    with pytest.raises(ValueError, match="Unrequested"):
        check_local_edit(old, candidate, drift)
    style["color"] = "#000000"
    candidate["datasets"]["signal"].reverse()
    with pytest.raises(ValueError, match="Unrequested"):
        check_local_edit(old, candidate, drift)
    assert drift == ["batch_nontarget_change"] * 2


def test_wrong_error_cannot_count_as_a_planned_negative_control():
    from types import SimpleNamespace
    from benchmarks.sciplot_bench import atlas_checks, atlas_data

    for case, filename in ((atlas_data.ENERGY, "co2.csv"), (atlas_data.FLOW, "draft.csv")):
        trial = SimpleNamespace(case=case, events=set())
        assert not atlas_checks.expected_rejection(
            trial,
            {"figures": [{"source": f"prepared/{filename}"}]},
            {"structuredContent": {"message": "Unsupported field"}},
        )
        assert not trial.events


def test_live_gate_requires_complete_cohort_and_one_clean_records_submission():
    rows = [
        dict(
            case=k,
            unexpected_drift=[],
            completed=True,
            turns=1,
            attempts=[True],
            proposal_attempts=[True],
        )
        for k in agent_bench.TASKS
    ]
    result = dict(completion_rate=1, first_pass_rate=48 / 50)
    gate = agent_bench.live_gate
    assert gate(rows, result)
    assert not gate(rows[:-1], result)
    assert not gate(rows, dict(result, first_pass_rate=47 / 50)) and not gate(
        rows, dict(result, completion_rate=49 / 50)
    )
    for change in (
        dict(turns=2),
        dict(completed=False),
        dict(proposal_attempts=[False, True]),
        dict(tool_errors=["invalid"]),
        dict(unexpected_drift=["x"]),
    ):
        altered = [
            dict(r, **change) if r["case"] == agent_bench.rheometer.CASE else r for r in rows
        ]
        assert not gate(altered, result)
    assert not gate(
        [*rows[:-2], dict(rows[-2], unexpected_drift=["measurement"]), rows[-1]], result
    )


def test_synthetic_records_retain_source_crossings_and_status(tmp_path):
    import csv
    from benchmarks.sciplot_bench import rheometer as lab

    for path in ("raw", "prepared"):
        (tmp_path / path).mkdir()
    manifest = lab.seed(tmp_path)

    def read(path):
        with (tmp_path / path).open() as f:
            return list(csv.reader(f))

    raw = read("raw/runs.csv")
    clean = read("prepared/run-2.csv")[1:]
    draft = read("prepared/run-1.csv")[1:]
    freq = read("prepared/frequency.csv")[1:]
    assert len(freq) == 64 and len(clean) == 797 and len(draft) == 1040
    assert sum(row[-1] == "WMa" for row in freq) == 16
    for key, n in zip(lab.SAMPLES, lab.LENGTHS, strict=True):
        first = raw.index(["Specimen", key]) + 2
        assert raw[first : first + 16] == [r for r in freq if r[0] == key]
        start = raw.index(["Relaxation", key]) + 2
        source = raw[start : start + 260]
        rows = [r for r in clean if r[0] == key]
        assert rows == [r for r in draft if r[0] == key][:n]
        assert len(rows) == n
        assert [row[1] for row in rows] == [r[0] for r in source[:n]]
        assert all(float(r[1]) > 0 for r in source[: n - 1])
        if n < 260:
            assert float(source[n - 1][1]) < 0 and all(float(r[1]) < 0 for r in source[n:])
            assert [r for r in rows if r[3]] == [rows[-1]]
            assert rows[-1][3] == "zero" and float(rows[-1][2]) == 0
        else:
            assert float(source[-1][1]) > 0 and not any(r[3] for r in rows)
    assert lab.inputs(tmp_path) == manifest


def test_v6_requires_whole_cohort():
    assert len(agent_bench.TASKS) == 50
    assert list(agent_bench.TASKS)[42] == agent_bench.rheometer.CASE
    assert list(agent_bench.TASKS)[43:48] == [
        "raw_utf16_multiblock_rheometer",
        "six_curve_ordered_palette_compact_legend",
        "group_meeting_png_and_onboarding",
        "consolidate_three_group_meetings_to_paper",
        "workbench_palette_switch_roundtrip",
    ]


@pytest.mark.parametrize("defect", ["stick", "hidden", "wrong_x"])
def test_calibration_requires_a_visible_trace_on_the_supplied_abscissa(tmp_path, defect):
    from benchmarks.sciplot_bench import agent_cases

    layers = [dict(id="layer:main:" + key) for key in ("a", "b", "calibration")]
    line = layers[-1]
    line.update(binding_id="aux", marks=[dict(type="line")])
    cols = dict(x=dict(values=[0, 4, 10]), y=dict(values=[15, 17, 20]))
    source = dict(datasets=dict(a={}, b={}))
    panel = dict(
        name="Fig1a",
        datasets=dict(source["datasets"], aux=dict(columns=cols)),
        declaration=dict(views=[dict(layers=layers)]),
    )
    agent_cases.verify("calibration", tmp_path, source, set(), [panel])
    if defect == "stick":
        line["marks"][0]["type"] = "stick"
    elif defect == "hidden":
        line["visible"] = False
    else:
        cols["x"]["values"][1] = 6
    with pytest.raises(AssertionError):
        agent_cases.verify("calibration", tmp_path, source, set(), [panel])


def test_v7_width_contract_allows_only_the_specified_layer_and_origin():
    from copy import deepcopy
    from benchmarks.sciplot_bench.layer_contract import check_width

    def layer(key):
        return dict(
            id="layer:main:" + key,
            marks=[
                dict(type="point", style=dict(marker_size_pt=1.2)),
                dict(type="line", style=dict(line_width_pt=1.25, line_color="#111111")),
            ],
        )

    target = "layer:main:chosen"
    other = "layer:main:other"
    views = [dict(id="main", layers=[layer("other"), layer("chosen")])]
    origins = {"main": {"line_width_pt": "paper"}, target: {"marker.size_pt": "panel"}}
    old = dict(
        name="Plot",
        revision=3,
        datasets={"t": [1, 2, 3]},
        bindings={"x": "t"},
        statistics={"n": 3},
        sources=[{"row": 2}],
        spec=dict(views=deepcopy(views)),
        declaration=dict(views=views, preference_origin=origins),
    )
    before = [dict(deepcopy(old), name="Control"), old]

    def check(panels, width=1.6):
        check_width(before, panels, "Plot", target, width)

    expected = deepcopy(before)
    expected[1]["revision"] += 1
    expected[1]["declaration"]["preference_origin"][target]["line_width_pt"] = "panel"
    check(expected, 1.25)
    for field in ("spec", "declaration"):
        expected[1][field]["views"][0]["layers"][1]["marks"][1]["style"]["line_width_pt"] = 1.6
    check(expected)
    for damage in (
        lambda f: f["declaration"]["views"][0]["layers"][1]["marks"][1]["style"].update(
            line_color="#123456"
        ),
        lambda f: f["declaration"]["views"][0]["layers"][0]["marks"][1]["style"].update(
            line_width_pt=1.6
        ),
        lambda f: f["spec"]["views"][0]["layers"][1]["marks"][1]["style"].update(line_width_pt=1.7),
        lambda f: f["declaration"]["preference_origin"][target].pop("marker.size_pt"),
        lambda f: f["declaration"]["preference_origin"][target].pop("line_width_pt"),
        lambda f: f["declaration"]["preference_origin"][target].update(line_width_pt="paper"),
        lambda f: f["declaration"]["preference_origin"]["main"].update(line_width_pt="panel"),
        lambda f: f["declaration"]["preference_origin"].update({other: {"line_width_pt": "panel"}}),
        lambda f: f["datasets"]["t"].reverse(),
        lambda f: f["bindings"].update(x="z"),
        lambda f: f["sources"][0].update(row=3),
        lambda f: f["statistics"].update(n=4),
        lambda f: f.update(revision=5),
    ):
        invalid = deepcopy(expected)
        damage(invalid[1])
        with pytest.raises(ValueError, match="Unrequested"):
            check(invalid)
    invalid = deepcopy(expected)
    invalid[0]["declaration"]["preference_origin"]["main"]["line_width_pt"] = "panel"
    with pytest.raises(ValueError, match="Control"):
        check(invalid)
    with pytest.raises(ValueError, match="panel set"):
        check(expected[1:])
