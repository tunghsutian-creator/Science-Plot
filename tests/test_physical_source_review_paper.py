"""One native scientific receipt carries observed physical data into selected paper bindings."""

import csv

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from r10_native_cold_pair import _artifact_proof
from test_project_history_recovery_native import _page_item
from test_experiment_checkpoint_paper import checkpoint_request, make_checkpoint_paper


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples", [2, 8])
def test_checkpoint_proves_physical_regions_and_updates_only_selected_paper_pins(tmp_path, capsys, monkeypatch, samples):
    from time import monotonic

    fixture = make_checkpoint_paper(tmp_path, samples, capsys)
    archive, ids, cli, wire, _, fix, retest, fresh, frequency, old_source, old_strength = fixture
    request = checkpoint_request(fixture)

    def view(page):
        return cli("compose", "archive-inspect", archive, "--page", page)

    def correct(req):
        return cli("plot", "replace-series-source", archive, "--request", wire(req), "--direct")

    original = {page: view(page) for page in ("main", "si", "control")}
    selects = ("RunsB", "Repeat", "Retest", "DMA")
    request["page_rebinds"] = [{"expected_page": original["main"]["page_token"],
                              "panels": [{"panel_id": panel, "recipient_plot_id": ids[panel]} for panel in selects]}]
    before = file_sha256(archive)
    calls = []
    save = ProjectFileSession.save

    def counted(session, **options):
        calls.append(session.path)
        return save(session, **options)

    monkeypatch.setattr(ProjectFileSession, "save", counted)
    start = monotonic()
    review = correct(request)
    t_review = monotonic() - start
    assert not calls and file_sha256(archive) == before
    assert len([row for row in review["images"] if "before_preview" in row]) == 6
    witness = review["selection_witnesses"]
    covered_plots = {item["figure_id"] for item in witness}
    assert {ids[key] for key in ("RunsB", "RunsC", "Repeat", "DMA", "IR", "Retest")} <= covered_plots
    assert all(item["index_basis"] == "zero_based_end_exclusive" for item in witness)
    assert any(row["figure_id"] == ids["Retest"] and row["roles"]["sample"]["column_index"] == 0 for row in witness)
    by_panel = {(row["page_id"], row["panel_id"]): row for row in review["page_impact"]}
    assert {panel for (page, panel), row in by_panel.items() if page == "main" and row["action"] == "rebind"} == set(selects)
    assert by_panel["si", "IR"]["action"] == "retain_historical_pin"
    assert by_panel["control", "Control"]["action"] == "unchanged"
    assert all(by_panel["main", panel]["changed"]["scientific"] for panel in selects)
    assert all(by_panel["main", panel]["prospective_binding"]["revision"] == 1 for panel in selects)

    start = monotonic()
    approved = correct(review["apply_request"])
    t_save = monotonic() - start
    assert approved["saved"] and calls == [archive]
    assert correct({**review["apply_request"], "mode": "lookup"})["rebound_pages"] == approved["rebound_pages"]
    assert calls == [archive]
    current = view("main")
    assert current["revision"] == 1 and not current["source_issues"]
    for page in ("si", "control"):
        assert view(page)["page_token"]["member_sha256"] == original[page]["page_token"]["member_sha256"]

    selected_sha = {file_sha256(fix), file_sha256(retest)}
    for raw in (fix, retest, fresh, frequency):
        raw.unlink()
    archive = archive.rename(tmp_path / "reviewed-offline.sciplot")

    start = monotonic()
    output = tmp_path / "selected-paper"
    paper = tmp_path / "paper-review"
    release = {"version": 1, "mode": "review", "title": "Same named page current and retained",
               "project_file": str(archive), "expected_project_id": request["expected_project_id"], "out": str(output),
               "items": [_page_item(current["page_token"], "Selected_now"),
                         _page_item(original["main"]["page_token"], "Selected_then", policy="exact")]}
    pending = cli("task", "paper", "start", "--request", wire(release), "--paper-dir", paper)
    assert pending["status"] == "needs_review" and not output.exists()
    assert cli("task", "paper", "approve", paper, "--review-id", pending["review_id"])["status"] == "complete"
    assert len(_artifact_proof(output)) == 2

    def rows(label):
        data, = [item for item in output.glob("*.csv") if label in item.name.casefold()]
        with data.open(newline="") as stream:
            return list(csv.DictReader(stream))

    now, historic = rows("now"), rows("then")
    assert {row["source_sha256"] for row in now if row["source_sha256"]} == selected_sha
    assert {row["source_sha256"] for row in historic if row["source_sha256"]} == {old_source, old_strength}
    assert {(row["panel_id"], row["plot_revision"]) for row in now} == {(panel, "1") for panel in selects}
    assert {(row["panel_id"], row["plot_revision"]) for row in historic} == {(panel, "0") for panel in selects}
    values = {row["record"]: float(row["statistic_value"]) for row in now
              if row["panel_id"] == "Retest" and row["sample"] == "01" and row["record"] in {"mean", "sample_sd", "n"}}
    assert values == pytest.approx({"mean": 102, "sample_sd": 8**.5, "n": 2})
    with capsys.disabled():
        print(f"R12 physical+paper {samples}: native review {t_review:.3f}s; atomic save {t_save:.3f}s; current+old {monotonic() - start:.3f}s; rows {len(now)}/{len(historic)}")


@pytest.mark.comprehensive
def test_independent_replicate_batches_may_use_disjoint_columns_of_one_exact_original(tmp_path, capsys):
    from openpyxl import Workbook
    from test_project_history_recovery_native import _figure_item

    archive, ids, cli, wire, *_ = make_checkpoint_paper(tmp_path, 2, capsys)
    project = cli("project", "catalog", archive)
    incoming = tmp_path / "Run ledger.xlsx"
    book = Workbook()
    data = book.active
    data.title = "Two physical acquisitions"
    data.append(("Sample", "Strength (MPa)", "Strength (MPa)"))
    for cells in (("01", 15, 150), ("01", 17, 170), ("1", 30, 300), ("1", 34, 340)):
        data.append(cells)
    book.save(incoming)
    source_hash = file_sha256(incoming)
    selection = {"sheet": data.title, "header_rows": [0], "data_start_row": 1, "data_end_row": 5}
    first = {"kind": "new_runs", "plot_id": ids["Retest"], "base_revision": 0, "source": str(incoming),
             "table_selection": selection, "figure_id": "separate-one", "batch_id": "first",
             "role_columns": {"sample": 0, "value": 1}}
    second = {**first, "batch_id": "second", "figure_id": "separate-two", "role_columns": {"sample": 0, "value": 2}}
    request = {"mode": "review", "expected_project_id": project["project_id"], "expected_generation": project["generation"],
               "idempotency_key": "explicit disjoint original measurements"}
    pristine = file_sha256(archive)

    def review(ops, code=0):
        return cli("plot", "replace-series-source", archive, "--request", wire({**request, "operations": ops}),
                   "--direct", code=code)

    assert review([first, {key: value for key, value in second.items() if key != "role_columns"}], 1)[
        "reason_code"] == "batch_role_unresolved"
    assert review([first, {**second, "role_columns": first["role_columns"]}], 1)[
        "reason_code"] == "independent_batch_regions_overlap"
    assert review([first, {**second, "batch_id": first["batch_id"]}], 1)[
        "reason_code"] == "independent_batch_identity_required"
    pending = review([first, second])
    assert file_sha256(archive) == pristine and len(pending["images"]) == 2
    evidence = {item["batch_id"]: item for item in pending["selection_witnesses"]}
    assert list(evidence) == ["first", "second"]
    assert all(item["source"]["sha256"] == source_hash for item in evidence.values())
    assert [item["roles"]["value"]["column_index"] for item in evidence.values()] == [1, 2]
    assert [item["alternatives"]["value"][0]["column_index"] for item in evidence.values()] == [2, 1]

    saved = cli("plot", "replace-series-source", archive, "--request", wire(pending["apply_request"]), "--direct")
    assert saved["saved"] and len(saved["created"]) == 2
    incoming.unlink()
    moved = archive.rename(tmp_path / "later.sciplot")
    output, state = tmp_path / "Release", tmp_path / "Approval"
    paper = {"version": 1, "mode": "review", "title": "Two disjoint views of original", "project_file": str(moved),
             "expected_project_id": project["project_id"], "out": str(output),
             "items": [_figure_item(token, n) for token, n in zip(saved["created"], ("One", "Two"), strict=True)]}
    waiting = cli("task", "paper", "start", "--request", wire(paper), "--paper-dir", state)
    assert cli("task", "paper", "approve", state, "--review-id", waiting["review_id"])["status"] == "complete"
    assert len(_artifact_proof(output)) == 2
    for name, expected in (("one", {15., 17., 30., 34.}), ("two", {150., 170., 300., 340.})):
        file, = [file for file in output.glob("*.csv") if name in file.stem.casefold()]
        with file.open(newline="") as stream:
            rows = [row for row in csv.DictReader(stream) if row["record"] == "replicate"]
        assert {float(row["raw_value"]) for row in rows} == expected
        assert {row["sample"] for row in rows} == {"01", "1"}
        assert {row["source_sha256"] for row in rows} == {source_hash}
