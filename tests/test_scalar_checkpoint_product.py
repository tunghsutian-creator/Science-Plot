"""Correct two original workbooks with one native checkpoint and recover exact output."""

import json
from copy import deepcopy
from pathlib import Path
from shutil import copyfile

import pytest
from openpyxl import Workbook, load_workbook

from sciplot_core.foundation.file_hashing import file_sha256
from test_comparison_refresh_product import (
    _figure, _independent_numbers, _instrument, _intake, _item, _name_parts, _paper,
    _physical_triplet, _raw_signature, _refresh_request, _session, _signature, _stage,
)


def _map(path, samples, role):
    width, height = (5, 3) if samples == 2 else (7, 5)
    book = Workbook()
    sheet = book.active
    sheet.title = "Measured scalar map"
    sheet.append(("X position", "Y height", "Z response"))
    sheet.append(("mm", "mm", "Pa"))
    for y in range(height):
        for x in range(width):
            if role and samples == 8 and (x, y) == (1, 1):
                continue
            value = None if role and (x, y) == (2, 1) else (3*x+y)/4 + role
            sheet.append((x, y, value))
    choice = {"sheet":sheet.title,"header_rows":[0],"unit_row":1,"data_start_row":2,"data_end_row":sheet.max_row}
    book.save(path)
    book.close()
    return {"source":str(path),"heatmap":{"table_selection":choice,"column_indices":{"x":0,"y":1,"z":2},
        "grid":{"x_values":list(range(width)),"y_values":list(range(height))}}}


def _literals(path):
    book = load_workbook(path, read_only=True)
    try:
        sheet = book["Measured scalar map"]
        return {(x,y):(index,z) for index,(x,y,z) in enumerate(sheet.values) if index >= 2}
    finally:
        book.close()


def _edit_scalar(source, destination, cell, value):
    book = load_workbook(source)
    try:
        book["Measured scalar map"][cell] = value
        book.save(destination)
    finally:
        book.close()


def _map_oracle(triplet, reference, observed, reference_sha, observed_sha):
    rows = triplet["rows"]
    seen = {}
    deltas = {}
    for row in rows:
        if not row["operation"].startswith("{"):
            continue
        entry = json.loads(row["operation"])
        if entry.get("family") != "scalar":
            continue
        point = (entry["pair"]["x"], entry["pair"]["y"])
        if row["record"] == "comparison_difference":
            assert row["statistic_unit"] == "Pa" and point not in deltas
            deltas[point] = float(row["statistic_value"])
        elif row["record"] == "comparison_coordinate" and row["quantity"] == "z":
            role = row["series_label"]
            assert (role,point) not in seen
            assert row["source_sha256"] == {"reference":reference_sha,"observed":observed_sha}[role]
            assert row["sheet"] == "Measured scalar map" and row["column_0"] == "2" and row["raw_unit"] == "Pa"
            seen[role,point] = (int(row["row_0"]), float(row["raw_value"]) if row["raw_value"] else None)
    expected = {(role,point):literal for role,table in (("reference",reference),("observed",observed))
                for point,literal in table.items()}
    assert seen == expected
    assert deltas == {point: observed[point][1] - reference[point][1]
                      for point in observed.keys() & reference.keys()
                      if observed[point][1] is not None and reference[point][1] is not None}
    return deltas


def _pages(call, wire, archive, comparison, references):
    layouts = {"Main":[comparison[k] for k in ("grouped","dma","scalar")],
               "SI":[comparison[k] for k in ("scalar","dma","grouped")],
               "Reference":[references["scalar"]]}
    for name, tokens in layouts.items():
        operations = [{"op":"create_page","name":name,"width_mm":340 if name != "Reference" else 142,
                       "height_mm":125,"rows":1,"columns":len(tokens)}]
        operations.extend({"op":"add_figure","id":f"p-{i}","plot_id":token["plot_id"],"row":0,"column":i}
                          for i,token in enumerate(tokens))
        call(f"add-{name}","compose","archive-apply",archive,"--page",f"paper-{name.lower()}","--operations",
             "@"+str(wire(f"{name}-ops",operations)))
    return _pins(call,archive,"prior-layouts"),layouts


def _pins(call,archive,label):
    call_result = call(label,"compose","archive-list",archive)["pages"]
    return {name:item["page_token"] for name in ("Main","SI","Reference")
            for item in call_result if item["page_id"] == f"paper-{name.lower()}"}


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_measured_scalar_checkpoint_two_originals_one_save_and_exact_prior_issue(tmp_path,samples):
    call, wire = _session(tmp_path)
    p = tmp_path/"Editable measurements.sciplot"
    names = [f"S{i+1:02}" for i in range(samples)]
    repeats, points = (4,13) if samples == 2 else (15,33)
    a = _instrument(tmp_path/"Reference workbook.xlsx",names,0,repeats,points)
    b = _instrument(tmp_path/"Observed workbook.xlsx",names,1,repeats,points)
    fixed = _instrument(tmp_path/"Corrected workbook.xlsx",names,1,repeats,points,corrected=True)
    maps = [_map(tmp_path/f"Original map {role}.xlsx",samples,role) for role in range(2)]
    scalar_paths = [Path(item["source"]) for item in maps]
    old_map_digests = [file_sha256(path) for path in scalar_paths]
    patched_map = tmp_path/"Corrected observed map.xlsx"
    _edit_scalar(scalar_paths[1],patched_map,"C3",8)
    new_map_digest = file_sha256(patched_map)
    maps_a, maps_b, maps_fixed = [_literals(path) for path in [*scalar_paths,patched_map]]
    assert maps_b[(0,0)] == (2,1) and maps_fixed[(0,0)] == (2,8)
    assert {key for key in maps_fixed if maps_fixed[key] != maps_b[key]} == {(0,0)}
    assert maps_b[(2,1)][1] is None
    assert ((1,1) in maps_b) == (samples == 2)

    prior = _stage(call,wire,tmp_path,"reference",_intake(p,"reference",a,names,repeats,maps[0]))
    paired = _stage(call,wire,tmp_path,"observed",_intake(p,"observed",b,names,repeats,maps[1],baseline=prior,first=a))
    pid = paired["project_id"]
    descriptions = {row["kind"]:row for row in paired["comparisons"]}
    ids = {row["figure_id"]:row["revision_token"] for row in paired["figures"]}
    comparison = {key:ids[value["figure_id"]] for key,value in descriptions.items()}
    references = {key:value["reference_revision"] for key,value in descriptions.items()}
    before_pins, layouts = _pages(call,wire,p,comparison,references)
    sources = call("source-authority","project","sources",p)
    selected = {row["sha256"]:{key:row[key] for key in ("source_id","sha256")} for row in sources["sources"]}
    initial = _signature(p)
    old_folder = _paper(call,wire,tmp_path,p,pid,"Issued-before-correction",[
        _item("page",f"{name}Original","current",before_pins[name]) for name in layouts])
    old_issued = {item.name:_signature(item) for item in old_folder.iterdir() if item.is_file()}
    before_main = _physical_triplet(_name_parts(old_folder)["MainOriginal"])
    assert _map_oracle(before_main,maps_a,maps_b,*old_map_digests)[0,0] == 1

    request = _refresh_request(pid,sources,selected[b["sha"]],
        {"main":before_pins["Main"],"si":before_pins["SI"]},comparison,descriptions,a,fixed,names)
    request["idempotency_key"] = "two-verified-originals-three-families"
    request["operations"].append({"kind":"workbook_correction","shared_source":selected[old_map_digests[1]],
                                  "source":str(patched_map)})
    request["comparison_updates"].append({"expected_revision":comparison["scalar"],"action":"refresh",
        "operands":{side:descriptions["scalar"][f"{side}_revision"] for side in ("reference","observed")}})
    request["page_rebinds"] = [{"expected_page":before_pins[name],"panels":[
        {"panel_id":f"p-{i}","recipient_plot_id":token["plot_id"]} for i,token in enumerate(layouts[name])]}
        for name in ("Main","SI")]

    def checkpoint(label,payload,*,success=True,target=p):
        return call(label,"plot","replace-series-source",target,"--request",wire(label,payload),"--direct",success=success)

    wrong_digest = deepcopy(request)
    wrong_digest["idempotency_key"] = "wrong-retained-map-sha"
    wrong_digest["operations"][1]["shared_source"]["sha256"] = "0" * 64
    assert checkpoint("wrong-retained-map-sha",wrong_digest,success=False)["status"] == "failed"
    assert _signature(p) == initial

    for label, cell, value in (("different-x","A3",.125),("new-blank","C3",None),("changed-unit","C2","kPa")):
        invalid = tmp_path/f"{label}.xlsx"
        _edit_scalar(scalar_paths[1],invalid,cell,value)
        attempt = deepcopy(request)
        attempt["idempotency_key"] = label
        attempt["operations"][1]["source"] = str(invalid)
        assert checkpoint(label,attempt,success=False)["status"] == "failed"
        assert _signature(p) == initial

    held = checkpoint("refresh-review",request)
    assert held["status"] == "needs_review" and _signature(p) == initial
    affected = {token["plot_id"] for token in comparison.values()} | {
        entry["observed_revision"]["plot_id"] for entry in descriptions.values()}
    assert {row["plot_id"] for row in held["images"]} == affected and len(held["images"]) == len(affected)
    for row in held["images"]:
        assert row["scientific_audit"] == "passed"
        for key in ("before_preview","preview"):
            assert file_sha256(Path(row[key]["path"])) == row[key]["sha256"]
    impact = {row["plot_id"]:row for row in held["comparison_impact"]}
    assert set(impact) == {token["plot_id"] for token in comparison.values()}
    assert all(row["status"] == "refreshed" for row in impact.values())
    change = impact[comparison["scalar"]["plot_id"]]["after"]["scalar_values"]
    assert change["changed_pairs"] == 1
    assert change["examples"] == [{"x":0.0,"y":0.0,"before":{"reference":0.0,"observed":1.0,"delta":1.0},
                                  "after":{"reference":0.0,"observed":8.0,"delta":8.0}}]
    if samples == 2:
        cancelled_request = {**request,"idempotency_key":"cancel-mixed-science"}
        cancelled = checkpoint("cancel-review",cancelled_request)
        assert checkpoint("cancel-reviewed",{**cancelled["apply_request"],"mode":"cancel"})["status"] == "cancelled"
        assert _signature(p) == initial
        copy = tmp_path/"Competing external save.sciplot"
        copyfile(p,copy)
        race = checkpoint("competing-review",{**request,"idempotency_key":"competing-writer-control"},target=copy)
        assert race["status"] == "needs_review"
        from test_project_file_append import _save_axis_revision

        _save_axis_revision(copy,descriptions["dma"]["observed_revision"]["plot_id"],"Independent native edit")
        before_race = _signature(copy)
        stale = checkpoint("competing-save",race["apply_request"],success=False,target=copy)
        assert stale["reason_code"] == "project_file_generation_conflict" and _signature(copy) == before_race
        assert _signature(p) == initial

    saved = checkpoint("one-approval",held["apply_request"])
    assert saved["status"] == "saved"
    assert {entry["plot_id"] for entry in saved["modified"]} == affected
    assert _signature(p) != initial
    moved = p.rename(tmp_path/"Moved and offline.sciplot")
    for original in [a["file"],b["file"],fixed["file"],*scalar_paths,patched_map]:
        original.rename(original.with_suffix(".offline"))
    current_sig = _signature(moved)
    replay = checkpoint("lost-reply-lookup",{**held["apply_request"],"mode":"lookup"},target=moved)
    assert replay["status"] == "already_saved" and replay["modified"] == saved["modified"]
    assert _signature(moved) == current_sig
    after_pins = _pins(call,moved,"current-layouts")
    assert after_pins["Reference"]["member_sha256"] == before_pins["Reference"]["member_sha256"]
    for key in ("Main","SI"):
        assert after_pins[key]["revision"] == before_pins[key]["revision"] + 1
    for key,token in references.items():
        assert _figure(call,moved,f"unchanged-reference-{key}",token) == token

    observed_token = descriptions["scalar"]["observed_revision"]
    current_raw_map = next(item for item in saved["modified"] if item["plot_id"] == observed_token["plot_id"])
    after_folder = _paper(call,wire,tmp_path,moved,pid,"Selected-current-and-exact-historical",[
        *[_item("page",f"{name}Current","current",after_pins[name]) for name in layouts],
        *[_item("page",f"{name}Archived","exact",before_pins[name]) for name in ("Main","SI")],
        _item("figure","RawMapCurrent","current",current_raw_map),
        _item("figure","RawMapArchived","exact",observed_token),
    ])
    assert _signature(moved) == current_sig
    assert {item.name:_signature(item) for item in old_folder.iterdir() if item.is_file()} == old_issued
    after_pdfs = _name_parts(after_folder)
    for name in ("Main","SI"):
        current = _physical_triplet(after_pdfs[f"{name}Current"])
        past = _physical_triplet(after_pdfs[f"{name}Archived"])
        original = _physical_triplet(_name_parts(old_folder)[f"{name}Original"])
        assert _raw_signature(past) == _raw_signature(original) and past["pixels"] == original["pixels"]
        _independent_numbers({"rows":[r for r in current["rows"] if r["plot_id"] != comparison["scalar"]["plot_id"]]},
                             a,fixed,names)
        delta = _map_oracle(current,maps_a,maps_fixed,old_map_digests[0],new_map_digest)
        assert delta[0,0] == 8 and delta.keys() == _map_oracle(past,maps_a,maps_b,*old_map_digests).keys()
    for label,literal,digest in (("RawMapCurrent",maps_fixed,new_map_digest),
                                 ("RawMapArchived",maps_b,old_map_digests[1])):
        raw_z = [r for r in _physical_triplet(after_pdfs[label])["rows"]
                 if r["record"] == "coordinate" and r["quantity"] == "z"]
        assert len(raw_z) == len(literal)
        assert {r["source_sha256"] for r in raw_z} == {digest}
        assert {(int(r["row_0"]),float(r["raw_value"]) if r["raw_value"] else None) for r in raw_z} == set(literal.values())
        assert all((r["sheet"],r["column_0"],r["raw_unit"]) == ("Measured scalar map","2","Pa") for r in raw_z)
    reference = _physical_triplet(after_pdfs["ReferenceCurrent"])
    reference_prior = _physical_triplet(_name_parts(old_folder)["ReferenceOriginal"])
    assert _raw_signature(reference) == _raw_signature(reference_prior) and reference["pixels"] == reference_prior["pixels"]
