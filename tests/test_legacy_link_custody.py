"""Missing legacy originals must never be treated as an exact publication redraw."""
import json
from pathlib import Path

import pytest
from PIL import Image

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from test_legacy_conversion import _original
from test_legacy_saved_plot import _tree


@pytest.mark.comprehensive
@pytest.mark.parametrize("role",["data","artwork"])
def test_available_unsupported_legacy_is_exact_readonly_but_missing_link_blocks(tmp_path,capsys,role):
    old,doc = _original(tmp_path)
    if role=="data":
        external = old/"linked observations.txt"
        external.write_text("0 1\n1 3\n2 2\n")
        doc.write_text(f"ImportFile({str(external)!r},'x y',linked=True)\n"+"\n".join(doc.read_text().splitlines()[2:])+"\n")
    else:
        external = old/"external photo.jpg"
        Image.new("RGB",(41,24),(122,24,78)).save(external)
        with doc.open("a") as stream:
            stream.write(f"To('/page1/graph1')\nAdd('imagefile', name='photo')\nTo('photo')\nSet('filename',{str(external)!r})\n")
    before = _tree(old)
    def invoke(*args,code=0):
        assert main([*map(str,args),"--json"])==code
        return json.loads(capsys.readouterr().out)
    opened = invoke("plot","open",old,"--direct")
    assert opened["read_only"] and opened["document"]["sha256"]==file_sha256(doc)
    binding,=opened["observed_dependencies"]
    assert {key:binding[key] for key in ("role","path","sha256")}=={
        "role":role,"path":str(external),"sha256":file_sha256(external)}
    out = tmp_path/"Unsupported conversion"
    assert invoke("project","legacy-convert",old,"--out",out,code=1)["reason_code"]=="legacy_conversion_unsupported"
    assert not out.exists()
    valid = tmp_path/"Approved native read-only render"
    result = invoke("project","legacy-redraw",old,"--out",valid,"--formats","pdf,tiff_300")
    assert result["read_only"] and result["observed_dependencies"]==opened["observed_dependencies"]
    assert all(Path(row["path"]).is_relative_to(valid) and file_sha256(Path(row["path"]))==row["sha256"]
               for row in result["exports"])
    approved = {row["path"]:row["sha256"] for row in result["exports"]}
    assert _tree(old)==before
    external.unlink()
    absent = _tree(old)
    corrupt = tmp_path/"Must not publish missing original"
    for args in (("plot","open",old,"--direct"),("project","legacy-redraw",old,"--out",corrupt),
                 ("project","legacy-convert",old,"--out",out)):
        failure = invoke(*args,code=1)
        assert failure["reason_code"]=="legacy_dependency_unavailable"
        issue,=failure["repair"]["issues"]
        assert issue["role"]==role and issue["filename"]==external.name
    assert not corrupt.exists() and not out.exists() and _tree(old)==absent
    assert all(file_sha256(Path(path))==digest for path,digest in approved.items())


@pytest.mark.comprehensive
def test_legacy_art_changed_after_native_render_refuses_uncommitted_delivery(tmp_path,capsys,monkeypatch):
    from sciplot_core.veusz_worker import operations

    old,doc = _original(tmp_path)
    external = old/"external photo.jpg"
    Image.new("RGB",(41,24),(122,24,78)).save(external)
    with doc.open("a") as stream:
        stream.write(f"To('/page1/graph1')\nAdd('imagefile', name='photo')\nTo('photo')\nSet('filename',{str(external)!r})\n")
    real = operations.export_document

    def competing_change(*args,**kw):
        result = real(*args,**kw)
        Image.new("RGB",(41,24),(12,224,178)).save(external)
        return result

    monkeypatch.setattr(operations,"export_document",competing_change)
    out = tmp_path/"Changed export"
    document = doc.read_bytes()
    assert main(["project","legacy-redraw",str(old),"--out",str(out),"--json"])==1
    assert json.loads(capsys.readouterr().out)["reason_code"]=="legacy_dependency_changed"
    assert doc.read_bytes()==document and not out.exists()
    assert not list(tmp_path.glob(".sciplot-legacy-redraw-*"))
