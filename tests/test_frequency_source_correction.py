"""Verify a raw rheometer correction through the same reviewed native archive boundary."""
from contextlib import closing
import json

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from test_frequency_selected_handoff import _cli, frequency_contributor_originals


@pytest.mark.comprehensive
def test_frequency_correction_uses_proved_raw_columns_and_partial_metric_dependencies(tmp_path, capsys):
    raw = tmp_path / "originals"
    original, _ = frequency_contributor_originals(raw)
    previous_sha = file_sha256(original)
    lines = original.read_text(encoding="utf-16").splitlines()
    row = next(i for i, line in enumerate(lines) if len(line.split("\t")) == 12 and line.split("\t")[1:2] == ["1"])
    values = lines[row].split("\t")
    assert values[4] == "500"

    def reissue(name, *, col, value, at=row):
        alt = list(lines)
        cells = alt[at].split("\t")
        cells[col] = value
        alt[at] = "\t".join(cells)
        new = tmp_path / (name + ".csv")
        new.write_text("\n".join(alt), encoding="utf-16")
        return new

    corrected = reissue("corrected", col=4, value="560")
    wrong_units_row = next(i for i, line in enumerate(lines) if "[rad/s]" in line)
    invalid = {
        "unit": (reissue("units", col=4, value="[K]", at=wrong_units_row), "managed_source_reconfirmation_required"),
        "coordinate": (reissue("x", col=3, value="99"), "managed_source_reconfirmation_required"),
        "blank": (reissue("blank", col=4, value=""), "project_file_shared_source_relayout"),
        "specimen": (reissue("specimen", col=1, value="Different", at=2), "managed_source_reconfirmation_required"),
    }
    archive = tmp_path / "frequency.sciplot"
    suite = _cli(capsys, "task", "create", raw, "--rule", "rheology_frequency_sweep", "--project-file",
                 archive, "--task-dir", tmp_path / "workflow", "--full")["result"]
    ids = {item["figure_id"].removesuffix("_vs_frequency"): item["plot_id"] for item in suite["figures"]}
    assert len(ids) == 4
    original_bytes = original.read_bytes()
    raw.rename(tmp_path / "detached-originals")

    def request(payload, *, code=0):
        boundary = tmp_path / "command.json"
        boundary.write_text(json.dumps(payload))
        return _cli(capsys, "plot", "replace-series-source", archive, "--request", boundary, "--direct", code=code)

    with closing(PlotService()) as service:
        pins = {metric: service.open(archive, plot)["revision_token"] for metric, plot in ids.items()}
    operations = [
        {"op": "create_page", "name": "Main storage", "rows": 1, "columns": 1, "width_mm": 220, "height_mm": 156},
        {"op": "add_figure", "id": "main", "plot_id": ids["storage_modulus"], "row": 0, "column": 0},
    ]
    _cli(capsys, "compose", "archive-apply", archive, "--page", "main", "--operations", json.dumps(operations))
    before = file_sha256(archive)
    sources = _cli(capsys, "project", "sources", archive)
    saved, = [item for item in sources["sources"] if item["sha256"] == previous_sha]
    main_pin = _cli(capsys, "compose", "archive-inspect", archive, "--page", "main")["page_token"]
    base = {"mode": "review", "expected_project_id": sources["project_id"], "expected_generation": sources["generation"],
            "shared_source": {field: saved[field] for field in ("source_id", "sha256")},
            "page_rebinds": [{"expected_page": main_pin, "panels": [{"panel_id": "main", "recipient_plot_id": ids["storage_modulus"]}]}]}

    for key, (path, reason) in invalid.items():
        failure = request({**base, "source": str(path), "idempotency_key": key}, code=1)
        assert failure["reason_code"] == reason
        assert file_sha256(archive) == before
    staged = request({**base, "source": str(corrected), "idempotency_key": "approved-correction"})
    assert staged["status"] == "needs_review" and file_sha256(archive) == before
    assert {item["plot_id"] for item in staged["uses"]} == {ids["storage_modulus"], ids["complex_viscosity"]}
    assert {item["plot_id"] for item in staged["retained_uses"]} == {ids["loss_modulus"], ids["loss_factor"]}
    assert all(item["plotted_changed_layers"] for item in staged["uses"])
    assert {cell["column_index"] for item in staged["uses"] for cell in item["changed_columns"]} == {4}
    approval = staged["apply_request"]
    preview = request({**approval, "mode": "review_preview"})
    assert preview["review_id"] == staged["review_id"]
    saved = request(approval)
    assert saved["status"] in {"saved", "complete"} and file_sha256(archive) != before
    final_sha = file_sha256(archive)
    corrected.rename(tmp_path / "detached-reissue.csv")
    assert request(approval)["status"] == "already_saved" and file_sha256(archive) == final_sha
    assert (tmp_path / "detached-originals" / original.name).read_bytes() == original_bytes
    with closing(PlotService()) as service:
        for metric, plot in ids.items():
            current = service.open(archive, plot)
            if metric in {"loss_modulus", "loss_factor"}:
                assert current["revision_token"] == pins[metric]
            else:
                assert current["revision"] == 1 and current["scientific_hash"] != pins[metric]["scientific_hash"]
    updated = _cli(capsys, "compose", "archive-inspect", archive, "--page", "main")
    assert updated["page_token"]["revision"] == main_pin["revision"] + 1
