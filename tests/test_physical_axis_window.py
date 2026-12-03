"""Exact clipped line geometry and original units survive physical viewport review."""

from contextlib import closing
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.plot_engine.physical_axis_window import physical_axis_edits
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_figure


def _save(tmp_path, name, rule, x, xu, label, y, yu, rows, capsys, *flags):
    source, archive = tmp_path/(name+".csv"),tmp_path/(name+".sciplot")
    source.write_text(f"{label},{'Heat Flow' if y == 'heat_flow' else 'Force'}\n{xu},{yu}\nA,A\n"
                      +"".join(f"{u},{v}\n" for u,v in rows))
    sha=file_sha256(source)
    assert main(["task","create",str(source),"--rule",rule,"--x",x,"--x-unit",xu,
                 "--y",y,"--task-dir",str(tmp_path/(name+" author")),"--project-file",str(archive),
                 *flags,"--json"])==0
    capsys.readouterr()
    assert archive.is_file()
    source.unlink()
    return archive,sha


def _window(**updates):
    return {"dimension":"x","quantity":"temperature","unit":"°C","domain":[15,65],
            "ticks":[20,30,40,50,60],"out_of_range":"refuse",**updates}


def _read(path:Path, window):
    with project_file_read_session(path,logical=True) as read,read.store._validation_window():
        owner,document=saved_project_file_figure(read,None,logical=True)
        return physical_axis_edits(owner,document,"scale:x",window)


@pytest.mark.comprehensive
def test_three_exact_physical_axis_contexts_and_true_crossing_line(tmp_path,capsys):
    k,ksha = _save(tmp_path,"Kelvin","ordinary_xy","temperature","K","Temperature","force","N",
                   [(293.15,2),(313.15,3),(333.15,4)],capsys,"--x-direction","descending")
    c,csha = _save(tmp_path,"Celsius","dsc_curve","temperature","C","Temperature","heat_flow","W/g",
                   [(20,.3),(40,.5),(60,.7)],capsys)
    time,_ = _save(tmp_path,"Time","ordinary_xy","time","s","Time","force","N",[(20,2),(40,3),(60,4)],capsys)
    before={path:(path.stat().st_ino,file_sha256(path)) for path in (k,c,time)}
    ke,kf=_read(k,_window())
    ce,cf=_read(c,_window())
    assert kf["direction"] == "descending" and cf["direction"]=="ascending"
    assert ke[0]["value"] == [288.15,338.15] and ce[0]["value"] == [15,65]
    assert ke[1]["value"] == [333.15,323.15,313.15,303.15,293.15] and ce[1]["value"] == [20,30,40,50,60]
    assert kf["axes"][0]["new_ticks"]==ke[1]["value"]
    for row,unit,sha in ((kf,"K",ksha),(cf,"C",csha)):
        assert row["crop"] == []
        source, = row["orig_sources"]
        assert (source["column"],source["row_start"],source["row_end"],source["raw_unit"],source["sha256"]) == (0,3,6,unit,sha)
    for path,request,code in ((time,_window(),"quantity_conflict"),(k,_window(unit="s"),"unit_incompatible"),
                              (k,_window(ticks=[20,20]),"invalid"),
                              (k,_window(domain=[29,31],ticks=[29,30,31]),"crop_required")):
        with pytest.raises(EngineError) as rejected:
            _read(path,request)
        assert rejected.value.reason_code=="physical_axis_window_"+code
    _, crop = _read(k,_window(domain=[29,31],ticks=[29,30,31],out_of_range="crop"))
    assert crop["crop"] == [{"layer_id":"layer:response:0","partial":1,"outside":3}]
    with pytest.raises(DocumentError) as refused:
        _read(k,_window(domain=[5,10],ticks=[5,10],out_of_range="crop"))
    assert refused.value.reason_code == "figure_empty_visible_layer"
    assert before=={path:(path.stat().st_ino,file_sha256(path)) for path in before}
    with project_file_read_session(k,logical=True) as session:
        _,before_doc = saved_project_file_figure(session,None,logical=True)
        project_id, token = session.project_id, RevisionToken.of(before_doc)
    with closing(PlotService()) as service:
        decision=service.intent(k,{"mode":"plan","plot_id":token.plot_id,"base_revision":token.revision,
            "idempotency_key":"physical-axis-native-lowering","expected_project_id":project_id,
            "expected_revision":token.to_payload(),"edits":ke})
        assert decision["status"]=="needs_review"
        saved=service.intent(k,decision["apply_request"])
    assert saved["revision_token"]["scientific_hash"]==token.scientific_hash
    unchanged, fact = _read(k,_window())
    assert unchanged == [] and fact["changed"] is False
    assert fact["old_domain"]==fact["new_domain"]==[288.15,338.15]
    assert fact["axes"][0]["old_ticks"]==fact["axes"][0]["new_ticks"]==ke[1]["value"]
