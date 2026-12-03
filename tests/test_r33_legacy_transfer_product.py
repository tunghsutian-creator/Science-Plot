"""Native conversion custody across selected portable transfer and offline reauthoring."""

import csv
import io
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from time import monotonic
from zipfile import ZIP_STORED, ZipFile

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from test_legacy_conversion import _SAVED_AXES
from test_legacy_saved_plot import _SAVED_VSZ


def _signature(path):
    return file_sha256(path), path.stat().st_ino


def _native(folder, index, *, decoy=False):
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / f"Measured_{index:02d}.vsz"
    values = [1 + index / 20, 3 + index / 20, 2 + index / 20]
    original = _SAVED_VSZ.replace("[1., 3., 2.]", repr(values)) + _SAVED_AXES
    if decoy:
        original = original.replace("[0., 1., 2.]", "[0., .5, 2.]")
    source.write_text(original)
    (folder / "readme notes.txt").write_text("Synthetic study notes. Not a selected scientific resource.\n")
    return source, values


def _item(plot, label, policy="current"):
    token = plot["revision_token"]
    return {"kind": "figure", "policy": policy, "plot_id": token["plot_id"],
            "expected_revision": token, "label": label}


def _stored_bytes(reader, fingerprint):
    return reader.read(f"store/objects/{fingerprint[:2]}/{fingerprint}")


def _verify_archive_bytes(archive, selected, excludes):
    with ZipFile(archive) as bundle:
        members = set(bundle.namelist())
        for conversion, original, xs, ys in selected:
            source_sha = conversion["original_vsz"]["sha256"]
            assert sha256(original).hexdigest() == source_sha and _stored_bytes(bundle, source_sha) == original
            derived_sha = conversion["coordinate_sha256"]
            coordinates = _stored_bytes(bundle, derived_sha)
            assert sha256(coordinates).hexdigest() == derived_sha
            parsed = list(csv.reader(io.StringIO(coordinates.decode())))
            assert parsed[:2] == [["x", "y"], ["s", "V"]]
            assert [[float(cell) for cell in row] for row in parsed[2:]] == list(map(list, zip(xs, ys, strict=True)))
        for fingerprint in excludes:
            assert f"store/objects/{fingerprint[:2]}/{fingerprint}" not in members


def _native_mark_geometry(page, xs, ys):
    drawings = page.get_drawings()
    # This controlled native fixture has fixed x:[0,3], y:[0,4]. Read
    # physical axes and the circular point centres from vector PDF paths.
    axes = [item["items"][0] for item in drawings if item["type"]=="s" and len(item["items"])==1
            and item["items"][0][0]=="l"]
    _, x0, x1 = max(axes,key=lambda row:abs(row[1].x-row[2].x))
    _, y0, y1 = max(axes,key=lambda row:abs(row[1].y-row[2].y))
    left,right = sorted((x0.x,x1.x))
    top,bottom = sorted((y0.y,y1.y))
    dots = sorted({(round((mark["rect"].x0+mark["rect"].x1)/2,4),
                    round((mark["rect"].y0+mark["rect"].y1)/2,4))
                   for mark in drawings if mark["fill"]==(0.,0.,0.) and len(mark["items"])==4
                   and all(item[0]=="c" for item in mark["items"])})
    assert len(dots) == len(xs)
    expected = [(left+(right-left)*x/3,bottom-(bottom-top)*y/4) for x,y in zip(xs,ys,strict=True)]
    assert [coordinate for point in dots for coordinate in point] == pytest.approx(
        [coordinate for point in expected for coordinate in point], abs=.04)
    assert any(mark["fill"]==(0.,0.,0.) and any(item[0]=="l"
               and abs(item[1].x-item[2].x)>30 and abs(item[1].y-item[2].y)>30
               for item in mark["items"]) for mark in drawings), "A real connecting line must accompany the points."


@pytest.mark.comprehensive
@pytest.mark.parametrize("target_count", [2, 8])
def test_r33_native_donor_transfer_retains_exact_editable_saved_coordinates(tmp_path, capsys, monkeypatch, target_count):
    from sciplot_core.project_lifecycle import project_file_transfer
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession

    before = monotonic()
    calls = {}

    def run(label, *args, ok=True, fresh=False):
        started = monotonic()
        argv = [*map(str,args), "--json"]
        if fresh:
            output = subprocess.run([sys.executable, "-m", "sciplot_core.cli", *argv],
                                    capture_output=True, text=True, check=False, timeout=60)
            rc, out, err = output.returncode, output.stdout, output.stderr
        else:
            rc = main(argv)
            out, err = capsys.readouterr()
        found = json.loads(out)
        calls[label] = {"seconds": monotonic()-started, "returncode": rc, "result": found}
        (tmp_path / "operations.json").write_text(json.dumps(calls, indent=2))
        assert (rc == 0) == ok, (label, found, err)
        return found

    def wire(label, request):
        path = tmp_path / (label+".json")
        path.write_text(json.dumps(request))
        return path

    def convert(label, source):
        destination = tmp_path / (label+".sciplot")
        converted = run("convert-"+label,"project","legacy-convert",source,"--out",destination)
        assert converted["original_vsz"]["custody"] == "embedded_exact"
        assert converted["coordinate_authority"] == "embedded_saved_vsz"
        assert Path(converted["project_file"]) == destination
        return destination, converted

    def deferred_style(label, path, plot, title):
        opened = run(label+"-open","plot","open",path,"--figure",plot["plot_id"],"--direct")
        curve, = [key for key,item in opened["edit_targets"].items() if "series.display_label" in item["properties"]]
        request = {"mode": "plan", "plot_id": plot["plot_id"],
                   "base_revision": plot["revision_token"]["revision"], "expected_project_id": opened["project_id"],
                   "expected_revision": plot["revision_token"], "idempotency_key": label,
                   "edits": [{"property":"axis.label","target_id":"axis:x","value":title},
                             {"property":"series.display_label","target_id":curve,"value":"Converted coordinates"}]}
        return run(label+"-plan","plot","intent",path,"--request",wire(label+"-plan",request),"--direct")

    def approve_style(label, path, held):
        assert held["status"] == "ready" and not held["saved"]
        return run(label+"-apply","plot","intent",path,"--request",wire(label+"-apply",held["apply_request"]),"--direct")

    seed, seed_y = _native(tmp_path/"originals", 0)
    recipient, seed_c = convert("continuing-study", seed)
    donor_count = 2 if target_count == 2 else 7
    donors = []
    for i in range(1, donor_count+1):
        source, ys = _native(seed.parent,i)
        donor, conversion = convert(f"selected-{i:02d}", source)
        donors.append((donor, conversion, source, ys))
    decoy_source, _ = _native(tmp_path/"same basename decoy", 1, decoy=True)
    decoy_archive, decoy_c = convert("decoy-not-selected", decoy_source)
    assert decoy_source.name == donors[0][2].name and decoy_c["original_vsz"]["sha256"] != donors[0][1]["original_vsz"]["sha256"]

    payload = {"version":1,"recipient":str(recipient),"expected_project_id":seed_c["project_id"],
               "expected_generation":seed_c["generation"],"transfer_key":"retain-saved-native-origins",
               "include_whole_originals":True,"donors":[
                   {"project_file":str(path),"expected_project_id":item["project_id"],
                    "items":[_item(item,f"Selected_{i:02d}")]}
                   for i,(path,item,_,_) in enumerate(donors,1)]}
    inputs = [seed,decoy_source,*[entry[2] for entry in donors],*seed.parent.glob("*.txt")]
    read_only = [decoy_archive,*[x[0] for x in donors],*inputs]
    signatures = {path:_signature(path) for path in [recipient,*read_only]}
    hold = tmp_path/"good review"
    wrong = {**payload,"transfer_key":"wrong-same-name","donors":[
        {**payload["donors"][0],"project_file":str(decoy_archive)},*payload["donors"][1:]]}
    denied = run("wrong-same-basename","project","transfer-review",tmp_path/"wrong decoy review",
                 "--request",wire("wrong-same-basename",wrong),ok=False)
    assert denied["reason_code"] == "transfer_donor_identity_conflict"

    first = payload["donors"][0]
    repeated_item = {**first["items"][0], "label": "Different_native_copy"}
    repeat = {**payload, "transfer_key": "repeated-exact-converted-figure",
              "donors": [{**first, "items": [*first["items"], repeated_item]}, *payload["donors"][1:]]}
    repeat_review = tmp_path/"duplicate native selection review"
    repeated = run("wrong-repeated-native-selection","project","transfer-review",repeat_review,
                   "--request",wire("repeat",repeat),ok=False)
    assert repeated["reason_code"] == "transfer_saved_native_selection_repeated"
    assert not repeat_review.exists() and _signature(recipient) == signatures[recipient]


    if target_count == 2:
        rejected_output = tmp_path/"unsupported native.sciplot"
        unsupported, _ = _native(tmp_path/"unsupported artwork", 1)
        with unsupported.open("a") as stream:
            stream.write("\nTo('/page1/graph1')\nAdd('label', name='unsupported_annotation')\n")
        failure = run("unsupported-widget","project","legacy-convert",unsupported,"--out",rejected_output,ok=False)
        assert failure["reason_code"] == "legacy_conversion_unsupported" and not rejected_output.exists()

        for role, fingerprint in (("native", donors[0][1]["original_vsz"]["sha256"]),
                                  ("coordinates", donors[0][1]["coordinate_sha256"])):
            altered = tmp_path/f"corrupt-{role}.sciplot"
            selected_member = f"store/objects/{fingerprint[:2]}/{fingerprint}"
            encountered = False
            with ZipFile(donors[0][0]) as archive, ZipFile(altered,"w",compression=ZIP_STORED) as other:
                for member in archive.infolist():
                    bytes_ = archive.read(member)
                    if member.filename == selected_member:
                        encountered = True
                        if role == "native":
                            continue
                        bytes_ += b"changed physical donor bytes"
                    other.writestr(member,bytes_)
            assert encountered
            altered_sig = _signature(altered)
            request = {**payload,"transfer_key":f"corrupt-{role}","donors":[
                {**payload["donors"][0],"project_file":str(altered)},*payload["donors"][1:]]}
            run(f"refuse-corrupt-{role}","project","transfer-review",tmp_path/f"invalid {role} hold",
                "--request",wire(f"corrupt-{role}",request),ok=False)
            assert _signature(altered) == altered_sig and not (tmp_path/f"invalid {role} hold").exists()
    assert {path:_signature(path) for path in signatures} == signatures

    review = run("review","project","transfer-review",hold,"--request",wire("transfer",payload))
    assert review["status"] == "needs_review"
    previews = review.get("previews") or review["preview_resources"]
    assert len(previews) == donor_count
    assert {path:_signature(path) for path in signatures} == signatures
    for disclosure, (_, item, _, _) in zip(review["disclosures"],donors,strict=True):
        witness, = disclosure["saved_native_coordinates"]
        original, coordinates = witness["original_vsz"], witness["derived_coordinates"]
        assert witness["revision_token"] == item["revision_token"]
        assert original["sha256"] == item["original_vsz"]["sha256"] != decoy_c["original_vsz"]["sha256"]
        assert original["role"] == "unchanged_saved_native_document"
        assert coordinates["sha256"] == item["coordinate_sha256"]
        assert coordinates["units"] == {"x":"s","y":"V"} and coordinates["rows"] == 3
        assert coordinates["role"] == "saved_native_xy_coordinates_not_original_instrument_data"
        assert not disclosure["complete_originals"]

    settings = ("project","transfer-approve",hold,"--review-id",review["review_id"])
    if target_count == 2:
        parked = recipient.rename(tmp_path/"original receiver withheld.sciplot")
        recipient.write_bytes(parked.read_bytes())
        try:
            run("independent-competing-receiver-save","compose","archive-apply",recipient,
                "--page","ordinary-parallel-note","--operations",json.dumps([
                    {"op":"create_page","name":"Competing layout","rows":1,"columns":1,"width_mm":115,"height_mm":70}]))
            competing = _signature(recipient)
            assert competing[0] != signatures[recipient][0]
            stale = run("refuse-real-receiver-drift",*settings,ok=False)
            assert stale["reason_code"] == "project_file_transfer_stale" and _signature(recipient) == competing
        finally:
            recipient.unlink()
            parked.rename(recipient)
        assert _signature(recipient) == signatures[recipient]

    # Count archive writes at the existing physical owner, not from a narrated receipt.
    saves = []
    save = ProjectFileSession.save

    def record_save(session, *args, **kwargs):
        if session.path == recipient:
            saves.append(session.opened_generation)
        return save(session,*args,**kwargs)

    monkeypatch.setattr(ProjectFileSession,"save",record_save)
    first_donor = donors[0][0]
    moved_donor = first_donor.rename(first_donor.with_suffix(".withheld"))
    try:
        run("refuse-lost-donor",*settings,ok=False)
        assert _signature(recipient) == signatures[recipient] and not saves
    finally:
        moved_donor.rename(first_donor)
    if target_count == 2:
        physical_adopt = project_file_transfer._publish_prepared_store

        def lose_donor_at_adoption(*args, **kwargs):
            result = physical_adopt(*args, **kwargs)
            first_donor.rename(moved_donor)
            return result

        with monkeypatch.context() as locked:
            locked.setattr(project_file_transfer,"_publish_prepared_store",lose_donor_at_adoption)
            try:
                late = run("refuse-late-donor-replacement",*settings,ok=False)
                assert late["reason_code"] == "project_file_transfer_donor_changed"
                assert _signature(recipient) == signatures[recipient] and not saves
            finally:
                if moved_donor.exists():
                    moved_donor.rename(first_donor)
    adopted = run("approve",*settings)
    assert len(saves) == 1 and _signature(recipient) != signatures[recipient]
    assert {path:_signature(path) for path in read_only} == {path:signatures[path] for path in read_only}
    receipt = adopted["result"]
    imported = receipt["figures"]
    ids = {fig["revision_token"]["plot_id"] for fig in imported}
    assert len(imported) == len(ids) == donor_count
    assert ids.isdisjoint({seed_c["plot_id"], *[d[1]["plot_id"] for d in donors]})
    assert receipt["unchanged_figures"] == [seed_c["plot_id"]]
    assert len({fig["saved_native_coordinates"]["derived_coordinates"]["receiver_source_id"] for fig in imported}) == donor_count
    assert [fig["origin_revision"] for fig in imported] == [d[1]["revision_token"] for d in donors]
    exact = [(seed_c, seed.read_bytes(), [0.,1.,2.], seed_y), *[
        (converted, native.read_bytes(), [0.,1.,2.], yy) for _,converted,native,yy in donors]]
    exclusions = [decoy_c["original_vsz"]["sha256"],decoy_c["coordinate_sha256"]]
    _verify_archive_bytes(recipient,exact,exclusions)
    adopted_signature = _signature(recipient)

    # Continue with only one editable archive; originals and both donor/decoy
    # choices are deliberately made unavailable at the original paths.
    offline = tmp_path/"offline"
    offline.mkdir()
    for path in [*read_only[:-len(inputs)],seed.parent,decoy_source.parent]:
        path.rename(offline/path.name)
    moved = recipient.rename(tmp_path/"Renamed working study.sciplot")
    replay = run("offline-transfer-replay",*settings,"--recipient",moved,fresh=True)
    assert replay["result"] == receipt and _signature(moved) == adopted_signature and len(saves) == 1
    _verify_archive_bytes(moved,exact,exclusions)

    chosen = {**imported[0],"plot_id":imported[0]["revision_token"]["plot_id"]}
    selected = [*([] if target_count == 2 else [seed_c]), *imported]
    assert len(selected)==target_count
    changed = approve_style("offline-axis-edit",moved,deferred_style("offline-axis-edit",moved,chosen,"Elapsed time (s)"))
    reopened = run("cold-open-edited","plot","open",moved,"--figure",chosen["plot_id"],"--direct",fresh=True)
    assert reopened["revision_token"]["revision"] == chosen["revision_token"]["revision"]+1
    assert reopened["revision_token"]["scientific_hash"] == chosen["revision_token"]["scientific_hash"]
    assert reopened["revision_token"]["presentation_hash"] != chosen["revision_token"]["presentation_hash"]
    assert changed["status"] == "saved" and changed["saved"]
    _verify_archive_bytes(moved,exact,exclusions)

    paper = tmp_path/"selected paper review"
    out = tmp_path/"selected output"
    issued_plots = [reopened if fig["revision_token"]["plot_id"] == chosen["plot_id"] else fig for fig in selected]
    paper_wire = {"version":1,"mode":"review","title":"Selected native coordinate proof",
                  "project_file":str(moved),"expected_project_id":seed_c["project_id"],"out":str(out),
                  "items":[{**_item(x,f"Series_{i+1}"),"formats":["pdf","source_data"]}
                           for i,x in enumerate(issued_plots)]}
    pending = run("paper-review","task","paper","start","--request",wire("paper",paper_wire),"--paper-dir",paper)
    assert not out.exists()
    paper_result = run("paper-approve","task","paper","approve",paper,"--review-id",pending["review_id"])
    assert paper_result["status"] == "complete"
    paper_items = paper_result["result"]["items"]
    assert [item["revision_token"] for item in paper_items] == [x["revision_token"] for x in issued_plots]
    assert len(list(out.glob("*.pdf"))) == target_count
    assert len(list(out.glob("*.csv"))) == target_count
    import pymupdf

    for actual, source in zip(paper_items,exact if target_count==8 else exact[1:],strict=True):
        exports = {file["format"]:file for file in actual["exports"]}
        assert set(exports) == {"pdf","source_data"}
        for file in exports.values():
            assert file_sha256(Path(file["path"])) == file["sha256"]
        conversion, _, xs, ys = source
        with pymupdf.open(exports["pdf"]["path"]) as pdf:
            text = pdf[0].get_text()
            assert ("Elapsed time (s)" if actual["plot_id"] == chosen["plot_id"] else "Time (s)") in text
            assert "Signal (V)" in text
            _native_mark_geometry(pdf[0],xs,ys)
        derived_sha = conversion["coordinate_sha256"]
        assert derived_sha in {item["sha256"] for item in actual["source_versions"]}
        with open(exports["source_data"]["path"],newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == actual["data_rows"] == 6
        assert {(row["quantity"],row["row_0"],row["column_0"],float(row["raw_value"]),row["raw_unit"])
                for row in rows} == {(axis,str(i+2),col,value,unit)
                                     for axis,col,unit,values in (("x","0","s",xs),("y","1","V",ys))
                                     for i,value in enumerate(values)}
        assert all(row["source_sha256"] == derived_sha and row["pdf_sha256"] == exports["pdf"]["sha256"]
                   and row["scientific_hash"] == actual["revision_token"]["scientific_hash"]
                   and "not original instrument data" in row["notes"]
                   and conversion["original_vsz"]["sha256"] in row["notes"] for row in rows)
    if target_count == 2:
        historic_output = tmp_path/"historical output"
        historic_hold = tmp_path/"historical review"
        historical = {**paper_wire, "out":str(historic_output),
                      "items":[{**_item(chosen,"Original_before_label_edit","current"),
                                "formats":["pdf","source_data"]}]}
        saved_signature = _signature(moved)
        run("reject-old-as-current","task","paper","start","--request",wire("reject-history",historical),
            "--paper-dir",historic_hold,ok=False)
        assert not historic_output.exists() and _signature(moved) == saved_signature
        historical["items"][0]["policy"] = "exact"
        held = run("old-exact","task","paper","start","--request",wire("history",historical),"--paper-dir",historic_hold)
        done = run("old-exact-approve","task","paper","approve",historic_hold,"--review-id",held["review_id"])
        item, = done["result"]["items"]
        assert item["revision_token"] == chosen["revision_token"]
        with pymupdf.open(next(historic_output.glob("*.pdf"))) as pdf:
            text = pdf[0].get_text()
            assert "Time (s)" in text and "Elapsed time (s)" not in text
        assert _signature(moved) == saved_signature
    print(json.dumps({"scale":target_count,"seconds":monotonic()-before,"save_count":len(saves),
                      "transfer_outputs":len(imported),"paper_outputs":len(paper_items),
                      "timing":{key:value["seconds"] for key,value in calls.items()}}))
