"""The review sees actual occurrence measurements without changing legacy receipts."""

from math import hypot

import pymupdf
import pytest
from PIL import Image

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.archive import hold_selected_page, hold_selected_panel
from sciplot_core.panel_assembly.archive_source_data import prepare_saved_page, prepare_saved_panel
from sciplot_core.panel_assembly.service import compose
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session


@pytest.mark.comprehensive
def test_opt_in_archive_qa_retains_actual_cropped_placement_and_passed_native_bounds(tmp_path,capsys):
    import json

    archive = tmp_path/"Measured and raster evidence.sciplot"
    raw = tmp_path/"Cooling trace.csv"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nA,A\n20,0.05\n30,0.1\n40,0.2\n50,0.12\n60,0.04\n")
    assert main(["task","create",str(raw),"--rule","dsc_curve","--x","temperature","--y","heat_flow",
                 "--project-file",str(archive),"--task-dir",str(tmp_path/"Author"),"--json"]) == 0
    created = json.loads(capsys.readouterr().out)["result"]
    source = tmp_path/"Measured frame.png"
    Image.new("RGB",(900,600),(104,137,193)).save(source,dpi=(1200,1200))
    digest=file_sha256(source)
    operations = [
        {"op":"create_page","name":"Mixed scope","rows":1,"columns":2,"width_mm":168,"height_mm":88,"gap_x_mm":0},
        {"op":"add_figure","id":"cooling","plot_id":created["plot_id"],"row":0,"column":0},
        {"op":"add_asset","id":"photo","row":0,"column":1,
         "source":{"kind":"archive_asset_import","binding":{"path":str(source),"expected_sha256":digest}}},
        {"op":"set_crop","id":"photo","crop":[1/6,1/6,5/6,5/6]},
    ]
    compose({"action":"archive-apply","project_file":str(archive),"expected_project_id":created["project_id"],
                  "page_id":"main","expected_revision":None,"operations":operations})
    page=compose({"action":"archive-inspect","project_file":str(archive),"page_id":"main"})
    source.unlink()
    raw.unlink()
    before=archive.stat().st_ino,file_sha256(archive)
    with project_file_read_session(archive,logical=True) as session:
        saved=hold_selected_page(session,page["page_token"],policy="exact")
        stage=tmp_path/"Selected complete page"
        stage.mkdir()
        receipt=prepare_saved_page(session,saved,stage,formats=("pdf","source_data"),physical_qa=True)
        evidence={p["id"]:p["evidence"] for p in receipt["panels"]}
        qa=evidence["cooling"]["native_publication_qa"]
        assert qa["status"]=="passed" and qa["native_text_checked"] and qa["observations"]
        assert evidence["cooling"]["source"]["revision"]==created["revision"]
        assert receipt["data_rows"]>=10
        optics=evidence["photo"]
        assert optics["source_sha256"]==digest and optics["crop_box_pixels"]==[150,100,750,500]
        assert optics["original_pixel_size"]==[900,600]
        assert optics["placement_mm"][2]==pytest.approx(80.0)
        with pymupdf.open(receipt["pdf"]) as final:
            plate,=final[0].get_image_info()
            a,b,c,d,*_=plate["transform"]
            ppi=[72*count/pts for count,pts in zip((plate["width"],plate["height"]),
                                               (hypot(a,b),hypot(c,d)),strict=True)]
            assert ppi==pytest.approx([190.5,190.5],abs=.001)
            assert [25.4*x for x in optics["effective_pixels_per_mm"]]==pytest.approx(ppi,abs=.001)
        selected=hold_selected_panel(session,page["page_token"],panel_id="photo",policy="exact")
        isolate=tmp_path/"Selected original occurrence"
        isolate.mkdir()
        item=prepare_saved_panel(session,selected,isolate,formats=("pdf",),physical_qa=True)
        plate,=item["panels"]
        assert plate["evidence"]["paper_cell_mm"]==optics["paper_cell_mm"]
        assert plate["evidence"]["paper_content_mm"]==optics["paper_content_mm"]
        assert plate["cell_mm"][0]==0 and plate["evidence"]["paper_cell_mm"][0]>0
        legacy=tmp_path/"Ordinary isolated selection"
        legacy.mkdir()
        old=prepare_saved_panel(session,selected,legacy,formats=("pdf",))
        assert "paper_cell_mm" not in old["panels"][0]["evidence"]
    assert (archive.stat().st_ino,file_sha256(archive))==before
