"""A current measured peak blocks only changes to its exact original source."""

import json
from contextlib import closing

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.plot_engine.observed_peak_bindings import peak_anchors_for_sources, require_current_peak_sources
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle import project_file
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy, project_file_create_xy
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from test_figure_document import request_for_figure


def _refs(ref_x, ref_y):
    return {"id": "annotation:peak", "observed_peak": {"layer_id": "layer:modulus",
        "point_index": 2, "polarity": "maximum", "source": {"x": ref_x, "y": ref_y}}}


def test_peak_dependency_selects_original_version_and_source_id_not_digest_alone():
    a = {"source_id": "raw:A", "sha256": "a" * 64, "column_index": 0, "row_index": 4}
    b = {"source_id": "raw:B", "sha256": "a" * 64, "column_index": 1, "row_index": 4}
    annotations = [_refs(a, b), {"id": "annotation:unbound", "observed_peak": None}]
    expected = [{"annotation_id": "annotation:peak", "layer_id": "layer:modulus", "coordinates": {"x": a}}]
    assert peak_anchors_for_sources(annotations, [a]) == expected
    assert peak_anchors_for_sources(annotations, [{**a, "sha256": "b" * 64}]) == []
    assert peak_anchors_for_sources(annotations, [{**a, "source_id": "raw:independent"}]) == []
    assert peak_anchors_for_sources(annotations, [b]) == [{**expected[0], "coordinates": {"y": b}}]


def _observations(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Frequency,Modulus\nHz,Pa\n" + "".join(f"{index * 2},{y}\n" for index, y in enumerate(values)))
    return path


def _seed(root, source, key):
    root.mkdir()
    request = request_for_figure(root)
    request.update(idempotency_key=key, rule_id="ordinary_xy", storage="project_store_v2")
    original, = request["data_binding"]["data_sources"]
    original.update(path=str(source), sha256=file_sha256(source))
    original["table_selection"]["data_end_row"] = 7
    return request


@pytest.fixture
def peak_source_study(tmp_path, capsys):
    root = tmp_path.resolve()
    shared = _observations(root / "shared" / "Series.csv", (1, 4, 9, 3, 2))
    next_shared = _observations(root / "corrected" / "Series.csv", (1, 4, 6, 11, 2))
    independent = _observations(root / "independent" / "Series.csv", (1, 2, 5, 4, 2))
    next_independent = _observations(root / "independent-v2" / "Series.csv", (1, 2, 7, 4, 2))
    archive = root / "Peak study.sciplot"
    caps = capability_profile()
    one = project_file_create_xy(archive, _seed(root / "A", shared, "A"), capabilities=caps)
    two = project_file_append_xy(archive, _seed(root / "B", shared, "B"),
                                 expected_generation=one["generation"], capabilities=caps)
    separate = project_file_append_xy(archive, _seed(root / "C", independent, "C"),
                                      expected_generation=two["generation"], capabilities=caps)

    def cli(*args, succeeds=True):
        code = main([*map(str, args), "--json"])
        response = json.loads(capsys.readouterr().out)
        assert code == (0 if succeeds else 1), response
        return response

    def wire(name, value):
        path = root / (name + ".json")
        path.write_text(json.dumps(value))
        return path

    capture = {"mode": "plan", "paths": [str(next_shared)], "idempotency_key": "capture reviewed replacement",
               "expected_project_id": separate["project_id"], "expected_generation": separate["generation"]}
    plan = cli("project", "source-capture", archive, "--request", wire("capture", capture))
    assert cli("project", "source-capture", archive, "--request", wire("capture", plan["apply_request"]))["status"] == "saved"
    sources = cli("project", "sources", archive)["sources"]

    def select(path):
        entry, = [source for source in sources if source["sha256"] == file_sha256(path)]
        return {key: entry[key] for key in ("source_id", "sha256")}

    before = select(shared)
    after = select(next_shared)
    return archive, (one, two, separate), (shared, next_shared, independent, next_independent), (before, after), cli, wire


def _attach_real_peak(archive, member, cli, wire):
    """Drive the official peak observation then the reviewed annotation on the same archive."""
    plot = member["plot_id"]
    with closing(PlotService()) as service:
        opened = service.open(archive, plot)
        selection = {"target": "layer:modulus", "polarity": "maximum", "window": {"min": 0., "max": 10., "unit": "Hz"}}
        observation = service.open(archive, plot, description={"scope": "observed_peaks", "expected_project_id": opened["project_id"],
                                   "expected_revision": opened["revision_token"], **selection})
    candidate, = observation["candidates"]
    assert (candidate["x"], candidate["y"], candidate["point_index"]) == (4, 9, 2)
    intent = {"mode": "plan", "expected_project_id": opened["project_id"], "expected_generation": opened["generation"],
              "expected_revision": opened["revision_token"], "plot_id": plot, "base_revision": opened["revision"],
              "property": "annotation.peak", "target_id": "annotation:peak", "idempotency_key": "attach observed maximum",
              "value": {"op": "add", "selector": selection, "candidate_id": candidate["candidate_id"],
                        "text": "Measured maximum", "offset_mm": [3., 5.]}}
    before = archive.read_bytes()
    offered = cli("plot", "intent", archive, "--request", wire("review-peak", intent), "--direct")
    assert offered["status"] == "needs_review" and archive.read_bytes() == before
    assert offered["preview"]["sha256"] != offered["before_preview"]["sha256"]
    saved = cli("plot", "intent", archive, "--request", wire("review-peak", offered["apply_request"]), "--direct")
    assert saved["status"] == "saved" and saved["revision"] == opened["revision"] + 1
    return saved


@pytest.mark.comprehensive
def test_current_peak_blocks_single_and_shared_host_or_sealed_replacement(peak_source_study, monkeypatch):
    archive, (one, two, separate), files, (before, after), cli, wire = peak_source_study
    shared, next_shared, independent, next_independent = files
    setup = cli("project", "sources", archive)
    historical_plan = {"mode": "plan", "plot_id": one["plot_id"], "replace_layer": "layer:modulus",
                       "base_revision": one["revision"], "expected_generation": setup["generation"],
                       "x_column": 0, "y_column": 1, "archived_source": after}
    old_bytes = archive.read_bytes()
    old_plan = cli("plot", "replace-series-source", archive, "--request", wire("historical-plan", historical_plan), "--direct")
    assert old_plan["status"] == "ready" and archive.read_bytes() == old_bytes
    shared.unlink()
    independent.unlink()
    anchored = _attach_real_peak(archive, one, cli, wire)
    catalog = cli("project", "sources", archive)
    query = cli("project", "sources", archive, "--query", wire("usage", {**before, "usage": True}))
    usage = {row["plot_id"]: row for row in query["uses"]}
    assert set(usage) == {one["plot_id"], two["plot_id"]}
    anchor, = usage[one["plot_id"]]["peak_anchors"]
    assert anchor["layer_id"] == "layer:modulus" and set(anchor["coordinates"]) == {"x", "y"}
    assert "peak_anchors" not in usage[two["plot_id"]]

    frozen = archive.read_bytes()
    writes = []
    old_save = project_file.ProjectFileSession.save

    def count_save(session, **kwargs):
        writes.append(session.path)
        return old_save(session, **kwargs)

    monkeypatch.setattr(project_file.ProjectFileSession, "save", count_save)
    stale = cli("plot", "replace-series-source", archive, "--request", wire("stale", old_plan["apply_request"]),
                "--direct", succeeds=False)
    assert stale["reason_code"] == "project_file_series_revision_conflict" and archive.read_bytes() == frozen
    request = {"mode": "plan", "plot_id": one["plot_id"], "replace_layer": "layer:modulus",
               "base_revision": anchored["revision"], "expected_generation": catalog["generation"], "x_column": 0, "y_column": 1}
    group = {"expected_project_id": catalog["project_id"], "expected_generation": catalog["generation"],
             "shared_source": before, "idempotency_key": "do not carry over the old verified peak"}
    assert all(ref["sha256"] == before["sha256"] and ref["row_index"] == 4 for ref in anchor["coordinates"].values())
    variants = ({**request}, {**group, "mode": "plan"}, {**group, "mode": "review"})
    for draft in variants:
        for source in ({"source": str(next_shared)}, {"archived_source": after}):
            refused = cli("plot", "replace-series-source", archive, "--request", wire("correction", {**draft, **source}),
                          "--direct", succeeds=False)
            assert refused["reason_code"] == "project_file_peak_anchor_stale", refused
            assert refused["repair"]["annotation_ids"] == [anchor["annotation_id"]]
            assert refused["repair"]["peak_anchors"] == [anchor]
    assert archive.read_bytes() == frozen and not writes
    next_shared.unlink()

    # No fallback promotion: a different exact source and figure still use the ordinary native pipeline.
    another = {**request, "plot_id": separate["plot_id"], "base_revision": separate["revision"], "source": str(next_independent)}
    plan = cli("plot", "replace-series-source", archive, "--request", wire("ordinary", another), "--direct")
    assert plan["status"] == "ready" and archive.read_bytes() == frozen
    saved = cli("plot", "replace-series-source", archive, "--request", wire("ordinary", plan["apply_request"]), "--direct")
    assert saved["status"] == "saved" and writes == [archive]
    with project_file_figure(archive, one["plot_id"]) as (_, owner, unchanged):
        assert unchanged["revision"] == anchored["revision"]
        target = unchanged["scientific"]["data_sources"][0]
        patch = {"plot_id": one["plot_id"], "base_revision": unchanged["revision"], "idempotency_key": "expert-source-update",
                 "intent_class": "scientific", "changes": [{"op": "set", "target": ["source:" + target["source_id"]],
                                                           "property": "source.sha256", "value": after["sha256"]}]}
        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root), pytest.raises(EngineError, match="Remove that anchor") as error:
            prepare_current_update(root, unchanged, patch)
        assert error.value.reason_code == "project_file_peak_anchor_stale"
        require_current_peak_sources(unchanged, [target], replacement_sha256=before["sha256"])
    assert writes == [archive]
