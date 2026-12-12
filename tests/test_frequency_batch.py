"""A measured retest and a separate batch through the same public plotting command."""

from hashlib import sha256
import json

import pytest

from test_frequency_interval_binding import instrument_source
from sciplot_core.cli.entrypoint import main
from sciplot_core.panel_assembly.archive import compose_archive
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy, project_file_create_xy
from sciplot_core.project_lifecycle.project_file_summary import project_file_summary
from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source
from sciplot_core.task_semantic_creation import build_managed_request
from sciplot_core.task_semantic_plan import prepare_plan
from sciplot_core.workflow.frequency_managed_requests import prepare_frequency_requests


def _instrument(path, samples, *, changed=False, unit=None):
    """A real two-Test instrument layout. G″ and G′ columns swap in incoming files."""
    rows = []
    for sample in samples:
        instrument_source(path, temperatures=(180,))
        lines = path.read_text(encoding="utf-16").splitlines()
        for line in lines if not rows else lines[2:]:
            cols = line.replace("Anonymous material", sample).split("\t")
            if len(cols) > 5:
                if cols[0] == "" and cols[1].isdigit():
                    value = (
                        678
                        if changed and sample == "E2" and cols[1] == "1"
                        else int(cols[4]) + (200 if sample == "Lot3" else 0)
                    )
                    cols[4] = str(value / 1000 if unit == "kPa" else value)
                elif unit and cols[4] == "[Pa]":
                    cols[4] = "[" + unit + "]"
                if unit:
                    cols[4], cols[5] = cols[5], cols[4]
            rows.append("\t".join(cols))
        rows.append("")
    path.write_text("\n".join(rows), encoding="utf-16")


def _wire(raw, file, metric):
    intent = {
        "rule_id": "rheology_frequency_sweep",
        "x": {"quantity": "angular_frequency", "unit": "rad/s"},
        "y": {"quantity": metric, "unit": "Pa"},
    }
    return build_managed_request(
        {
            "request": {"intent": intent, "project_file": str(file)},
            "semantic_plan": prepare_plan([raw], intent),
            "intent_revision": 1,
            "task_dir": str(file.parent / metric),
        }
    )


def _run_request(folder, archive, capsys, wire, *, ok=True):
    request_file = folder / "request.json"
    request_file.write_text(json.dumps(wire))
    code = main(["project", "batch-data", str(archive), "--request", str(request_file), "--json"])
    output = capsys.readouterr()
    result = json.loads(output.out or output.err)
    assert (code == 0) is ok, result
    return result


@pytest.mark.comprehensive
def test_frequency_batch_retest_and_independent_new_batch(tmp_path, capsys):
    folder = tmp_path.resolve()
    raw, retest, archive = (folder / name for name in ("original.csv", "retest.csv", "thesis.sciplot"))
    _instrument(raw, ["E2", "E3"])
    caps = capability_profile()
    storage = project_file_create_xy(archive, _wire(raw, archive, "storage_modulus"), capabilities=caps)
    loss = project_file_append_xy(
        archive, _wire(raw, archive, "loss_modulus"), capabilities=caps, expected_generation=storage["generation"]
    )
    plot = storage["plot_id"]

    def page(ident, action, **kw):
        return compose_archive(
            {"project_file": str(archive), "page_id": ident, "action": "archive-" + action, **kw}
        )

    for key, p in [("main", plot), ("si", loss["plot_id"])]:
        page(
            key,
            "apply",
            expected_revision=None,
            operations=[
                {"op": "create_page", "name": key, "rows": 1, "columns": 1, "width_mm": 122, "height_mm": 74},
                {"op": "add_figure", "id": "p1", "plot_id": p, "row": 0, "column": 0},
            ],
        )
    pdf = folder / "submitted.pdf"
    page("main", "export-pdf", expected_revision=0, out=str(pdf))
    pdf_hash = sha256(pdf.read_bytes()).hexdigest()
    info = project_file_summary(archive, plot)

    def trace(file, p, layer):
        return project_file_summary(
            file,
            p,
            {"scope": "curve_trace", "target": "layer:response:" + str(layer), "point_start": 0, "point_end": 16},
        )

    baseline = trace(archive, plot, 1)
    original_loss = [trace(archive, loss["plot_id"], k) for k in (0, 1)]
    raw.unlink()
    def run(wire, *, ok=True):
        return _run_request(folder, archive, capsys, wire, ok=ok)

    base = {
        "plot_id": plot,
        "base_revision": 0,
        "expected_generation": info["generation"],
        "source": str(retest),
        "mode": "plan",
        "operation": "correct_batch",
        "layers": ["layer:response:0"],
    }
    oldbytes = archive.read_bytes()
    for names, unit in [(["E3"], "kPa"), (["E2"], "s")]:
        _instrument(retest, names, changed=True, unit=unit)
        run(base, ok=False)
        assert archive.read_bytes() == oldbytes
    _instrument(retest, ["E2"], changed=True, unit="kPa")
    planned = run(base)
    from sciplot_core.project_lifecycle.batch_data import prepare_batch_data
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    captured = folder / "staged-retest.csv"
    captured.write_bytes(retest.read_bytes())
    _instrument(retest, ["E3"], changed=True, unit="kPa")
    with project_file_figure(archive, plot, exact_plot_id=True) as (session, owner, document):
        joined = prepare_batch_data(archive, base, session=session, owner=owner, document=document,
                                    sealed_path=captured, sealed_sha256=sha256(captured.read_bytes()).hexdigest())
    assert joined.impact == {**planned["impact"], "referencing_pages": []}
    assert joined.source_sha256 == planned["apply_request"]["source_sha256"]
    assert any(source["path"] == str(retest) and source["sha256"] == joined.source_sha256
               for source in joined.managed_request["data_binding"]["data_sources"])
    assert archive.read_bytes() == oldbytes
    retest.write_bytes(captured.read_bytes())
    impact = planned["impact"]
    assert impact["referencing_pages"] == [{"page_id": "main", "name": "main", "panels": ["p1"]}]
    new_raw = folder / "new-instrument.csv"
    _instrument(new_raw, ["Lot3", "Lot2"], unit="kPa")
    mapping = {f"layer:response:{index}": {"sample": sample, "result": "FS 180 °C"}
               for index, sample in enumerate(("Lot2", "Lot3"))}
    target = {"plot_id": plot, "base_revision": 0}
    checkpoint = folder / "checkpoint.json"
    checkpoint.write_text(json.dumps({
        "mode": "review", "expected_project_id": info["project_id"], "expected_generation": info["generation"],
        "idempotency_key": "frequency retest page lookup", "operations": [
            {**target, "kind": "scoped_retest", "source": str(retest), "layers": base["layers"]},
            {**target, "kind": "new_runs", "figure_id": "new-frequency", "source": str(new_raw), "mapping": mapping},
        ],
    }))
    status = main(["plot", "replace-series-source", str(archive), "--request", str(checkpoint), "--direct", "--json"])
    stdout, stderr = capsys.readouterr()
    assert status == 0, (stdout, stderr)
    review = json.loads(stdout)
    reviewed, = [use for use in review["uses"] if use["action"] == "scoped_retest"]
    assert reviewed["plot_id"] == plot and reviewed["impact"] == impact
    assert sorted((row["page_id"], row["panel_id"], row["status"]) for row in review["page_impact"]) == [
        ("main", "p1", "current"), ("si", "p1", "unaffected")]
    assert impact["unchanged_layers"] == ["layer:response:1"]
    x, y = (impact["curves"][0]["coordinates"][a] for a in ("x", "y"))
    assert x["changed_point_indices"] == []
    assert y["changed_point_indices"] == [0]
    assert y["observations"][0]["changed_rows"][0] == {
        "before": {"row": 10, "value": 500.0},
        "after": {"row": 10, "value": 0.678},
    }
    assert len(y["observations"][0]["changed_rows"]) == 16
    assert y["original_binding"]["column_index"] == 5
    assert y["original_binding"]["unit_relation"]["factor"] == 1000
    assert archive.read_bytes() == oldbytes
    run({**planned["apply_request"], "plan_id": "0" * 64}, ok=False)
    assert archive.read_bytes() == oldbytes
    saved = run(planned["apply_request"])
    retest.unlink()
    assert saved["revision"] == 1 and saved["plot_id"] == plot
    after = trace(archive, plot, 0)
    assert after["first"]["original"]["y"]["value"] == pytest.approx(0.678)
    assert after["first"]["mapped"]["y"] == pytest.approx(678.0)
    unchanged = trace(archive, plot, 1)
    assert unchanged["points"] == baseline["points"] and unchanged["coordinates"] == baseline["coordinates"]
    for k, previous in enumerate(original_loss):
        after_loss = trace(archive, loss["plot_id"], k)
        assert after_loss["revision"] == 0
        assert (after_loss["coordinates"], after_loss["points"]) == (previous["coordinates"], previous["points"])

    assert [
        item["page_id"]
        for item in compose_archive({"project_file": str(archive), "action": "archive-list"})["source_issues"]
    ] == ["main"]
    assert page("si", "inspect")["source_validation"] == "current"
    assert pdf_hash == sha256(pdf.read_bytes()).hexdigest()

    new_file = folder / "new.sciplot"
    oldbytes = archive.read_bytes()
    new = {
        **base,
        "operation": "new_batch",
        "out": str(new_file),
        "source": str(new_raw),
        "base_revision": 1,
        "expected_generation": saved["generation"],
        "mapping": mapping,
    }
    del new["layers"]
    plan = run(new)
    assert not new_file.exists()
    added = run(plan["apply_request"])
    assert archive.read_bytes() == oldbytes
    new_raw.unlink()
    assert added["project_id"] != info["project_id"]
    assert [trace(new_file, added["plot_id"], k)["sample"] for k in (0, 1)] == ["Lot2", "Lot3"]
    assert [trace(new_file, added["plot_id"], k)["first"]["mapped"]["y"] for k in (0, 1)] == [500, 700]


@pytest.mark.comprehensive
@pytest.mark.parametrize("n_repeats", [1, 2])
def test_frequency_batch_native_suite_and_fixed_tick_preview(tmp_path, capsys, n_repeats):
    folder = tmp_path.resolve()
    raw = folder / "suite-input"
    raw.mkdir()
    sources = [raw / (str(i) + ".csv") for i in range(n_repeats)]
    for path in sources:
        _instrument(path, ["E2"])
    resolved = resolve_scientific_source(raw, rule_id="rheology_frequency_sweep", template="point_line", request={})
    assert resolved is not None and resolved.figure_plan is not None
    prepared = prepare_frequency_requests(resolved.domain, resolved.figure_plan, task_root=folder / "suite")
    # This is the exact primary native suite figure candidate, attached into
    # the portable archive entrypoint to exercise saved raw-source recovery.
    wire = {**prepared.requests[0], "storage": "project_store_v2"}
    wire.pop("out", None)
    spec = wire["template_definition"]["figure_spec"]
    axis = spec["views"][0]["axes"][0]
    axis.update(ticks_mode="fixed", ticks=[100.0])
    archive = folder / "suite.sciplot"
    saved = project_file_create_xy(archive, wire, capabilities=capability_profile())
    for path in sources:
        path.unlink()

    retest = folder / "retest.csv"
    _instrument(retest, ["E2"], changed=True, unit="kPa")
    base = {
        "plot_id": saved["plot_id"],
        "base_revision": 0,
        "expected_generation": saved["generation"],
        "source": str(retest),
        "mode": "plan",
        "operation": "correct_batch",
        "layers": ["layer:response:0"],
    }
    before = archive.read_bytes()
    if n_repeats == 2:
        result = _run_request(folder, archive, capsys, base, ok=False)
        assert "Rebuild the frequency suite to change pooled replicate means" in str(result)
        assert archive.read_bytes() == before
        return

    valid_text = retest.read_text(encoding="utf-16")
    narrower = []
    for row in valid_text.splitlines():
        cells = row.split("\t")
        if len(cells) > 5 and cells[1].isdigit():
            cells[3] = str(float(cells[3]) / 10)
        narrower.append("\t".join(cells))
    retest.write_text("\n".join(narrower), encoding="utf-16")
    rejection = _run_request(folder, archive, capsys, base, ok=False)
    assert "figure_fixed_ticks_domain_conflict" in str(rejection) or "Current bounds would exclude fixed ticks" in str(rejection)
    assert archive.read_bytes() == before

    retest.write_text(valid_text, encoding="utf-16")
    plan = _run_request(folder, archive, capsys, base)
    assert archive.read_bytes() == before
    curve = plan["impact"]["curves"][0]
    assert (curve["sample"], curve["result"]) == ("E2", "FS 180 °C")
    assert curve["coordinates"]["y"]["changed_point_indices"] == [0]
    changed = _run_request(folder, archive, capsys, plan["apply_request"])
    assert changed["revision"] == 1
    retest.unlink()
    observed = project_file_summary(
        archive, changed["plot_id"], {"scope": "curve_trace", "target": "layer:response:0", "point_start": 0, "point_end": 16}
    )
    assert observed["first"]["mapped"]["y"] == pytest.approx(678.0)
