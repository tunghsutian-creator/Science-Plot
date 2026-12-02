"""One genuinely reviewed scientific append, an immutable earlier plot, and one archive save."""

from collections import Counter
from contextlib import closing
import os
from pathlib import Path
import shutil

from openpyxl import Workbook
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process.session import PersistentWorker
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_protocol.rpc import invoke
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources
import test_project_file_append

ordinary_archive = test_project_file_append.ordinary_archive


def _workbook(folder, count, rows):
    book = Workbook()
    sheet = book.active
    sheet.title = "Measured"
    sheet.append(["Temperature", *(["Heat Flow"] * (count + 1))])
    sheet.append(["C", *(["W/g"] * (count + 1))])
    sheet.append(["Run B"] * (count + 2))
    for i in range(rows):
        sheet.append([30 + i // 2, *[None if i == 3 and j == count - 1 else j + i / 9
                                    for j in range(count + 1)]])
    hidden = book.create_sheet("Hide")
    hidden.sheet_state = "hidden"
    hidden.append(["Never part of the measured scope"])
    path = folder / "independent runs.xlsx"
    book.save(path)
    book.close()
    return path


def _request(opened, source, count, *, offset=1):
    return {"mode": "plan", "plot_id": opened["plot_id"], "base_revision": opened["revision"],
            "expected_project_id": opened["project_id"], "expected_revision": opened["revision_token"],
            "expected_generation": opened["generation"], "sheet": "Measured", "source": str(source),
            "curves": [{"sample": "Run B", "x_column": 0, "y_column": index + offset,
                        "label": f"B{index}", "display": {"line_only": True} if index == 0 else {"marker_every": 2}}
                       for index in range(count)]}


def _add(service, archive, request):
    return invoke(service, "project.file-add-series", {"target": str(archive), "request": request})


@pytest.mark.comprehensive
@pytest.mark.parametrize("count,rows", [(2, 9), (8, 81)], ids=["small", "scale"])
def test_reviewed_append_exact_native_then_one_save_without_repaint(ordinary_archive, monkeypatch, count, rows, record_property):
    archive, plot_id, incoming, request = ordinary_archive
    source = _workbook(archive.parent, count, rows)
    with closing(PlotService()) as svc:
        current = svc.open(archive, plot_id)
        sibling = svc.append_project_file_xy(archive, request, expected_generation=current["generation"])
        current = svc.open(archive, plot_id)

        # On the small case, exercise a real same-live-workbook addition from a
        # different column after this exact source was actually already sealed.
        if count == 2:
            old = _add(svc, archive, {"mode": "plan", "plot_id": plot_id, "base_revision": current["revision"],
                                    "expected_generation": current["generation"], "source": str(source),
                                    "sheet": "Measured", "sample": "Run B", "x_column": 0, "y_column": count + 1})
            _add(svc, archive, old["apply_request"])
            current = svc.open(archive, plot_id)
        raw = source.read_bytes()
        archive_sha = file_sha256(archive)
        inode = archive.stat().st_ino

        native, saves = Counter(), []
        actual_run, actual_save = PersistentWorker.run, ProjectFileSession.save

        def measured_run(self, command, **kwargs):
            native[command[3]] += 1
            return actual_run(self, command, **kwargs)

        def measured_save(self, **kwargs):
            saves.append(kwargs["expected_generation"])
            actual = actual_save(self, **kwargs)
            if count == 2:
                raise ProjectFileSaveUnconfirmed(actual)
            return actual

        monkeypatch.setattr(PersistentWorker, "run", measured_run)
        monkeypatch.setattr(ProjectFileSession, "save", measured_save)
        separate = None
        if count == 2:
            sealed, = [item for item in inspect_project_file_sources(archive, {})["sources"] if item["file_name"] == source.name]
            offline = _request(current, source, count)
            offline.pop("source")
            offline["archived_source"] = {key: sealed[key] for key in ("source_id", "sha256")}
            moved = source.rename(source.with_stem("Offline"))
            separate = _add(svc, archive, offline)
            assert separate["selection"]["source"]["sha256"] == file_sha256(moved)
            moved.rename(source)
        review = _add(svc, archive, {**_request(current, source, count), "source_sha256": file_sha256(source)})
        assert review["kind"] == "sciplot_project_file_add_series"
        assert review["status"] == "needs_review" and not review["saved"]
        assert review["selection"]["source"]["table_selection"]["sheet"] == "Measured"
        assert review["selection"]["row_count"] == rows
        assert [item["y_column_index"] for item in review["selection"]["curves"]] == list(range(1, count + 1))
        assert file_sha256(archive) == archive_sha and archive.stat().st_ino == inode and saves == []
        [comparison] = review["images"]
        assert comparison["before_revision"] == current["revision_token"]
        after = comparison["after_revision"]
        assert after["revision"] == current["revision"] + 1 and after["plot_id"] == plot_id
        assert after["scientific_hash"] != current["scientific_hash"]
        images = (comparison["before_preview"], comparison["preview"])
        assert images[0]["sha256"] != images[1]["sha256"]
        for image in images:
            file = Path(image["path"])
            assert file_sha256(file) == image["sha256"] and file.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert native["compile-plot-ir"] > 0 or native["inspect-plot-ir"] > 0, native
        verified_native = dict(native)
        record_property("native_planning_calls", repr(verified_native))

        approval = review["apply_request"]
        assert _add(svc, archive, {**approval, "mode": "lookup"})["status"] == "pending"
        exact_again = _add(svc, archive, {**approval, "mode": "review_preview"})
        assert exact_again["images"] == review["images"]
        if count == 2:
            staged = Path(comparison["preview"]["path"])
            pixels = staged.read_bytes()
            staged.write_bytes(pixels + b"altered")
            with pytest.raises(EngineError) as corrupt:
                _add(svc, archive, approval)
            assert corrupt.value.reason_code == "project_file_series_review_changed"
            staged.write_bytes(pixels)

            clock = source.stat()
            source.write_bytes(b"Q" + raw[1:])
            os.utime(source, ns=(clock.st_atime_ns, clock.st_mtime_ns))
            with pytest.raises(EngineError) as refused:
                _add(svc, archive, approval)
            assert refused.value.reason_code == "managed_append_source_changed"
            source.write_bytes(raw)
            assert file_sha256(archive) == archive_sha and saves == [] and dict(native) == verified_native
            with pytest.raises(EngineError) as unconfirmed:
                _add(svc, archive, approval)
            assert unconfirmed.value.reason_code == "project_file_save_unconfirmed"
        else:
            result = _add(svc, archive, approval)
            assert result["status"] == "saved" and result["saved"] and result["revision_token"] == after
        assert len(saves) == 1 and file_sha256(archive) != archive_sha and dict(native) == verified_native
        assert source.read_bytes() == raw
        custody = Path(comparison["preview"]["path"]).parent
        if custody.exists():
            shutil.rmtree(custody)
        source.unlink()
        incoming.unlink()
        committed = file_sha256(archive)
        if separate is not None:
            other = separate["apply_request"]
            with pytest.raises(EngineError) as stale:
                _add(svc, archive, other)
            assert stale.value.reason_code == "project_file_generation_conflict"
            assert _add(svc, archive, {**other, "mode": "cancel"})["status"] == "cancelled"
            assert _add(svc, archive, {**other, "mode": "lookup"})["status"] == "missing"
            with pytest.raises(EngineError) as cancelled:
                _add(svc, archive, other)
            assert cancelled.value.reason_code == "project_file_series_review_missing"
        recovered = _add(svc, archive, {**approval, "mode": "lookup"})
        assert recovered["status"] == "already_saved" and recovered["saved"] and recovered["revision_token"] == after
        assert _add(svc, archive, approval)["revision_token"] == after
        assert file_sha256(archive) == committed and len(saves) == 1 and dict(native) == verified_native
        previous = svc.open(archive, plot_id, description={"scope": "summary", "expected_project_id": current["project_id"],
                                                           "expected_revision": current["revision_token"]})
        assert previous["observation_revision"] == current["revision_token"]
        assert previous["current_revision"] == after
        assert svc.open(archive, sibling["plot_id"])["revision_token"] == sibling["revision_token"]
