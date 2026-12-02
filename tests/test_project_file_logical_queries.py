"""Real archived queries use visible science without unused physical work."""
from contextlib import contextmanager
import csv
import json
from pathlib import Path
import shutil

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.archive_source_data import _figure_rows
from sciplot_core.panel_assembly.service import compose
from sciplot_core.project_lifecycle import project_file_sources
from sciplot_core.project_lifecycle.project_file_frequency_trace import FrequencyTraceReader, read_frequency_page
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store import member_observation, projection
from sciplot_core.task_control import start_task
from test_rheology_mean_suite_publication import _mean_input


@pytest.fixture
def study(tmp_path):
    raw, originals = _mean_input(tmp_path)
    digests = {item.name: file_sha256(item) for item in originals}
    local = tmp_path / "Rheology.sciplot"
    start_task({"version": 1, "action": "create", "source": str(raw), "rule_id": "rheology_frequency_sweep",
                "project_file": str(local)}, task_dir=tmp_path / "direct")
    shutil.rmtree(raw)
    moved = local.rename(tmp_path / "Portable study.sciplot")
    return moved, digests


@pytest.mark.comprehensive
def test_public_logical_queries_do_not_scan_or_restore_physical_projection(study, tmp_path, capfd, monkeypatch):
    archive, digests = study

    def cli(*args, ok=True):
        status = main([*map(str, args), "--json"])
        result = json.loads(capfd.readouterr().out)
        assert status == (0 if ok else 1), result
        return result

    def wire(name, payload):
        file = tmp_path / f"{name}.json"
        file.write_text(json.dumps(payload))
        return file

    # Make a real saved historical revision before observing the closed file.
    index = cli("project", "catalog", archive)
    plot = index["items"][0]["plot_id"]
    opened = cli("plot", "open", archive, "--figure", plot, "--direct")
    review = cli("plot", "intent", archive, "--request", wire("review", {
        "mode": "plan", "plot_id": plot, "base_revision": 0, "expected_project_id": index["project_id"],
        "expected_revision": opened["revision_token"], "idempotency_key": "label",
        "property": "axis.label", "target_id": "axis:x", "value": "Angular frequency (rad/s)"}), "--direct")
    assert cli("plot", "intent", archive, "--request", wire("save", review["apply_request"]), "--direct")["revision"] == 1
    fingerprint = file_sha256(archive), archive.stat().st_ino

    def must_not_project(*_args, **_kwargs):
        pytest.fail("A sealed logical observation asked for the private physical projection.")

    with monkeypatch.context() as read_only:
        read_only.setattr(member_observation, "_projection", must_not_project)
        read_only.setattr(projection, "install", must_not_project)
        assert cli("project", "catalog", archive)["items"][0]["plot_id"] == plot
        current = cli("plot", "open", archive, "--figure", plot, "--direct")
        assert current["revision"] == 1
        source_catalog = cli("project", "sources", archive)
        assert {row["file_name"]: row["sha256"] for row in source_catalog["sources"]} == digests
        assert source_catalog["generation"] == current["generation"]
        selected = source_catalog["sources"][0]
        exact_source = {key: selected[key] for key in ("source_id", "sha256")}
        usage = cli("project", "sources", archive, "--query", wire("usage", {**exact_source, "usage": True}))
        assert len(usage["uses"]) == 4 and usage["sha256"] == selected["sha256"]
        history = cli("plot", "rollback", archive, "--request", wire("history", {
            "mode": "history", "plot_id": plot, "expected_project_id": opened["project_id"]}), "--direct")
        assert history["history"][0]["revision_token"] == opened["revision_token"]
        target = "layer:response:0"
        pins = ["--project-id", opened["project_id"], "--revision-token", wire("r0", opened["revision_token"])]
        base = ["plot", "open", archive, "--figure", plot, "--target-id", target, "--direct", *pins]
        trace = cli(*base, "--scope", "curve_trace", "--point-start", 0, "--point-end", 3)
        terminal = cli(*base, "--scope", "frequency_terminal")
        assert trace["observation_revision"]["revision"] == 0
        assert trace["current_revision"]["revision"] == 1
        assert trace["first"]["contributor_count"] == terminal["endpoint"]["n"] == 2
        assert terminal["endpoint"]["y"] == trace["first"]["mapped"]["y"] == 565.
        assert {row["sha256"] for row in terminal["endpoint"]["members"]} == set(digests.values())
        bad = cli(*base, "--scope", "curve_trace", "--point-start", 15, "--point-end", 20, ok=False)
        assert bad["reason_code"] == "project_file_curve_trace_range_invalid"
        with project_file_figure(archive, plot, exact_plot_id=True, logical=True) as (session, owner, document):
            assert session.store.observation_only
            final = read_frequency_page(session, owner, document, target=target, point_start=15, page_size=20)
            assert [row["point_index"] for row in final["points"]] == [15]
    assert (file_sha256(archive), archive.stat().st_ino) == fingerprint

    original = project_file_sources.archived_source

    @contextmanager
    def selected_table(session, *args):
        # Parsing the retained physical file intentionally stays on the old route.
        assert not session.store.observation_only
        with original(session, *args) as result:
            yield result

    monkeypatch.setattr(project_file_sources, "archived_source", selected_table)
    table = cli("project", "sources", archive, "--query", wire("table", exact_source))
    assert table["sha256"] == selected["sha256"] and table["tables"][0]["sheet"] is None
    assert (file_sha256(archive), archive.stat().st_ino) == fingerprint


@pytest.mark.comprehensive
def test_real_paper_keeps_frequency_placeholders_without_discarding_contributor_rows(study, tmp_path, monkeypatch):
    archive, _ = study
    from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog

    catalog = project_file_catalog(archive)
    selected = catalog["items"][:2]
    base = {"project_file": str(archive), "expected_project_id": catalog["project_id"], "page_id": "rheology"}
    operations = [{"op": "create_page", "name": "Rheology", "rows": 1, "columns": 2, "width_mm": 208, "height_mm": 90}]
    operations += [{"op": "add_figure", "id": item["figure_id"], "row": 0, "column": column,
                    "plot_id": item["plot_id"], "expected_plot_revision": 0} for column, item in enumerate(selected)]
    compose({**base, "action": "archive-apply", "expected_revision": None, "operations": operations})
    fence = file_sha256(archive), archive.stat().st_ino
    counts = {"readers": 0, "proved": 0}
    make_reader, read_curve = FrequencyTraceReader.__init__, FrequencyTraceReader.curve

    def count_reader(self, *args):
        counts["readers"] += 1
        return make_reader(self, *args)

    def checked_curve(self, *args):
        curve = read_curve(self, *args)
        verify = curve.verify_points

        def never_project(_index):
            pytest.fail("A page placeholder allocated a full frequency contributor row.")

        def count_proof():
            counts["proved"] += len(curve.x)
            verify()

        curve.point, curve.verify_points = never_project, count_proof
        return curve

    monkeypatch.setattr(FrequencyTraceReader, "__init__", count_reader)
    monkeypatch.setattr(FrequencyTraceReader, "curve", checked_curve)
    output = tmp_path / "Page"
    compose({**base, "action": "archive-export-source-data", "expected_revision": 0, "out": str(output),
             "formats": ["pdf", "source_data"]})
    with next(output.glob("*.csv")).open() as stream:
        rows = list(csv.DictReader(stream))
    assert sum(row["record"] == "missing_source_data" for row in rows) == 6
    assert all("Use the selected standalone frequency figure" in row["notes"] for row in rows
               if row["record"] == "missing_source_data")
    assert counts == {"readers": 2, "proved": 96}
    import pymupdf

    with pymupdf.open(next(output.glob("*.pdf"))) as pdf:
        assert len(pdf[0].get_drawings()) > 20
    assert (file_sha256(archive), archive.stat().st_ino) == fence

    read_replicate = FrequencyTraceReader._replicate

    def mismatched_midpoint(self, *args):
        replicate = read_replicate(self, *args)
        del replicate.observations[sorted(replicate.observations)[len(replicate.observations) // 2]]
        return replicate

    # Inject a concrete broken retained link after proof load, not a generic
    # unsupported descriptor. The midpoint is neither the first nor last point.
    monkeypatch.setattr(FrequencyTraceReader, "_replicate", mismatched_midpoint)
    with project_file_figure(archive, selected[0]["plot_id"], exact_plot_id=True, logical=True) as (session, owner, doc):
        unavailable = list(_figure_rows(session, owner, doc, {}))
    assert len(unavailable) == 3 and all(row["notes"].startswith("No exact stored") for row in unavailable)
    assert (file_sha256(archive), archive.stat().st_ino) == fence
