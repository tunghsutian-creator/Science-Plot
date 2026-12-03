"""Correct two original workbooks with one native checkpoint and recover exact output."""

from base64 import b64decode
from hashlib import sha256
import json
import os
from copy import deepcopy
from pathlib import Path
from shutil import copyfile
import sys

import pytest
from openpyxl import Workbook, load_workbook

from sciplot_core.foundation.file_hashing import file_sha256
from test_comparison_refresh_product import (
    _figure, _independent_numbers, _instrument, _intake, _item, _name_parts, _paper,
    _physical_triplet, _raw_signature, _refresh_request, _session, _signature, _stage, _stage_paper,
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
    _scientific_acceptance(tmp_path,samples,relocate_held=False)


@pytest.mark.comprehensive
@pytest.mark.skipif(sys.platform != "darwin", reason="native same-file custody relies on the macOS instance witness")
@pytest.mark.parametrize("samples",[2,8])
def test_single_file_renames_preserve_held_science_typed_edit_and_selected_issue(tmp_path,samples,monkeypatch):
    _scientific_acceptance(tmp_path,samples,relocate_held=True,monkeypatch=monkeypatch)


def _scientific_acceptance(tmp_path,samples,*,relocate_held,monkeypatch=None):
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

    first_intake = _intake(p,"reference",a,names,repeats,maps[0])
    if relocate_held:
        ordinary_original = tmp_path/"Literal impact trace.csv"
        ordinary_original.write_text("Time,Force\ns,N\nImpact,Impact\n"+
            "".join(f"{i/2},{i*(points-i)/10}\n" for i in range(points)))
        first_intake["items"].append({"id":"held-ordinary","label":"Impact trace","request":{
            "version":1,"action":"create","sources":[str(ordinary_original)],"intent":{
                "rule_id":"ordinary_xy","x":{"quantity":"time","unit":"s"},"y":{"quantity":"force","unit":"N"}}}})
        first_intake["archive_review"]["pages"][0]["panels"].append({"item_id":"held-ordinary","row":1,"column":1})
    prior = _stage(call,wire,tmp_path,"reference",first_intake)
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

    active = _held_checkpoint_move(tmp_path,p,checkpoint,held,samples) if relocate_held else p
    saved = checkpoint("one-approval",held["apply_request"],target=active)
    assert saved["status"] == "saved"
    assert {entry["plot_id"] for entry in saved["modified"]} == affected
    assert _signature(active) != initial
    moved = active if relocate_held else p.rename(tmp_path/"Moved and offline.sciplot")
    originals = [a["file"],b["file"],fixed["file"],*scalar_paths,patched_map]
    if relocate_held:
        originals.append(ordinary_original)
    for original in originals:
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
    items = [
        *[_item("page",f"{name}Current","current",after_pins[name]) for name in layouts],
        *[_item("page",f"{name}Archived","exact",before_pins[name]) for name in ("Main","SI")],
        _item("figure","RawMapCurrent","current",current_raw_map),
        _item("figure","RawMapArchived","exact",observed_token),
    ]
    if relocate_held:
        ordinary = next(row["revision_token"] for row in prior["figures"] if row["figure_id"] == "held-ordinary")
        moved = _held_typed_move(tmp_path,moved,call,wire,description=ordinary,samples=samples,monkeypatch=monkeypatch)
        current_sig = _signature(moved)
        # Layout membership did not change, but current selections are refreshed to
        # the post-typed-save generation before parking the independent paper.
        latest_pins = _pins(call,moved,"after-typed-unchanged-layouts")
        for i,name in enumerate(layouts):
            assert after_pins[name]["member_sha256"] == latest_pins[name]["member_sha256"]
            items[i]["expected_page"] = latest_pins[name]
        moved, after_folder = _held_paper_move(tmp_path,moved,call,wire,pid,items)
    else:
        after_folder = _paper(call,wire,tmp_path,moved,pid,"Selected-current-and-exact-historical",items)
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


def _move_same_file(path,destination):
    destination.parent.mkdir(exist_ok=True)
    old_stat, digest = path.stat(), file_sha256(path)
    path.rename(destination)
    new_stat = destination.stat()
    assert not path.exists()
    assert (old_stat.st_dev,old_stat.st_ino,old_stat.st_birthtime) == (
        new_stat.st_dev,new_stat.st_ino,new_stat.st_birthtime)
    assert file_sha256(destination) == digest
    return destination


def _image_seal(*descriptors):
    seal = []
    for item in descriptors:
        path = Path(item["path"])
        file = path.stat()
        assert file_sha256(path) == item["sha256"]
        seal.append((path,file.st_dev,file.st_ino,file.st_mtime_ns,item["sha256"]))
    return seal


def _held_checkpoint_move(root,archive,checkpoint,held,samples):
    token = held["apply_request"]
    preview = {**token,"mode":"review_preview"}
    original = checkpoint("held-correction-old-preview",preview)
    assert original["review_id"] == held["review_id"]
    seal = _image_seal(*(image[side] for image in original["images"] for side in ("before_preview","preview")))
    initial = _signature(archive)
    moved = _move_same_file(archive,root/"new scientific folder"/"Held scientific correction.sciplot")
    if samples == 2:
        unrelated = root/"Unrelated identical archive.sciplot"
        copyfile(moved,unrelated)
        copy_signature = _signature(unrelated)
        assert copy_signature[0] == initial[0] and copy_signature[1] != initial[1]
        assert checkpoint("held-correction-refuse-copy",token,target=unrelated,success=False)["status"] == "failed"
        assert _signature(unrelated) == copy_signature
        os.link(moved,archive)
        try:
            assert checkpoint("held-correction-refuse-hardlink",token,target=moved,success=False)["status"] == "failed"
            assert _signature(archive) == _signature(moved) == initial
        finally:
            archive.unlink()
    lookup = checkpoint("held-correction-moved-lookup",{**token,"mode":"lookup"},target=moved)
    assert lookup["status"] == "pending" and lookup["review_id"] == held["review_id"]
    recovered = checkpoint("held-correction-moved-preview",preview,target=moved)
    assert recovered["review_id"] == held["review_id"] and recovered["apply_request"] == token
    assert Path(recovered["project_file"]) == moved
    assert recovered["comparison_impact"] == original["comparison_impact"]
    assert _image_seal(*(image[side] for image in recovered["images"] for side in ("before_preview","preview"))) == seal
    assert _signature(moved) == initial and not archive.exists()
    return moved


def _held_typed_move(root,archive,call,wire,*,description,samples,monkeypatch):
    plot = description["plot_id"]
    observed = call("typed-original-open","plot","open",archive,"--figure",plot,"--direct")
    series = next(key for key,item in observed["edit_targets"].items() if "series.display_label" in item["properties"])
    request = {"mode":"plan","plot_id":plot,"base_revision":description["revision"],
               "expected_project_id":observed["project_id"],"expected_revision":description,
               "idempotency_key":"held-call-native-display-only","edits":[
                   {"property":"axis.label","target_id":"axis:y","value":"Force (measured, N)"},
                   {"property":"series.display_label","target_id":series,"value":"Impact trace measured"}]}

    def intent(label,target,body,*,success=True):
        return call(label,"plot","intent",target,"--request",wire(label,body),"--direct",success=success)

    initial = _signature(archive)
    held = intent("held-typed-plan",archive,request)
    assert held["status"] == "needs_review" and _signature(archive) == initial
    for asset in (held["before_preview"],held["preview"]):
        assert sha256(b64decode(asset["base64"],validate=True)).hexdigest() == asset["sha256"]
    ticket = held["apply_request"]
    moved = _move_same_file(archive,root/"renamed typed folder"/"Held native label edit.sciplot")
    if samples == 2:
        # This is an occupied old name with a distinct clone, not a new route
        # to authorize a previously reviewed mutation on either path.
        elsewhere = root/"Typed exact bytes separate copy.sciplot"
        copyfile(moved,elsewhere)
        copy_signature = _signature(elsewhere)
        assert intent("held-typed-refuse-copy",elsewhere,ticket,success=False)["status"] == "failed"
        assert _signature(elsewhere) == copy_signature and _signature(moved) == initial
        copyfile(moved,archive)
        occupied = _signature(archive)
        try:
            assert intent("held-typed-refuse-occupied",moved,ticket,success=False)["status"] == "failed"
            assert _signature(archive) == occupied and _signature(moved) == initial
        finally:
            archive.unlink()

        stale = intent("held-typed-stale-control-plan",elsewhere,{**request,"idempotency_key":"typed-stale-control"})
        assert stale["status"] == "needs_review"
        stale_target = _move_same_file(elsewhere,root/"stale typed folder"/"Conflicting label.sciplot")
        external_request = {key:request[key] for key in (
            "mode","plot_id","base_revision","expected_project_id","expected_revision")}
        external_plan = intent("held-typed-external-plan",stale_target,{**external_request,
            "idempotency_key":"competing-exact-same-field","property":"axis.label","target_id":"axis:y",
            "value":"Force (independent edit, N)"})
        external = intent("held-typed-external-save",stale_target,external_plan["apply_request"])
        assert external["status"] == "saved"
        stale_signature = _signature(stale_target)
        assert intent("held-typed-refuse-stale-apply",stale_target,stale["apply_request"],
                      success=False)["status"] == "failed"
        conflict = intent("held-typed-same-field-disagreement",stale_target,
                          {"mode":"recover","review_id":stale["review"]["review_id"]})
        assert conflict["status"] == "conflict" and "apply_request" not in conflict
        assert _signature(stale_target) == stale_signature and _signature(moved) == initial
    recovered = intent("held-typed-moved-recover",moved,{"mode":"recover","review_id":held["review"]["review_id"]})
    assert recovered["status"] == "needs_review" and recovered["review"] == held["review"]
    assert recovered["held_review_unchanged"] and recovered["apply_request"] == ticket
    assert recovered["preview"] == held["preview"]
    assert _signature(moved) == initial
    if samples == 2:
        _held_typed_late_old_path(archive,moved,ticket,monkeypatch,reinspection=True)
        _held_typed_late_old_path(archive,moved,ticket,monkeypatch,reinspection=False)
    approved = intent("held-typed-moved-save",moved,ticket)
    assert approved["status"] == "saved" and approved["revision"] == description["revision"]+1
    assert approved["scientific_hash"] == description["scientific_hash"]
    assert approved["presentation_hash"] != description["presentation_hash"]
    final = _signature(moved)
    assert final != initial and not archive.exists()
    assert intent("held-typed-moved-saved-replay",moved,ticket)["status"] == "already_saved"
    assert _signature(moved) == final
    return moved


def _held_paper_move(root,archive,call,wire,pid,items):
    initial = _signature(archive)
    review, stage, out = _stage_paper(call,wire,root,archive,pid,"Selected-current-and-exact-historical",items)
    assert review["status"] == "needs_review" and not out.exists()
    before = call("held-paper-original-inspect","task","paper","inspect",stage)
    moved = _move_same_file(archive,root/"release folder"/"Held exact scientific release.sciplot")
    after = call("held-paper-moved-inspect","task","paper","inspect",stage,"--project-file",moved)
    assert after["review_id"] == before["review_id"] == review["review_id"]
    assert after["items"] == before["items"] and not out.exists()
    assert _signature(moved) == initial
    approved = call("held-paper-moved-approve","task","paper","approve",stage,"--review-id",review["review_id"],
                    "--project-file",moved)
    assert approved["status"] == "complete" and _signature(moved) == initial
    contents = {item.name:_signature(item) for item in out.iterdir() if item.is_file()}
    replay = call("held-paper-moved-previous-delivery","task","paper","approve",stage,"--review-id",review["review_id"],
                  "--project-file",moved)
    assert replay["review_id"] == review["review_id"] and _signature(moved) == initial
    assert {item.name:_signature(item) for item in out.iterdir() if item.is_file()} == contents
    return moved,out


def _held_typed_late_old_path(origin,moved,ticket,monkeypatch,*,reinspection):
    from contextlib import closing

    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle import project_file, project_file_draft_recovery
    from sciplot_core.project_lifecycle.errors import EngineError

    if reinspection:
        owner, attribute = project_file_draft_recovery, "read_review_preview"
        action = {"mode":"recover","review_id":ticket["review"]["review_id"]}
    else:
        owner, attribute = project_file, "_preserve_finder_tags"
        action = ticket
    finish = getattr(owner,attribute)
    sentinel = b"Independent old path, do not write or remove."
    before = _signature(moved)
    invoked = []

    def occupied_after_exact_work(*args):
        result = finish(*args)
        assert not origin.exists()
        origin.write_bytes(sentinel)
        invoked.append(_signature(origin))
        return result

    with monkeypatch.context() as hook, closing(PlotService()) as service:
        hook.setattr(owner,attribute,occupied_after_exact_work)
        with pytest.raises(EngineError) as refusal:
            service.intent(moved,action)
    assert refusal.value.reason_code == "project_file_save_conflict"
    assert origin.read_bytes() == sentinel and invoked == [_signature(origin)]
    assert _signature(moved) == before
    origin.unlink()
