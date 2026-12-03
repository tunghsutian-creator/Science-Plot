"""Reviewed visual-only controls on represented frequency and DMA point-lines."""

from base64 import b64decode
from hashlib import sha256
import json

import pytest

from sciplot_core.cli import main
from test_dma_archive_review import _confirm, _source
from test_frequency_interval_binding import instrument_source


@pytest.mark.comprehensive
@pytest.mark.parametrize("family,size", [("frequency", 2), ("dma", 2), ("dma", 8)])
def test_measured_archive_styles_are_reviewed_with_exact_stored_science(tmp_path, capsys, family, size):
    archive = tmp_path / "Original measured figure.sciplot"
    task = tmp_path / "prepare"

    def cli(*args, ok=True):
        rc = main([*map(str,args), "--json"])
        out, err = capsys.readouterr()
        result = json.loads(out)
        assert (rc == 0) == ok, (args, result, err)
        return result

    def wire(name, request):
        target = tmp_path / f"{name}.json"
        target.write_text(json.dumps(request))
        return target

    if family == "frequency":
        raw = tmp_path/"frequency originals"
        raw.mkdir()
        for sample, temperature in (("First",210),("Second",170)):
            source = instrument_source(raw/f"{sample}.csv",temperatures=(temperature,))
            source.write_text(source.read_text(encoding="utf-16").replace("Anonymous material",sample),encoding="utf-16")
        originals = list(raw.glob("*.csv"))
        created = cli("task","create",raw,"--rule","rheology_frequency_sweep","--project-file",archive,"--task-dir",task,
                      "--full")
        assert created["status"] == "complete"
        figure = "storage_modulus_vs_frequency"
    else:
        raw = _source(tmp_path/"DMA.csv",samples=size)
        originals = [raw]
        held = cli("task","create",raw,"--rule","dma_temperature_sweep","--project-file",archive,"--task-dir",task,"--full")
        created = cli("task","resume",task,"--response",wire("approve-dma-raw",_confirm(held)),"--full")
        assert created["status"] == "complete"
        figure = created["result"]["plot_id"]
    hashes = {path.name:sha256(path.read_bytes()).hexdigest() for path in originals}
    offline = raw.rename(raw.with_name(raw.name+".offline"))
    target = archive.rename(tmp_path/"Renamed portable measured study.sciplot")

    def present():
        return cli("plot","open",target,"--figure",figure,"--direct")

    def intent(request, *, ok=True):
        return cli("plot","intent",target,"--direct","--request",wire("typed-edit",request),ok=ok)

    def request(summary, key, *actions):
        indexed = [{"property":prop,"target_id":curve,"value":value} for prop,value in actions]
        return {"mode":"plan","plot_id":summary["plot_id"],"base_revision":summary["revision"],
                "expected_project_id":summary["project_id"],"expected_revision":summary["revision_token"],
                "idempotency_key":key, **({"edits":indexed} if len(indexed)>1 else indexed[0])}

    opened = present()
    curves = {key:item for key,item in opened["edit_targets"].items() if "style_values" in item}
    assert len(curves) == size
    curve = next(iter(curves))
    width, mark = "style.line.width_pt","style.point.marker"
    density, stride = "style.point.marker_density","style.point.marker_thin_factor"
    expected = {width,mark,density,stride}
    for item in curves.values():
        assert set(item["style_values"]) == expected <= set(item["properties"])
        assert "series.visible" not in item["properties"]
    original = target.read_bytes()
    assert intent(request(opened,"no-broader-style",("style.point.color","#000000")),ok=False)[
        "reason_code"] == "plot_intent_unknown_target"
    assert target.read_bytes() == original

    def publish(summary, key, actions):
        before = target.read_bytes()
        planned = intent(request(summary,key,*actions))
        assert planned["status"] == "needs_review" and target.read_bytes() == before
        for image in (planned["before_preview"], planned["preview"]):
            assert sha256(b64decode(image["base64"],validate=True)).hexdigest() == image["sha256"]
        assert planned["before_preview"]["sha256"] != planned["preview"]["sha256"]
        applied = intent(planned["apply_request"])
        assert applied["status"] == "saved" and applied["scientific_hash"] == opened["scientific_hash"]
        assert applied["revision"] == summary["revision"] + 1
        assert applied["presentation_hash"] != summary["presentation_hash"]
        after = target.read_bytes()
        assert intent(planned["apply_request"])["status"] == "already_saved" and target.read_bytes() == after
        observed = present()
        assert observed["revision_token"] == applied["revision_token"]
        assert all(observed["edit_targets"][curve]["style_values"][prop] == value for prop,value in actions)
        assert observed["curve_trace_targets"] == opened["curve_trace_targets"]
        return observed

    manual = publish(opened,"frame-exact-manual",((width,2.5),(mark,"diamond"),(stride,3)))
    physical = publish(manual,"frame-exact-physical",((density,"physical"),))
    before = target.read_bytes()
    fail = intent(request(physical,"inactive-stride",(stride,6)),ok=False)
    assert fail["reason_code"] == "plot_intent_marker_stride_requires_manual"
    assert target.read_bytes() == before
    publish(physical,"active-stride",((density,"manual"),(stride,6)))
    assert {name:sha256((offline/name if offline.is_dir() else offline).read_bytes()).hexdigest()
            for name in hashes} == hashes
