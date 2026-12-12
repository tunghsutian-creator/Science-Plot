"""Relocated issue custody verifies only explicit, original approved artifact members."""
from hashlib import sha256
from pathlib import Path

import pytest

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_paper_contract import ARCHIVE_PAPER
from sciplot_core.foundation.canonical_paths import directory_identity
from sciplot_core.task_paper_contract import PAPER_PAGE_TRIO, archive_paper_artifact_name
from sciplot_core.task_paper_prior_issue import copy_prior_item, issued_inventory, select_prior_items


def test_two_relocated_receipts_select_same_label_independently(tmp_path, monkeypatch):
    from sciplot_core import task_storage

    token = {"project_id": "paper", "page_id": "main", "revision": 0, "member_sha256": "f" * 64}
    saved = {}
    def issue(tag, *, panel):
        recorded, checkpoint = tmp_path/f"Issued {tag}", tmp_path/f"Review {tag}"
        recorded.mkdir()
        checkpoint.mkdir()
        pdf = tag.encode()
        pdf_sha = sha256(pdf).hexdigest()
        members = {"pdf": pdf, "tiff_300": f"tiff {tag}".encode(), "source_data":
            ("project_id,page_id,page_revision,pdf_sha256,panel_id\n"
             f"paper,main,0,{pdf_sha},{'a' if panel else 'b'}\n").encode()}
        exports, inventory = [], {}
        stem = "old"
        for fmt, data in members.items():
            name = archive_paper_artifact_name(stem, fmt)
            (recorded/name).write_bytes(data)
            inventory[name] = sha256(data).hexdigest()
            exports.append({"format": fmt, "relative_path": name, "path": str(recorded/name), "sha256": inventory[name]})
        (recorded/"unrelated").write_bytes(b"unrelated")
        inventory["unrelated"] = sha256(b"unrelated").hexdigest()
        item = {"kind": "panel" if panel else "page", "label": "Same", "expected_page": token, "stem": stem,
            "formats": list(PAPER_PAGE_TRIO), "artwork": [], "panels": [], "exports": exports, "data_rows": 1,
            "pdf_sha256": pdf_sha, "tiff_source_pdf_sha256": pdf_sha, "dpi": 300}
        item.update({"panel_id": "a", "panel_occurrence": {"id": "a", "page_token": {**token, "generation": "old"}}} if panel else {"selected_page_inputs": {"id": "main"}})
        if panel:
            item["history_role"] = "superseded"
        wire = {"mode": "review", "out": str(recorded)}
        publication = {"directory_identity": directory_identity(recorded), "files": inventory, "path": str(recorded),
                       "result": {"path": str(recorded), "project_id": "paper", "items": [item]}}
        review = canonical_json_sha256([wire, publication])
        saved[checkpoint] = {"kind": ARCHIVE_PAPER, "status": "complete", "review_id": review, "request": wire, "publication": publication}
        moved = recorded.rename(tmp_path/f"Moved {tag}")
        (moved/"unrelated").unlink()
        current = {**item, "order": 2 if panel else 1, "stem": f"new-{tag}", "label": f"new {tag}",
                   "reuse_from": {"issue_id": tag, "page_id": "main", "prior_label": "Same"}}
        if panel:
            current["panel_occurrence"] = {"id": "a", "page_token": {**token, "generation": "current"}}
        return {"paper_dir": str(checkpoint), "review_id": review, "delivery_dir": str(moved)}, current
    alpha, page = issue("alpha", panel=False)
    beta, panel = issue("beta", panel=True)
    monkeypatch.setattr(task_storage, "load_paper_checkpoint", lambda checkpoint, *, issued: saved[checkpoint])
    [inventory_item] = issued_inventory(Path(beta["paper_dir"]), Path(beta["delivery_dir"]), "paper")["items"]
    assert inventory_item["kind"] == "panel" and inventory_item["history_role"] == "superseded"
    stage = tmp_path/"stage"
    stage.mkdir()
    out = tmp_path/"new output"
    wire = {"expected_project_id": "paper", "project_file": str(tmp_path/"paper.sciplot"), "out": str(out),
            "reuse_issues": {"alpha": alpha, "beta": beta}}
    selection = [(None, None, page), (None, None, panel)]
    stripped = {key: value for key, value in panel.items() if key != "history_role"}
    with pytest.raises(TaskControlError, match="explicitly superseded"):
        select_prior_items(wire, [(None, None, stripped)], tmp_path/"new checkpoint")
    origins = select_prior_items(wire, selection, tmp_path/"new checkpoint")
    for current in (page, panel):
        selected = copy_prior_item(origins[current["order"]], current, stage, out)
        assert [artifact["sha256"] for artifact in selected["exports"]] == [next(
            entry["sha256"] for entry in current["exports"] if entry["format"] == fmt) for fmt in current["formats"]]
    assert len(list(stage.iterdir())) == 6
    moved = origins[2].issue_out
    (moved / origins[2].files["pdf"]["relative_path"]).write_bytes(b"different")
    failure_stage = tmp_path/"failed"
    failure_stage.mkdir()
    with pytest.raises(TaskControlError, match="during the exact copy"):
        copy_prior_item(origins[2], panel, failure_stage, out)
    with pytest.raises(TaskControlError, match="another exact layout"):
        changed = {**panel, "panel_occurrence": {"id": "an unrelated geometry", "page_token": token}}
        select_prior_items(wire, [(None, None, changed)], tmp_path/"new checkpoint")
