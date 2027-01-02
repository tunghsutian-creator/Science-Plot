"""Exercise the public compact transport against the original sealed review receipts."""

import json

import pytest

from benchmarks.sciplot_bench.agent_cases import seed
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import Study, handle, mcp, proposals, app_resource

pytestmark = pytest.mark.usefixtures("study_home")


def call(root, worker, tool, **args):
    response = mcp.call(root, worker, dict(name="sciplot_" + tool, arguments=args))
    assert not response["isError"], response
    return response["structuredContent"], json.loads(response["content"][0]["text"])


def test_inspect_scope_and_pin_projection(tmp_path):
    root = tmp_path / "study"
    with Renderer() as worker:
        seed(root, worker, "pin")
        brief, text = call(root, worker, "study_brief")
        assert text["context"]["panel_pins"] == brief["context"]["panel_pins"]
        pin = brief["context"]["panel_pins"]["Fig1a"][0]["resolved_target"]
        config = pin["config"]
        assert config["placement"]["box_mm"] == [81, 40, 48, 26]
        assert set(config["children"]["layers"]) == {
            f"layer:bar:{mark}-{sample}" for mark in ["points", "bars"] for sample in "AB"
        }
        assert not {"axes", "layers", "decorations", "bindings"} & config.keys()

        def inspect(**options):
            return call(root, worker, "panel_inspect", panel="Fig1a", **options)[0]

        compact, text = call(root, worker, "panel_inspect", panel="Fig1a")
        assert text["targets"] == compact["targets"]
        assert "other_targets" not in text
        assert compact["views"]["view:bar"]["parent_view"] == "main"
        assert compact["axes"]["axis:main:x"]["domain"] == [-0.5, 10.5]
        assert compact["layers"]["layer:main:a"]["sample_id"] == "A"
        assert "pins" not in compact and "properties" not in compact
        assert inspect(target="view:bar")["config"] == config
        assert inspect(target="axis:bar:y")["config"]["limits"] == [0, 10]
        prefix = inspect(target="layer:bar:bars-")
        assert set(prefix["configs"]) == {"layer:bar:bars-A", "layer:bar:bars-B"}
        for item in prefix["configs"].values():
            assert item["errorbar.color"] == "#222222"
            assert not {"dataset_id", "scale_id", "mappings", "binding_id"} & item.keys()
        assert "layer:main:a" not in json.dumps(prefix)
        detail, text = call(root, worker, "panel_inspect", panel="Fig1a", detail="full")
        assert text == detail and "key_style" in text["layers"]["layer:main:a"]
        assert text["pins"] == brief["context"]["panel_pins"]["Fig1a"]
        assert "projection" in text and "soft_warnings" in text
        full, text = call(
            root, worker, "panel_inspect", panel="Fig1a", detail="full", target="view:bar"
        )
        assert text == full
        assert full["pins"][0]["resolved_target"] == pin and "layer:main:a" not in json.dumps(full)
        assert inspect(detail="full")["properties"]["panel.size"] == "150x85"
        with pytest.raises(ValueError, match="target"):
            handle(root, dict(op="inspect", panel="Fig1a", target="layr:main:"))
        assert handle(root, dict(op="inspect", panel="Fig1a", full=True))["datasets"]


def test_mcp_proof_does_not_duplicate_resolved_axes_or_swallow_drift(tmp_path):
    root = tmp_path / "study"
    with Renderer() as worker:
        seed(root, worker, "axes")
        change = dict(target="axis:main:x", set=dict(limits=[0, 12], ticks=[0, 3, 6, 9, 12]))
        result, text = call(
            root, worker, "study_propose", kind="adjust", panel="Fig1a", ops=[change]
        )
        proof = result["invariance_report"]["Fig1a"]
        assert [d["property"] for d in proof["modified"]] == ["limits", "ticks"]
        assert proof["modified"][0]["after"] == [0, 12]
        assert proof["preserved"]["axes"] == "1/1" and proof["preserved"]["data_unchanged"]
        assert "unexpected_drift" not in proof and "resolved_axis" not in json.dumps(text)
        assert "highlight_boxes_mm" not in text["invariance_report"]["Fig1a"]
        study = Study(root)
        sealed = proposals.load(study, result["proposal_id"])["invariance_report"]["Fig1a"]
        assert sealed["checks"] and sealed["highlight_boxes_mm"] and sealed["data_sha256"]
        assert (
            app_resource.view(study)["reviews"][0]["panels"]["Fig1a"]["invariance_report"] == sealed
        )
        handle(root, dict(op="reject", proposal_id=result["proposal_id"]))
        drift, body = call(
            root,
            worker,
            "study_propose",
            kind="adjust",
            panel="Fig1a",
            patch={"panel.size": "180x85"},
        )
        for channel in (body, drift):
            assert channel["invariance_report"]["Fig1a"]["unexpected_drift"]


def test_revision_queue_text_preserves_instructions_and_resolvable_ids(tmp_path):
    root = tmp_path / "study"
    with Renderer() as worker:
        seed(root, worker, "pin")
        receipt, text = call(root, worker, "study_brief", scope="revision_queue")
        pin, note = [result["revision_queue"][0]["pins"][0] for result in (receipt, text)]
        assert pin["resolved_target"]["config"]["placement"]["box_mm"] == [81, 40, 48, 26]
        assert "config" not in note["resolved_target"]
        assert note["resolved_target"]["target"] == pin["resolved_target"]["target"]
        for key in ("id", "text", "target", "at_mm"):
            assert note[key] == pin[key]


def test_milestone_summary_keeps_both_measurements_and_their_scope():
    from sciplot_core.study.mcp_results import milestone_summary

    before = dict(
        scope="specimens",
        n=5,
        mean=12,
        unit="MPa",
        error_definition="SD",
        sd=2,
        values_sha256="a" * 64,
    )
    row = dict(
        panel="A",
        sample_id="foam",
        before=before,
        after=dict(before, mean=14, values_sha256="b" * 64),
    )
    delta = milestone_summary(dict(numeric_shifts=[row], sample_diff=[]))
    [item] = delta["numeric_shifts"]
    assert item["before"]["scope"] == "specimens" and item["after"]["mean"] == 14
    assert item["before"]["mean"] == 12 and item["after"]["unit"] == "MPa"
    assert "values_sha256" not in item["after"] and row["after"]["values_sha256"] == "b" * 64


def test_sparse_focus_keeps_counts_locks_and_selected_candidate(tmp_path):
    paper = Study(tmp_path)
    paper.init("Draft")
    data, short = call(tmp_path, None, "study_brief")
    assert data["locked_panels"] == data["drift"] == data["pending_proposals"] == []
    assert data["generation"] is short["generation"] is None
    assert data["current_export"] is short["current_export"] is False
    assert data["context"] == dict(selected_panel=None, selected_proposal=None)
    assert short["pending_proposal_count"] == 0
    assert data["stale_proposal_count"] == data["actionable_proposal_count"] == 0
    assert "stale_proposal_count" not in short
    full, _ = call(tmp_path, None, "study_brief", scope="full")
    assert full["context"]["panel_pins"] == {}
    assert data["soft_warnings"] == full["soft_warnings"] == {}
    source = "prepared/signal.csv"
    (tmp_path / source).write_text("Time (s),Signal (mV)\n0,1\n1,4\n2,2\n")
    args = dict(
        kind="create",
        figures=[dict(name="Trace", rule_id="ordinary_xy", source=source, x=0, y=1, marks="line")],
    )
    with Renderer() as worker:
        check, text = call(tmp_path, worker, "study_preflight", **args, measure=True)
        assert check["measured"] == text["measured"] == ["Trace"]
        assert not list(paper.proposals.iterdir())
        draft, text = call(tmp_path, worker, "study_propose", **args)
    key = draft["proposal_id"]
    assert key == text["proposal_id"] and text["status"] == "pending"
    assert draft["app"] == dict(paper=str(paper.root))
    assert draft["soft_warnings"] == {}
    assert draft["panels"] == list(text["size_mm"]) == ["Trace"]
    assert text["size_mm"]["Trace"] == "60x55"
    paper.focus(dict(selected_proposal=key))
    data, short = call(tmp_path, None, "study_brief")
    for channel in data, short:
        assert channel["context"]["selected_proposal"] == key
        assert channel["pending_proposals"][0]["proposal_id"] == key
        assert channel["pending_proposal_count"] == channel["actionable_proposal_count"] == 1
        assert channel["stale_proposal_count"] == 0
    assert not paper.file.exists()


def test_text_target_order_and_sparse_after_sizes_are_unambiguous(tmp_path):
    from sciplot_core.study.mcp_results import panel_answer, review_answer

    addresses = ["layer:v:b", "axis:v:x", "layer:v:a"]
    result = panel_answer(
        dict(
            targets=addresses,
            layers={
                f"layer:v:{k}": dict(label=k, sample_id=k, marks=["line"], visible=k == "a")
                for k in "ab"
            },
            axes={
                "axis:v:y": dict(label="Y", scale="linear", domain=[0, 1], direction="descending")
            },
        )
    )
    text = json.loads(result["content"][0]["text"])
    assert text["targets"] == addresses and list(text["axes"]) == ["axis:v:y"]
    assert [text["layers"][t][1] for t in addresses if t.startswith("layer:")] == ["b", "a"]
    assert text["hidden_layers"] == ["layer:v:b"]
    assert text["descending_axes"] == ["axis:v:y"]
    mixed = dict(
        proposal_id="id",
        status="pending",
        panels=["A", "B"],
        size_mm={"B": "60x55"},
        preview_error="Read the candidate",
        review_panels=["C"],
    )
    assert json.loads(review_answer(mixed)["content"][0]["text"]) == mixed


def test_text_clone_retains_slot_evidence_and_projection(tmp_path):
    root = tmp_path / "study"
    with Renderer() as worker:
        seed(root, worker, "pin")
        data, short = call(root, worker, "panel_recipe", panel="Fig1a")
    assert data["binding_slots"] == short["binding_slots"]
    assert data["views"][1]["projection"] == short["views"][1]["projection"]
    assert "journal_profile" in data and "journal_profile" not in short
    assert data["views"][0]["axes"] and "axes" not in short["views"][0]


def test_palette_mark_addresses_preserve_every_color_without_mutating_source():
    from sciplot_core.study.mcp_results import warning_summary

    rows = [
        dict(
            code="off_palette_color",
            layer_id="layer:main:a",
            mark_id="layer:main:a:line:0",
            channels=["line_color"],
            color="#454545",
            palette_id="custom",
        )
    ]
    [single] = warning_summary({"Plot": rows})["Plot"]
    assert single["layers"] == ["layer:main:a"]
    rows.append(dict(rows[0], layer_id="layer:main:b", mark_id="layer:main:b:line:0"))
    [summary] = warning_summary({"Plot": rows}, compact=True)["Plot"]
    assert summary["mark_count"] == 2 and "panel_inspect" in summary["message"]
    [warning] = warning_summary({"Plot": rows})["Plot"]
    assert warning["marks"] == {f"layer:main:{k}:line:0": {"line_color": "#454545"} for k in "ab"}
    assert "layers" not in warning
    assert rows[0]["layer_id"] == "layer:main:a"
    rows[0]["mark_id"] = "imported"
    [legacy] = warning_summary({"Plot": rows})["Plot"]
    assert legacy["layers"] == ["layer:main:a", "layer:main:b"]
    assert legacy["marks"]["imported"] == {"line_color": "#454545"}


def test_text_table_evidence_preserves_negative_answers_and_selection_counts(tmp_path):
    from openpyxl import Workbook

    root = tmp_path / "tables"
    handle(root, dict(op="init"))
    path = root / "prepared/data.xlsx"
    book = Workbook()
    book.active.title = "Scan"
    for row in (["Time", "Stress"], [1, -2], [2, 0], [3, 1]):
        book.active.append(row)
    book.create_sheet("Other").append(["Other"])
    book.save(path)
    data, text = call(root, None, "table_inspect", source="prepared/data.xlsx")
    assert text["sheet_rows"] == data["sheet_rows"] == {"Scan": 4, "Other": 1}
    data, text = call(root, None, "table_inspect", source="prepared/data.xlsx", sheet="Scan")
    assert [c["all_positive"] for c in text["columns"]] == [True, False]
    assert text["columns"][1]["unit_candidates"] == data["columns"][1]["unit_candidates"]
