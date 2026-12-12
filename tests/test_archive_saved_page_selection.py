"""Observe exact saved page/plot bindings without projecting a working project."""
from collections import Counter
from contextlib import closing
from pathlib import Path

from PIL import Image
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly import archive, archive_selection
from sciplot_core.panel_assembly.archive_assets import asset_member_name
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.schema import ARCHIVE_PAGE_PREFIX
from sciplot_core.panel_assembly.service import compose
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.project_file import create_project_file
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store import member_observation, projection
from sciplot_core.project_store.repository import FileProjectStore
from test_project_file_observed_peaks import _named


def _page(figures, page_id, path, asset=None):
    return compose({"action": "archive-apply", "project_file": str(path), "page_id": page_id,
                    "expected_revision": None,
                    "operations": [{"op": "create_page", "name": page_id, "rows": 1,
                                    "columns": len(figures) + int(asset is not None), "width_mm": 250, "height_mm": 92},
                                   *[{"op": "add_figure", "id": f"curve:{i}", "row": 0, "column": i, "plot_id": plot}
                                     for i, plot in enumerate(figures)], *([{"op": "add_asset", "id": "image:0",
                                       "row": 0, "column": len(figures), "source": {"kind": "archive_asset_import",
                                        "binding": {"path": str(asset), "expected_sha256": file_sha256(asset)}}}
                                       ] if asset is not None else [])]})


def _read(path, page, generation, **updates):
    return {"project_file": str(path), "expected_project_id": page["project_id"], "page_id": page["page_id"],
            "expected_generation": generation, "expected_revision": page["revision"], **updates}


def _observe_calls(monkeypatch):
    calls = Counter()
    old = FileProjectStore.observe_members
    heads = archive_selection.saved_project_file_figure
    index = archive_selection.saved_project_file_entries
    historical = archive_selection.observe_project_file_revision

    def count_members(self, names=(), **kwargs):
        assert self.observation_only and kwargs.get("projection") is not True
        result = old(self, names, **kwargs)
        for name in names:
            if name.startswith(ARCHIVE_PAGE_PREFIX):
                calls["page"] += 1
            if name.startswith(".sciplot_assembly/assets/"):
                calls["asset"] += 1
        return result

    def count_head(*args, **kwargs):
        calls["head"] += 1
        assert kwargs["logical"] and kwargs["envelope"]
        return heads(*args, **kwargs)

    def count_index(*args, **kwargs):
        calls["index"] += 1
        assert kwargs["logical"]
        return index(*args, **kwargs)

    def count_historical(*args, **kwargs):
        calls["historical"] += 1
        return historical(*args, **kwargs)

    def no_projection(*_args, **_kwargs):
        pytest.fail("A selected paper read restored a working Store projection.")

    monkeypatch.setattr(FileProjectStore, "observe_members", count_members)
    monkeypatch.setattr(archive_selection, "saved_project_file_figure", count_head)
    monkeypatch.setattr(archive_selection, "saved_project_file_entries", count_index)
    monkeypatch.setattr(archive_selection, "observe_project_file_revision", count_historical)
    monkeypatch.setattr(member_observation, "_projection", no_projection)
    monkeypatch.setattr(projection, "install", no_projection)
    return calls


@pytest.mark.parametrize("page_count", [2, 12])
def test_saved_page_grid_uses_one_logical_index_selected_assets_and_unique_heads(tmp_path, monkeypatch, page_count):
    path = tmp_path / "manuscript.sciplot"
    source = tmp_path / "measured.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nE1,E1\n100,0.01\n120,0.05\n140,0.02\n160,0.03\n")
    plot = _named(path, source, "dsc_curve")["plot_id"]
    photos = [tmp_path / f"overview-{i}.png" for i in (0, 1)]
    for i, photo in enumerate(photos):
        Image.new("RGB", (24, 16), (i * 120, 22, 41)).save(photo)
    first_asset_sha = file_sha256(photos[0])
    pages = [_page([plot, plot], f"paper-{i:02}", path, photos[i % 2]) for i in range(page_count)]
    first = pages[0]
    moved = path.rename(tmp_path / "relocated manuscript.sciplot")
    for original in [source, *photos]:
        original.unlink()
    frozen = file_sha256(moved), moved.stat().st_ino

    calls = _observe_calls(monkeypatch)
    listing = compose({"action": "archive-list", "project_file": str(moved)})
    assert len(listing["pages"]) == page_count and not listing["source_issues"]
    assert calls == {"page": page_count, "head": 1, "index": 1}
    calls.clear()
    editor = archive.read_archive_page_workspace(moved, expected_project_id=first["project_id"], page_id=first["page_id"])
    assert calls == {"page": page_count, "head": 1, "index": 1, "asset": 1}
    assert editor["generation"] == listing["generation"] == editor["listing"]["generation"]
    calls.clear()
    assert archive.read_archive_page_workspace(moved, expected_project_id=first["project_id"], page_id=first["page_id"],
        known_generation=editor["generation"])["listing"] is None
    assert calls == {"page": 1, "head": 1, "index": 1, "asset": 1}
    calls.clear()
    inspected = compose({"action": "archive-inspect", "project_file": str(moved), "page_id": first["page_id"]})
    assert inspected["source_validation"] == "current" and inspected["generation"] == editor["generation"]
    assert calls == {"page": 1, "head": 1, "index": 1, "asset": 1}
    calls.clear()
    with archive.read_selected_page(_read(moved, first, editor["generation"])) as (session, selected):
        assert session.store.observation_only
        assert list(selected.selected) == ["curve:0", "curve:1"]
        assert selected.selected["curve:0"] is selected.selected["curve:1"]
        assert list(selected.assets) == [asset_member_name(first_asset_sha)]
    assert calls == {"page": 1, "head": 1, "index": 1, "asset": 1}
    assert (file_sha256(moved), moved.stat().st_ino) == frozen


@pytest.mark.comprehensive
def test_mixed_later_and_older_panel_bindings_use_exact_retained_envelopes_without_fallback(tmp_path, monkeypatch):
    source = tmp_path / "measured.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nE1,E1\n100,0.01\n120,0.05\n140,0.02\n160,0.03\n")
    path = tmp_path / "Manuscript.sciplot"
    plot = _named(path, source, "dsc_curve")["plot_id"]
    page = _page([plot, plot], "article", path)
    with closing(PlotService()) as service:
        before = service.open(path, plot)
        move = service.intent(path, {"mode": "plan", "plot_id": plot, "base_revision": 0,
            "idempotency_key": "separate published figure title", "expected_project_id": before["project_id"],
            "expected_revision": before["revision_token"], "target_id": "axis:x",
            "property": "axis.label", "value": "New temperature label"})
        new = service.intent(path, move["apply_request"])
    assert new["revision"] == 1 and new["scientific_hash"] == before["scientific_hash"]
    page = compose({"action": "archive-apply", "project_file": str(path), "page_id": "article", "expected_revision": 0,
                    "operations": [{"op": "set_grid", "rows": 1, "columns": 3},
                                   {"op": "add_figure", "id": "peak-current", "plot_id": plot, "row": 0, "column": 2}]})
    # Produce a genuine old archive with the selected historical IR absent.
    old_binding = page["panels"][0]["source"]["binding"]
    assert old_binding["revision"] == 0
    fixture_without_ir = tmp_path / "no-retained-history-ir.sciplot"
    wrong_present_ir = tmp_path / "wrong-retained-history-ir.sciplot"
    with project_file_figure(path, plot) as (session, owner, _document):
        with owner.query_scope(owner.attachment.root):
            old = owner.load_revision(owner.attachment.root, 0)
            current_binding = owner.load_head(owner.attachment.root)["binding"]
        frozen_ir_path = Path(old["binding"]["ir_path"])
        assert frozen_ir_path.is_file()
        frozen_ir = file_sha256(frozen_ir_path)
        frozen_ir_path.write_bytes(Path(current_binding["ir_path"]).read_bytes())
        create_project_file(wrong_present_ir, session.store, expected_generation=session.opened_generation)
        frozen_ir_path.unlink()
        create_project_file(fixture_without_ir, session.store, expected_generation=session.opened_generation)

    # Store exact old and new references in one real selected grid.
    moved = path.rename(tmp_path / "offline manuscript.sciplot")
    source.unlink()
    workspace = archive.read_archive_page_workspace(moved, expected_project_id=page["project_id"], page_id=page["page_id"])
    request = _read(moved, page, workspace["generation"])
    frozen = [(file_sha256(p), p.stat().st_ino) for p in (moved, fixture_without_ir, wrong_present_ir)]
    calls = _observe_calls(monkeypatch)
    with pytest.raises(AssemblyError) as stale:
        with archive.read_selected_page(request):
            pytest.fail("The current mode must never silently replace or rebind the old panel.")
    assert stale.value.reason_code == "assembly_archive_source_stale"
    assert stale.value.issues[0]["change"] == "presentation"
    assert not calls["historical"]
    calls.clear()
    with archive.read_selected_page({**request, "source_policy": "exact_saved_bindings"}) as (_session, selected):
        witnesses = selected.selected
        older, current = witnesses["curve:0"], witnesses["peak-current"]
        assert older is witnesses["curve:1"]
        assert older.owner is current.owner
        assert older.envelope["document"]["revision"] == 0 and current.envelope["document"]["revision"] == 1
        assert older.envelope["document"]["presentation_hash"] == before["presentation_hash"]
        assert current.envelope["document"]["presentation_hash"] == new["presentation_hash"]
        assert older.ir["scientific_hash"] == before["scientific_hash"] and older.ir_sha256 == frozen_ir
        assert current.ir is None
    assert calls == {"page": 1, "head": 1, "index": 1, "historical": 1}

    with archive.read_selected_page({**request, "source_policy": "exact_saved_bindings",
                                     "project_file": str(fixture_without_ir)}) as (_session, rebuilt):
        historical = rebuilt.selected["curve:0"]
        assert historical is rebuilt.selected["curve:1"]
        assert historical.ir_sha256 is None and historical.ir == older.ir
        assert historical.envelope["document"] == older.envelope["document"]
        assert rebuilt.selected["peak-current"].envelope["document"] == current.envelope["document"]
        assert historical.ir["presentation_hash"] != current.envelope["document"]["presentation_hash"]

    for field, value, reason in (
        ("expected_project_id", "unrelated", "project_file_identity_conflict"),
        ("expected_generation", "stale", "assembly_revision_conflict"),
        ("expected_revision", 0, "assembly_revision_conflict"),
        ("page_id", "absent", "assembly_archive_layout_not_found"),
        ("project_file", str(wrong_present_ir), "assembly_archive_saved_source_unavailable"),
    ):
        with pytest.raises(AssemblyError) as error:
            with archive.read_selected_page({**request, "source_policy": "exact_saved_bindings", field: value}):
                pytest.fail("An unavailable or stale pin must not fall through to current science.")
        assert error.value.reason_code == reason
    assert [(file_sha256(p), p.stat().st_ino) for p in (moved, fixture_without_ir, wrong_present_ir)] == frozen
