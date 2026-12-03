"""Independent native ruler, raw-data, and exact review custody for a shared physical viewport."""

import csv
import json
import re
from copy import deepcopy
from time import perf_counter

import pytest

_DOMAIN = [15, 65]
_TICKS = [15, 30, 48, 65]


def _cli(root, capsys):
    from sciplot_core.cli import main

    def wire(name, value):
        file = root / f"{name}.wire.json"
        file.write_text(json.dumps(value))
        return file

    def call(name, *args, code=0):
        started = perf_counter()
        result = main([*map(str, args), "--json"])
        captured = capsys.readouterr()
        assert result == code, f"{name}: {captured.out} {captured.err}"
        packet = json.loads(captured.out)
        (root / f"{name}.json").write_text(captured.out)
        with (root / "timing.jsonl").open("a") as handle:
            handle.write(json.dumps({"stage": name, "seconds": perf_counter()-started})+"\n")
        return packet

    return call, wire


def _figure(call, target, label, plot):
    return call(label, "plot", "open", target, "--figure", plot, "--direct")


def _page(call, target, name, label):
    return call(label, "compose", "archive-inspect", target, "--page", name)


def _layout(call, wire, target, page, plots, width, columns, height):
    operations = [{"op": "create_page", "name": page, "rows": (len(plots)-1)//columns+1,
                   "columns": columns, "width_mm": width, "height_mm": height}]
    operations.extend({"op": "add_figure", "id": f"m{i}", "plot_id": plot,
                       "row": i//columns, "column": i % columns} for i, plot in enumerate(plots))
    call(f"create-{page}", "compose", "archive-apply", target, "--page", page,
         "--operations", "@"+str(wire(f"{page}-operations", operations)))


def _seed(root, call, target, size):
    from sciplot_core.foundation.file_hashing import file_sha256

    kinds = ["ordinary_kelvin", "dsc_celsius"] if size == 2 else [
        "ordinary_kelvin", "dsc_celsius", "dma_kelvin", "ordinary_celsius",
        "ordinary_kelvin", "dsc_celsius", "ordinary_celsius", "dma_kelvin",
    ]
    originals, digest, records, saved = {}, {}, {}, None
    for index, k in enumerate([*kinds, "ordinary_time"]):
        values = [11, 18, 27, 37, 46, 58, 70]
        source = root / f"measurement-{index}.csv"
        originals[index] = source
        # Independent acquisitions, unique numeric cells and disk originals, not copies/subsets of one table.
        responses = [round((6 if k.startswith("ordinary") else .5)*((x/30)+index/50), 5)
                     for x in values]
        unit = "K" if k.endswith("kelvin") else "s" if k.endswith("time") else "C"
        x = [round(t+273.15, 5) if unit == "K" else t for t in values]
        if k == "dma_kelvin":
            source.write_text("Temperature (K),Storage Modulus (MPa)\n"
                              + "".join(f"{t},{r}\n" for t, r in zip(x, responses, strict=True)))
            science = ["--rule", "dma_temperature_sweep", "--x", "temperature", "--y", "storage_modulus"]
        else:
            quantity = "time" if unit == "s" else "temperature"
            y_qty, y_unit, y_name = ("heat_flow", "W/g", "Heat Flow") if k.startswith("dsc") else ("force", "N", "Force")
            source.write_text(f"{quantity.title()},{y_name}\n{unit},{y_unit}\nA{index},A{index}\n"
                              + "".join(f"{t},{r}\n" for t, r in zip(x, responses, strict=True)))
            science = ["--rule", "dsc_curve" if k.startswith("dsc") else "ordinary_xy",
                       "--x", quantity, "--x-unit", unit, "--y", y_qty]
        digest[index] = file_sha256(source)
        args = ["--project-file", target] if saved is None else [
            "--append-to", target, "--expected-generation", saved["generation"]]
        if k == "dma_kelvin":
            args += ["--expected-project-id", saved["project_id"]]
        task = root / f"task-{index}"
        packet = call(f"source-{index}", "task", "create", "--source", source, *science, *args,
                      "--task-dir", task, "--full")
        if packet["status"] == "needs_input":
            selection = root / f"confirm-{index}.json"
            selection.write_text(json.dumps({"expected_question_id": packet["question"]["question_id"],
                                             "confirm_plan": True}))
            packet = call(f"confirmed-{index}", "task", "resume", task, "--response", selection, "--full")
        assert packet["status"] == "complete", packet
        records[index] = saved = packet["result"]
    assert len(set(digest.values())) == size+1
    return originals, digest, records, kinds


def _paper(call, wire, target, project, root, title, items):
    output, stage = root / f"artifact-{title}", root / f"issue-{title}"
    receipt = call(f"paper-{title}", "task", "paper", "start", "--paper-dir", stage,
                   "--request", wire(f"issue-{title}", {"version": 1, "mode": "review", "title": title,
                       "project_file": str(target), "expected_project_id": project, "out": str(output),
                       "items": items}))
    assert receipt["status"] == "needs_review" and not output.exists()
    done = call(f"paper-{title}-approved", "task", "paper", "approve", stage, "--review-id", receipt["review_id"])
    assert done["status"] == "complete"
    return output


def _item(pin, label, policy, panel_id=None):
    kind = {"kind": "page"} if panel_id is None else {"kind": "panel", "panel_id": panel_id}
    return {**kind, "policy": policy, "label": label, "expected_page": pin,
            "formats": ["pdf", "tiff_300", "source_data"]}


def _external_ruler(pdf, expected=None):
    import pymupdf
    from PIL import Image

    with pymupdf.open(pdf) as doc:
        page, = doc
        assert page.get_drawings()
        mm = tuple(x * 25.4 / 72 for x in (page.rect.width, page.rect.height))
        if expected:
            labels = [(float(s["text"]), s["bbox"], s["origin"][1])
                      for b in page.get_text("dict")["blocks"] for line in b.get("lines", ()) for s in line["spans"]
                      if re.fullmatch(r"-?\d+(\.\d+)?", s["text"].strip())]
            last = max(y for _, _, y in labels)
            points = sorted([(float(v), (box[0]+box[2])/2) for v, box, y in labels if abs(y-last) < .08],
                            key=lambda t: t[1])
            assert [v for v, _ in points] == pytest.approx(expected, abs=.011), points
            left, right = points[0][1], points[-1][1]
            assert right > left
            observed = [(x-left)/(right-left) for _, x in points]
            wanted = [(v-expected[0])/(expected[-1]-expected[0]) for v in expected]
            assert observed == pytest.approx(wanted, abs=.012), points
            span = (right-left)*25.4/72
        else:
            span = None

    with Image.open(pdf.with_name(f"{pdf.stem}_300dpi.tiff")) as raster:
        assert raster.info["dpi"] == pytest.approx((300, 300), abs=.01)
        assert tuple(raster.size) == pytest.approx(tuple(x*300/25.4 for x in mm), abs=3)
    return span


def _physical(pdf):
    fields = ("scientific_hash", "source_sha256", "sheet", "row_0", "column_0", "quantity", "point_index",
              "raw_value", "raw_unit", "mapped_value", "mapped_unit", "plotted_value", "plotted_unit")
    with pdf.with_name(f"{pdf.stem}_Source Data.csv").open(newline="") as handle:
        return sorted(tuple(row[k] for k in fields) for row in csv.DictReader(handle))


@pytest.mark.comprehensive
@pytest.mark.parametrize("size", [2, 8])
def test_physical_window_native_mixed_science_exact_paper_and_single_project_save(tmp_path, capsys, size):
    from sciplot_core.foundation.file_hashing import file_sha256

    target = (tmp_path / "Mixed independent acquisition windows.sciplot").resolve()
    call, wire = _cli(tmp_path, capsys)
    sources, digests, fixtures, kinds = _seed(tmp_path, call, target, size)
    plots = [f["plot_id"] for f in fixtures.values()]
    pid = fixtures[0]["project_id"]
    _layout(call, wire, target, "main", plots[:size], 244, 2, 110*((size+1)//2))
    _layout(call, wire, target, "si", plots[:size], 190, 2, 110*((size+1)//2))
    _layout(call, wire, target, "held", plots[:1], 190, 1, 110)
    names = ("main", "si", "held")
    pins = {n: _page(call, target, n, f"prior-{n}")["page_token"] for n in names}
    before = [_figure(call, target, f"before-figure-{i}", plot) for i, plot in enumerate(plots)]
    generation = before[0]["generation"]
    assert all(p["generation"] == generation for p in before)
    assert [before[i]["edit_targets"]["scale:x"]["viewport"]["quantity"] for i in (0, 1, size)] == [
        "temperature", "temperature", "time"]

    request = {"version": 6, "recipient": str(target), "expected_project_id": pid,
               "expected_generation": generation, "transfer_key": f"exact-temperature-{size}",
               "figures": [{"expected_revision": f["revision_token"], "label": f"Acquisition-{i}", "scale_id": "scale:x"}
                           for i, f in enumerate(before[:size])],
               "window": {"quantity": "temperature", "dimension": "x", "unit": "C", "domain": _DOMAIN,
                          "ticks": _TICKS, "out_of_range": "crop"},
               "page_rebinds": [{"expected_page": pins[n], "panels": [{"panel_id": f"m{i}", "recipient_plot_id": p}
                                                                    for i,p in enumerate(plots[:size])]}
                                for n in ("main", "si")]}

    def signature():
        return file_sha256(target), target.stat().st_ino

    def review(key, payload, *, code=0):
        receiver = tmp_path / f"review-{key}"
        return receiver, call(key, "project", "transfer-review", receiver, "--request", wire(key, payload), code=code)

    base = signature()
    if size == 2:
        invalid = deepcopy(request)
        invalid["figures"].append({"expected_revision": before[-1]["revision_token"], "label": "Time", "scale_id": "scale:x"})
        ptr, denied = review("wrong-quantity", invalid, code=1)
        assert denied["reason_code"] == "physical_axis_window_quantity_conflict" and signature() == base and not ptr.exists()
        denied_crop = deepcopy(request)
        denied_crop["window"]["out_of_range"] = "refuse"
        ptr, denied = review("implicit-crop", denied_crop, code=1)
        assert denied["reason_code"] == "physical_axis_window_crop_required" and signature() == base and not ptr.exists()
        empty = deepcopy(request)
        empty["window"].update(domain=[-55,-15], ticks=[-55,-35,-15])
        ptr, denied = review("empty-crop", empty, code=1)
        assert denied["reason_code"] == "figure_empty_visible_layer" and signature() == base and not ptr.exists()
        cancelled, cancelled_receipt = review("cancelled", {**request, "transfer_key": "no-save-cancel"})
        assert call("cancel", "project", "transfer-cancel", cancelled, "--review-id",
                    cancelled_receipt["review_id"])["status"] == "cancelled"
        assert signature() == base
        stale_stage, stale_receipt = review("stale-prospect", {**request, "transfer_key": "losing-review"})

    stage, pending = review("admitted", request)
    assert pending["status"] == "needs_review" and signature() == base
    assert len(pending["previews"]) == size+2
    report = pending["result"]["physical_window"]
    assert report["window"] == request["window"]
    assert len(report["edits"]) == size
    for i, facts in enumerate(report["edits"]):
        assert facts["plot_id"] == plots[i] and facts["crop"]
        assert {origin["sha256"] for origin in facts["orig_sources"]} == {digests[i]}
    assert {row["page_id"] for row in report["impact"] if row["action"] == "rebind"} == {"main", "si"}
    import pymupdf
    for proof in pending["previews"]:
        for n in ("before_path", "path"):
            with pymupdf.open(proof[n]) as doc:
                assert doc[0].get_drawings()
    for i, source in sources.items():
        assert file_sha256(source) == digests[i]
        source.rename(source.with_suffix(".offline"))
    approved = call("approved", "project", "transfer-approve", stage, "--review-id", pending["review_id"])
    assert approved["status"] == "complete" and signature() != base
    after = signature()
    assert call("replayed", "project", "transfer-approve", stage, "--review-id",
                pending["review_id"])["result"] == approved["result"]
    assert signature() == after
    for i, plot in enumerate(plots[:size]):
        current = _figure(call, target, f"after-figure-{i}", plot)
        assert current["revision"] == before[i]["revision"]+1
        assert current["scientific_hash"] == before[i]["scientific_hash"]
        assert current["edit_targets"]["scale:y"] == before[i]["edit_targets"]["scale:y"]
        viewport = current["edit_targets"]["scale:x"]["viewport"]
        expected = [v+273.15 if kinds[i]=="ordinary_kelvin" else v for v in _DOMAIN]
        assert viewport["domain"] == pytest.approx(expected)
    assert _figure(call, target, "untouched-time", plots[-1])["revision_token"] == before[-1]["revision_token"]

    new = {n: _page(call, target, n, f"after-{n}") for n in names}
    assert [new[n]["source_validation"] for n in names] == ["current", "current", "stale"]
    assert new["held"]["page_token"]["member_sha256"] == pins["held"]["member_sha256"]
    assert all(new[n]["revision"]==pins[n]["revision"]+1 for n in names[:2])
    if size == 2:
        loser = call("stale-adoption", "project", "transfer-approve", stale_stage, "--review-id",
                     stale_receipt["review_id"], code=1)
        assert loser["reason_code"] == "project_file_transfer_stale" and signature() == after
        stale, refused = review("stale-selector", {**request, "expected_generation": new["main"]["generation"],
                                                   "transfer_key": "cannot-reuse-old-pins"}, code=1)
        assert refused["reason_code"] == "project_file_physical_window_stale_figure"
        assert signature() == after and not stale.exists()
        current_tokens = {figure["revision_token"]["plot_id"]:figure["revision_token"]
                          for figure in approved["result"]["figures"]}
        selected = [{**f, "expected_revision": current_tokens[f["expected_revision"]["plot_id"]]}
                    for f in request["figures"]]
        pin = {"expected_page": new["held"]["page_token"],
               "panels": [{"panel_id": "m0", "recipient_plot_id": plots[0]}]}
        stale_page, refused = review("stale-page-pin", {**request, "expected_generation": new["main"]["generation"],
            "figures": selected, "page_rebinds": [pin], "transfer_key": "retained-pin-is-not-current"}, code=1)
        assert refused["reason_code"] == "project_file_physical_window_stale_page_pin"
        assert signature() == after and not stale_page.exists()

    k_index = 0
    other_index = 1 if size==2 else 2
    output = _paper(call, wire, target, pid, tmp_path, "Window-native-qualified", [
        _item(pins["main"], "Main-history", "exact"),
        _item(new["main"]["page_token"], "Main-current", "current"),
        _item(new["si"]["page_token"], "SI-current", "current"),
        _item(pins["held"], "Held-history", "exact"),
        _item(new["main"]["page_token"], "Wide-K", "current", f"m{k_index}"),
        _item(new["si"]["page_token"], "Narrow-K", "current", f"m{k_index}"),
        _item(new["main"]["page_token"], "Wide-C", "current", f"m{other_index}"),
        _item(new["si"]["page_token"], "Narrow-C", "current", f"m{other_index}"),
    ])
    assert signature() == after
    pdf = {p.stem.split("_",1)[1]:p for p in output.glob("*.pdf")}
    assert len(pdf)==8
    same = _physical(pdf["Main-current"])
    assert len(same) == size * 7 * 2
    assert _physical(pdf["Main-history"]) == same == _physical(pdf["SI-current"])
    assert {row[1] for row in same} == set(digests.values())-{digests[size]}
    for suffix, ticks in (("K", [x+273.15 for x in _TICKS]), ("C", _TICKS)):
        narrow = _external_ruler(pdf[f"Narrow-{suffix}"], ticks)
        wide = _external_ruler(pdf[f"Wide-{suffix}"], ticks)
        assert wide > narrow*1.2
    for name in ("Main-history", "Main-current", "SI-current", "Held-history"):
        _external_ruler(pdf[name])
    if size == 8:
        data = _physical(pdf["Wide-C"])
        projected = [(float(row[7]), float(row[11])) for row in data if row[5] == "x" and row[8] == "K"]
        assert len(projected)==7
        assert all(raw - plotted == pytest.approx(273.15) for raw, plotted in projected)
