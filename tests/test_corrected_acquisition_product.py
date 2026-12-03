"""One reviewed acquisition file advances one physical correction and two new comparisons."""

from copy import deepcopy
import json
from pathlib import Path
from shutil import copyfile
from statistics import mean, stdev
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook

from sciplot_core.foundation.file_hashing import file_sha256
from test_comparison_refresh_product import (
    _figure, _independent_numbers, _instrument, _intake, _item, _name_parts,
    _paper, _physical_triplet, _raw_signature, _record, _session, _signature, _stage, _stage_paper,
)
from test_scalar_checkpoint_product import _image_seal, _literals, _map, _map_oracle


def _correct_grouped(original, revised):
    book = load_workbook(original["file"])
    try:
        sheet = book["Measured strength"]
        assert sheet["C2"].value == 19 and sheet["A2"].value == "S01" and sheet["B2"].value == "Dry"
        sheet["C2"] = 19.75
        book.save(revised)
    finally:
        book.close()
    before = load_workbook(original["file"],read_only=True)
    after = load_workbook(revised,read_only=True)
    try:
        assert before.sheetnames == after.sheetnames
        changed = [(name,row,column,old,new) for name in before.sheetnames
                   for row,(left,right) in enumerate(zip(before[name].values,after[name].values,strict=True))
                   for column,(old,new) in enumerate(zip(left,right,strict=True)) if old != new]
        assert changed == [("Measured strength",1,2,19,19.75)]
    finally:
        before.close()
        after.close()
    expected = deepcopy(original["strength"])
    expected["S01","Dry"][0] = 19.75
    return {**original,"file":revised,"sha":file_sha256(revised),"strength":expected}


def _reference_strength(rows, workbook, samples, repeats):
    for (sample, condition), values in workbook["strength"].items():
        group = [row for row in rows if (row["sample"],row["condition"]) == (sample,condition)]
        raw = [row for row in group if row["record"] == "replicate"]
        assert [float(row["raw_value"]) for row in raw] == pytest.approx(values)
        start = 1 + (samples.index(sample)*2 + ("Dry","Wet").index(condition))*repeats
        assert [int(row["row_0"]) for row in raw] == list(range(start,start+repeats))
        assert {(row["source_sha256"],row["sheet"],row["column_0"],row["raw_unit"]) for row in raw} == {
            (workbook["sha"],"Measured strength","2","MPa")}
        statistics = {row["record"]:float(row["statistic_value"]) for row in group
                      if row["record"] in {"mean","sample_sd","n"}}
        assert statistics == pytest.approx({"mean":mean(values),"sample_sd":stdev(values),"n":len(values)})
    return next(float(row["statistic_value"]) for row in rows
                if (row["sample"],row["condition"],row["record"]) == ("S01","Dry","mean"))


def _pages(call, archive, label):
    return {row["page_id"]:row["page_token"]
            for row in call(label,"compose","archive-list",archive)["pages"]}


def _catalog(call, archive, label):
    return {row["figure_id"]:row["plot_id"] for row in call(label,"project","catalog",archive)["items"]}


def _body(receipt, old, corrected, incoming, names, repeats, map_observed, page, base, source):
    ordinary = _intake(Path("unused-project.sciplot"),"new",incoming,names,repeats,map_observed)
    dma = next(row["request"]["intent"] for row in ordinary["items"] if row["id"] == "new-dma")
    return {
        "mode":"review","expected_project_id":receipt["project_id"],"expected_generation":page["generation"],
        "idempotency_key":"correct-reference-and-add-measured-experiment",
        "operations":[
            {"kind":"workbook_correction","shared_source":source,"source":str(corrected["file"])},
            {"kind":"new_acquisition","figure_id":"new-dma","source":str(incoming["file"]),"intent":dma},
            {"kind":"new_acquisition","figure_id":"new-map",**map_observed},
        ],
        "new_comparisons":[
            {"figure_id":"comparison-dma","reference_revision":base["reference-dma"],
             "observed_figure_id":"new-dma","condition":{"reference":"DMA-1Hz-2Kmin","observed":"DMA-1Hz-2Kmin"},
             "specimens":[{"reference":label,"observed":label} for label in names],
             "acquisition":{"reference":[_record(old,"dma",names)],"observed":[_record(incoming,"dma",names)]}},
            {"figure_id":"comparison-map","reference_revision":base["reference-map"],
             "observed_figure_id":"new-map","condition":{"reference":"calibrated Pa plane","observed":"calibrated Pa plane"}},
        ],
        "comparison_page":{"id":"paired-new","name":"Measured independent panels","width_mm":235,"height_mm":270},
        "page_rebinds":[{"expected_page":page,
                         "panels":[{"panel_id":"reference-strength","recipient_plot_id":base["reference-strength"]["plot_id"]}]}],
    }


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_correction_and_new_physical_acquisition_one_native_checkpoint(tmp_path,samples):
    call,wire = _session(tmp_path)
    archive = tmp_path/"Corrected experiment.sciplot"
    old = _instrument(tmp_path/"Reference instrument.xlsx",[f"S{i+1:02}" for i in range(samples)],0,
                      4 if samples == 2 else 15,13 if samples == 2 else 33)
    names = list(dict.fromkeys(sample for sample,_condition in old["strength"]))
    repeats = len(old["strength"]["S01","Dry"])
    incoming = _instrument(tmp_path/"Independent experiment.xlsx",names,1,repeats,13 if samples == 2 else 33)
    corrected = _correct_grouped(old,tmp_path/"Reference instrument correction.xlsx")
    maps = [_map(tmp_path/f"Original calibrated map {side}.xlsx",samples,side) for side in range(2)]
    map_paths = [Path(row["source"]) for row in maps]
    map_hashes = [file_sha256(path) for path in map_paths]
    map_literals = [_literals(path) for path in map_paths]
    assert ((1,1) in map_literals[1]) == (samples == 2)
    assert map_literals[1][2,1][1] is None

    baseline = _stage(call,wire,tmp_path,"reference",_intake(archive,"reference",old,names,repeats,maps[0]))
    pid = baseline["project_id"]
    tokens = {row["figure_id"]:row["revision_token"] for row in baseline["figures"]}
    map_panel = [
        {"op":"create_page","name":"Unselected prior map","width_mm":141,"height_mm":117,"rows":1,"columns":1},
        {"op":"add_figure","id":"held-map","plot_id":tokens["reference-map"]["plot_id"],"row":0,"column":0},
    ]
    call("add-unselected-page","compose","archive-apply",archive,"--page","held-map","--operations",
         "@"+str(wire("map-page",map_panel)))
    pages = _pages(call,archive,"baseline-pages")
    authority = call("bound-original","project","sources",archive)
    source, = [{name:row[name] for name in ("source_id","sha256")} for row in authority["sources"]
               if row["sha256"] == old["sha"]]
    initial = _signature(archive)
    archived = _paper(call,wire,tmp_path,archive,pid,"Original-issued-reference",[
        _item("page","Reference","current",pages["reference"]),_item("page","HeldMap","current",pages["held-map"])])
    prior_issue = {item.name:_signature(item) for item in archived.iterdir() if item.is_file()}
    issued = _name_parts(archived)
    prior_reference = _physical_triplet(issued["Reference"])
    prior_mean = _reference_strength(prior_reference["rows"],old,names,repeats)

    request = _body(baseline,old,corrected,incoming,names,repeats,maps[1],pages["reference"],tokens,source)

    def change(label,body,*,target=archive,success=True):
        return call(label,"plot","replace-series-source",target,"--request",wire(label,body),"--direct",success=success)

    wrong = deepcopy(request)
    wrong["operations"][0]["shared_source"]["sha256"] = "0"*64
    assert change("refuse-unproven-original",wrong,success=False)["status"] == "failed"
    duplicate = deepcopy(request)
    duplicate["operations"][2]["source"] = str(map_paths[0])
    assert change("refuse-retained-original-as-new",duplicate,success=False)["status"] == "failed"
    wrapped = tmp_path / "Repackaged original scalar map.xlsx"
    copyfile(map_paths[0], wrapped)
    with ZipFile(wrapped, "a") as same:
        same.comment = b"Different archive wrapper, identical original workbook members"
    assert file_sha256(wrapped) != file_sha256(map_paths[0])
    duplicate["operations"][2]["source"] = str(wrapped)
    if samples == 8:
        # The exact archived measurement must not become a new run merely
        # because the current selection excludes one trailing physical row.
        subset = change("refuse-repackaged-original-subset-as-new",duplicate,success=False)
        assert subset.get("reason_code") == "checkpoint_comparison_same_scalar_acquisition", subset.get("status")
        assert _signature(archive) == initial
    duplicate["operations"][2]["heatmap"] = deepcopy(maps[0]["heatmap"])
    refused = change("refuse-repackaged-original-as-new",duplicate,success=False)
    assert refused.get("reason_code") == "checkpoint_comparison_same_scalar_acquisition", refused.get("status")
    workbook = load_workbook(wrapped)
    try:
        workbook.properties.title = "A different document title does not identify a new measurement"
        workbook.save(wrapped)
    finally:
        workbook.close()
    assert file_sha256(wrapped) != file_sha256(map_paths[0])
    unchanged = change("refuse-same-observations-after-xml-resave",duplicate,success=False)
    assert unchanged["reason_code"] == "checkpoint_comparison_same_scalar_acquisition"
    assert _signature(archive) == initial
    pending = change("prepare-one-experiment",request)
    assert pending["status"] == "needs_review" and _signature(archive) == initial
    assert len(pending["images"]) == 5
    assert len({image["plot_id"] for image in pending["images"]}) == 5
    for image in pending["images"]:
        assert image["scientific_audit"] == "passed"
        _image_seal(image["preview"])
    old_strength = tokens["reference-strength"]["plot_id"]
    strength_image, = [image for image in pending["images"] if image["plot_id"] == old_strength]
    _image_seal(strength_image["before_preview"])
    assert strength_image["before_revision"] == tokens["reference-strength"]
    grouped, = pending["grouped_corrections"]
    assert grouped["plot_id"] == old_strength and grouped["changed_groups"] == 1
    assert grouped["axes"]["y"]["unit"] == "MPa"
    example, = grouped["examples"]
    assert (example["sample"],example["condition"]) == ("S01","Dry")
    for role, workbook in (("before",old),("after",corrected)):
        values = workbook["strength"]["S01","Dry"]
        assert example[role] == pytest.approx({"mean":mean(values),"sd":stdev(values),"n":len(values)})
    assert example["mean_change"] == pytest.approx(.1875 if samples == 2 else .05)
    reports = {row["figure_id"]:row for row in pending["new_comparisons"]}
    assert set(reports) == {"comparison-dma","comparison-map"}
    for family in ("dma","map"):
        report = reports[f"comparison-{family}"]
        assert report["status"] == "comparable" and report["reference_revision"] == tokens[f"reference-{family}"]
        assert report["reference_before"] == tokens[f"reference-{family}"]
    assert reports["comparison-dma"]["counts"]["matched"] == (23 if samples == 2 else 255)
    assert reports["comparison-map"]["counts"]["matched"] == (14 if samples == 2 else 33)

    if samples == 2:
        stale_target = tmp_path/"External save then late approval.sciplot"
        copyfile(archive,stale_target)
        stale = change("prepare-late-control",{**request,"idempotency_key":"held-external-science-order"},target=stale_target)
        from test_project_file_append import _save_axis_revision

        _save_axis_revision(stale_target,tokens["reference-dma"]["plot_id"],"Temperature (independent save)")
        known = _signature(stale_target)
        refused = change("refuse-after-intervening-write",stale["apply_request"],target=stale_target,success=False)
        assert refused["reason_code"] == "project_file_generation_conflict" and _signature(stale_target) == known
        incoming_data = map_paths[1].read_bytes()
        try:
            map_paths[1].write_bytes(map_paths[0].read_bytes())
            refused = change("refuse-after-input-drift",pending["apply_request"],success=False)
            assert refused["reason_code"] == "checkpoint_source_changed" and _signature(archive) == initial
        finally:
            map_paths[1].write_bytes(incoming_data)

    saved = change("single-archive-approval",pending["apply_request"])
    assert saved["status"] == "saved" and _signature(archive) != initial
    assert {row["plot_id"] for row in saved["modified"]} == {old_strength}
    assert len(saved["created"]) == 4
    names_after = _catalog(call,archive,"saved-catalog")
    assert set(names_after) == {*tokens,"new-dma","new-map","comparison-dma","comparison-map"}
    assert {row["plot_id"] for row in saved["created"]} == {names_after[key] for key in names_after.keys()-tokens.keys()}
    for key in ("reference-dma","reference-map"):
        assert _figure(call,archive,f"reference-unchanged-{key}",tokens[key]) == tokens[key]

    for original in [old["file"],corrected["file"],incoming["file"],*map_paths]:
        original.rename(original.with_suffix(".offline"))
    offline = archive.rename(tmp_path/"Experiment source files offline.sciplot")
    saved_file = _signature(offline)
    replay = change("lookup-moved-offline",{**pending["apply_request"],"mode":"lookup"},target=offline)
    assert replay["status"] == "already_saved" and replay["created"] == saved["created"]
    assert replay["modified"] == saved["modified"] and _signature(offline) == saved_file
    current = _pages(call,offline,"current-pages-after-save")
    assert current["reference"]["revision"] == pages["reference"]["revision"]+1
    assert current["held-map"]["member_sha256"] == pages["held-map"]["member_sha256"]
    assert current["paired-new"]["revision"] == 0

    stale_source,_,discard = _stage_paper(call,wire,tmp_path,offline,pid,"Prior-revision-is-not-current",[
        _item("page","WrongCurrent","current",pages["reference"])],success=False)
    assert stale_source["status"] == "failed" and not discard.exists() and _signature(offline) == saved_file
    completed = _paper(call,wire,tmp_path,offline,pid,"Selected-new-current-and-intact-history",[
        _item("page","CorrectedReference","current",current["reference"]),
        _item("page","NewMeasuredPair","current",current["paired-new"]),
        _item("page","ExactPriorReference","exact",pages["reference"]),
        _item("page","HeldReferenceMap","current",current["held-map"]),
    ])
    selections = {label:_physical_triplet(path) for label,path in _name_parts(completed).items()}
    assert _signature(offline) == saved_file
    assert {item.name:_signature(item) for item in archived.iterdir() if item.is_file()} == prior_issue
    historical = selections["ExactPriorReference"]
    assert _raw_signature(historical) == _raw_signature(prior_reference)
    assert historical["pixels"] == prior_reference["pixels"]
    unchanged = selections["HeldReferenceMap"]
    old_map = _physical_triplet(issued["HeldMap"])
    assert _raw_signature(unchanged) == _raw_signature(old_map) and unchanged["pixels"] == old_map["pixels"]
    mean_now = _reference_strength(selections["CorrectedReference"]["rows"],corrected,names,repeats)
    assert mean_now-prior_mean == pytest.approx(.1875 if samples == 2 else .05)
    paired = selections["NewMeasuredPair"]
    _independent_numbers(paired,old,{**incoming,"strength":{}},names)
    for row in paired["rows"]:
        if row["record"] != "comparison_coordinate":
            continue
        operation = json.loads(row["operation"])
        if operation["family"] == "dma":
            source = old if operation["role"] == "reference" else incoming
            assert operation["recorded_acquisition"]["run_id"] == source["records"][1][0]
            assert operation["recorded_acquisition"]["protocol_id"] == "DMA-1Hz-2Kmin"
    deltas = _map_oracle(paired,*map_literals,*map_hashes)
    assert len(deltas) == (14 if samples == 2 else 33) and set(deltas.values()) == {1.0}
