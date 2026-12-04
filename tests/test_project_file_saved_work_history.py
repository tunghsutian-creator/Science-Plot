"""Retained page source discovery preserves the exact archived revision."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path

import pytest

from sciplot_core.native_process import PersistentWorker
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import create_project_file
from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
from sciplot_core.project_lifecycle.project_file_source_usage import find_portable_history, read_portable_history_bindings
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_store.io import STORE

from test_archive_saved_page_selection import _page
from test_project_file_append import _ordinary_request
from test_project_file_save_as import _cli


@pytest.fixture
def saved_source_history(tmp_path):
    folder = tmp_path.resolve()
    original = folder / "Runs.csv"
    chosen = b"Temperature,Heat Flow\nC,W/g\nE1,E1\n0,.31\n5,.5\n5,\n10,.15\n"
    original.write_bytes(chosen)
    corrected = folder / "Corrected Runs.csv"
    corrected.write_bytes(chosen.replace(b".31", b".76"))
    path = folder / "Figure project.sciplot"
    created = project_file_create_xy(path, _ordinary_request(original), capabilities=COMPATIBILITY_CAPABILITIES)
    plot = created["plot_id"]
    _page([plot, plot], "article", path)
    _page([plot], "original-supplement", path)
    with closing(PlotService()) as service:
        opened = service.open(path, plot)
    layer, = [key for key, target in opened["edit_targets"].items() if target["kind"] == "layer"]
    request = folder / "replace.json"
    request.write_text(json.dumps({"mode": "plan", "plot_id": plot, "base_revision": 0,
        "expected_generation": opened["generation"], "source": str(corrected), "x_column": 0, "y_column": 1,
        "replace_layer": layer}))
    planned = _cli("plot", "replace-series-source", path, "--request", request, "--direct")
    request.write_text(json.dumps(planned["apply_request"]))
    applied = _cli("plot", "replace-series-source", path, "--request", request, "--direct")
    assert applied["revision"] == 1
    moved = path.rename(folder / "Moved original.sciplot")
    original.unlink()
    corrected.unlink()
    return moved, plot, original, sha256(chosen).hexdigest(), layer


@pytest.mark.comprehensive
def test_saved_work_history_only_observes_verified_earlier_page_pin(saved_source_history, monkeypatch):
    path, plot_id, original, old_sha, layer = saved_source_history
    before = path.read_bytes(), path.stat().st_ino

    def no_native(*_args, **_kwargs):
        pytest.fail("Finding a saved source must not redraw it.")

    monkeypatch.setattr(PersistentWorker, "run", no_native)
    with project_file_figure(path, plot_id, logical=True) as (session, owner, current):
        assert current["revision"] == 1
        bindings = read_portable_history_bindings(session)
        [bound] = bindings[plot_id]
        assert bound["revision"] == 0  # 3 panels in 2 saved pages, but one exact history witness.
        snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
        [identity] = [key for key, versions in snapshot["sources"].items() if old_sha in versions]
        calls = []

        def match(document):
            calls.append(document["revision"])
            return [{"source_id": identity, "source_alias": spec["source_id"], "recorded_source": str(original),
                     "sha256": old_sha, "source_relation": "recorded_offline"}
                    for spec in document["scientific"]["data_sources"]
                    if (spec["path"], spec["sha256"]) == (str(original), old_sha)]

        with session.store._validation_window():
            [(document, matches)] = find_portable_history(session, owner, current, bindings=bindings[plot_id], match_sources=match)
            assert calls == [0] and len(matches) == 1 and matches[0]["sha256"] == old_sha
            assert find_portable_history(session, owner, current, bindings=bindings[plot_id],
                                         match_sources=lambda _document: []) == []
            forged = matches[0] | {"source_id": "0"*32}
            with pytest.raises(EngineError) as rejected:
                find_portable_history(session, owner, current, bindings=bindings[plot_id],
                                      match_sources=lambda _document: [forged])
        assert rejected.value.reason_code == "project_file_saved_work_history_unavailable"
        token = RevisionToken.of(document).to_payload()
        project_id = session.project_id

    request = path.parent / "historical pin.json"
    request.write_text(json.dumps(token))
    opened = _cli("plot", "open", path, "--figure", plot_id, "--scope", "summary", "--project-id",
                  project_id, "--revision-token", request, "--direct")
    assert opened["observation_revision"] == token and opened["current_revision"]["revision"] == 1
    trace = _cli("plot", "open", path, "--figure", plot_id, "--scope", "curve_trace", "--target-id", layer,
                 "--project-id", project_id, "--revision-token", request, "--point-start", 0, "--point-end", 4, "--direct")
    assert trace["coordinates"]["y"]["original"]["sha256"] == old_sha
    assert [item["original"]["x"]["value"] for item in trace["points"]] == [0., 5., 5., 10.]
    assert [item["original"]["y"]["value"] for item in trace["points"]] == [.31, .5, None, .15]
    assert (path.read_bytes(), path.stat().st_ino) == before


@pytest.mark.comprehensive
def test_saved_work_history_refuses_absent_archived_ir(saved_source_history, monkeypatch):
    path, plot_id, original, old_sha, _ = saved_source_history
    before = path.read_bytes(), path.stat().st_ino
    damaged = path.with_name("No historical IR.sciplot")
    unbound = path.with_name("No historical envelope.sciplot")
    with project_file_figure(path, plot_id) as (session, owner, _current):
        with owner.query_scope(owner.attachment.root):
            envelope = owner.load_revision(owner.attachment.root, 0)
        ir_path = Path(envelope["binding"]["ir_path"])
        ir_member = ir_path.relative_to(session.store.root / STORE).as_posix()
        assert ir_path.is_file()
        ir_path.unlink()
        create_project_file(damaged, session.store, expected_generation=session.opened_generation)
        # The second copy also lacks the authoritative revision, while its page still pins it.
        member = owner.attachment.logical(owner.attachment.root / "revisions" / "00000000.json")
        observed = session.store.observe_members((member,), generation=session.opened_generation, projection=False)
        session.store.reserve("remove-history-envelope", "fixture", expected_generation=session.opened_generation,
                              read_set={member: observed.selected["files"][member]["sha256"]}, write_set=[member])
        session.store.publish("remove-history-envelope", "fixture", writes={member: None}, result={})
        create_project_file(unbound, session.store, expected_generation=session.store.snapshot()["generation"])
    snapshots = {copy: (copy.read_bytes(), copy.stat().st_ino) for copy in (damaged, unbound)}

    def no_native(*_args, **_kwargs):
        pytest.fail("Missing historical evidence must not trigger a repaint.")

    monkeypatch.setattr(PersistentWorker, "run", no_native)
    with project_file_figure(damaged, plot_id, logical=True) as (session, owner, current):
        bindings = read_portable_history_bindings(session)[plot_id]
        assert ir_member not in session.opened_member_hashes()
        old = session.store.observe_members(projection=False).selected
        [identity] = [key for key, versions in old["sources"].items() if old_sha in versions]
        assert find_portable_history(session, owner, current, bindings=bindings,
                                     match_sources=lambda _document: []) == []
        def match(document):
            single, = document["scientific"]["data_sources"]
            return [{"source_id": identity, "source_alias": single["source_id"],
                     "recorded_source": str(original), "sha256": old_sha, "source_relation":"recorded_offline"}]
        [(document, matches)] = find_portable_history(session, owner, current, bindings=bindings, match_sources=match)
        assert RevisionToken.of(document) == RevisionToken.of(envelope["document"])
        assert document["revision"] == 0 and document["scientific_hash"] != current["scientific_hash"]
        assert document["scientific"] == envelope["document"]["scientific"] and matches == match(document)
        assert [row["sha256"] for row in document["scientific"]["data_sources"]] == [old_sha]

    with project_file_figure(unbound, plot_id, logical=True) as (session, owner, current):
        assert ir_member not in session.opened_member_hashes() and member not in session.opened_member_hashes()
        assert read_portable_history_bindings(session)[plot_id] == bindings
        with pytest.raises(EngineError) as rejected:
            find_portable_history(session, owner, current, bindings=bindings, match_sources=match)
    assert rejected.value.reason_code == "project_file_saved_work_history_unavailable"
    assert (path.read_bytes(), path.stat().st_ino) == before
    assert all((copy.read_bytes(), copy.stat().st_ino) == frozen for copy, frozen in snapshots.items())
