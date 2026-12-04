"""Qualify an isolated macOS candidate through its launcher, without installing it.

Run from the development runtime; the resolved package launcher uses its own runtime.
The optional explicit prefix is for a source baseline, not package evidence.
"""
import argparse
import csv
import json
import os
import subprocess
import atexit
import signal
from tempfile import TemporaryDirectory
from pathlib import Path
from time import monotonic
from hashlib import sha256
import fitz
import anyio
from PIL import Image
from mcp import Client,StdioServerParameters

p=argparse.ArgumentParser()
p.add_argument("--launcher",required=True)
p.add_argument("--prefix",action="append",default=[])
p.add_argument("--out",type=Path,required=True)
p.add_argument("--count",type=int,choices=(2,8),required=True)
a=p.parse_args()
launcher=Path(a.launcher).resolve(strict=True)
args=a.prefix
root=a.out.resolve()
root.mkdir()
records={}
# A real packaged run never inherits a development source or dependency tree.
env={key:value for key,value in os.environ.items()
     if not key.startswith(("SCIPLOT_", "PYTHON", "QT_", "DYLD_", "QML"))}
env["PATH"]="/usr/bin:/bin:/usr/sbin:/sbin"
if args:  # explicitly selected source-baseline harness (not package evidence)
    env=dict(os.environ)
socket_stage=TemporaryDirectory(prefix="sp-r15-",dir="/tmp")
socket_dir=Path(socket_stage.name).resolve()
socket_path=socket_dir/"engine.sock"
env["SCIPLOT_ENGINE_SOCKET"]=str(socket_path)
def close_private_engine():
    if socket_path.exists():
        from sciplot_core.plot_protocol.paths import read_owner
        try:
            os.kill(read_owner(socket_path)["pid"],signal.SIGTERM)
        except (OSError,RuntimeError,ValueError,KeyError):
            pass
    socket_stage.cleanup()
atexit.register(close_private_engine)

def h(path): return sha256(Path(path).read_bytes()).hexdigest()
def wire(data):
    path=root/"request.json"
    path.write_text(json.dumps(data))
    return path
def call(label,*argv,reason=None):
    started=monotonic()
    cp=subprocess.run([str(launcher),*args,*map(str,argv),"--json"],cwd=root,env=env,capture_output=True,text=True,timeout=120)
    try:
        j=json.loads(cp.stdout)
    except ValueError as exc:
        raise RuntimeError((argv,cp.stdout,cp.stderr)) from exc
    assert cp.returncode==int(reason is not None),(argv,cp.stdout,cp.stderr)
    if reason:
        assert j["reason_code"]==reason,j
    records[label]={"seconds":monotonic()-started,"result":j}
    return j
def need(result):
    assert not result.is_error,result.content
    return result.structured_content
def outputs(item):
    raw={}
    for f in item["exports"]:
        p=Path(f["path"])
        assert h(p)==f["sha256"]
        raw[f["format"]]=p
    return raw

# Fresh acquisition: supported historical native charts can be created offline,
# but selected saved coordinates must retain their physical row and exact source.
vsz=(root/"old"/"studio"/"document.vsz")
vsz.parent.mkdir(parents=True)
(vsz.parent/"spec.json").write_text("{}")
(vsz.parent.parent/"plot_request.json").write_text("{}")
count=a.count
x=list(range(count))
y=[(i%3)*2+1 for i in range(count)]
vsz.write_text(f"""SetData('x', {x})
SetData('y', {y})
Add('page', name='page1', autoadd=False)
To('page1')
Add('graph', name='graph1', autoadd=False)
To('graph1')
Add('axis', name='x', autoadd=False)
Add('axis', name='y', autoadd=False)
To('y')
Set('direction', 'vertical')
To('..')
Add('xy', name='curve', autoadd=False)
To('curve')
Set('xData', 'x')
Set('yData', 'y')
To('/page1/graph1/x')
Set('label', 'Time (s)')
Set('min', 0.)
Set('max', {count}.)
To('/page1/graph1/y')
Set('label', 'Signal (V)')
Set('min', 0.)
Set('max', 6.)
""")
vsz_hash=h(vsz)
old=root/"retained-earlier"
legacy=call("Cold public directory conversion","project","legacy-convert",vsz,"--out",old)
prev=call("Original converted revision","plot","open",legacy["plot"],"--direct")
edit_key="release-path-edit-prior"
old1=call("Native edit in legacy original","plot","intent",legacy["plot"],"--direct","--request",wire({
 "mode":"apply","plot_id":prev["plot_id"],"base_revision":0,"idempotency_key":edit_key,
 "property":"axis.label","target_id":"axis:x","value":"Elapsed time (s)"}))
assert old1["revision"]==1
archive=root/"Exact offline case.sciplot"
packed=call("Cold portable custody","project","bundle-export",old,"--out",archive,"--single-file")
assert packed["original_vsz"]["custody"]=="embedded_exact" and packed["original_vsz"]["sha256"]==vsz_hash
pid,plot=packed["project_id"],packed["plot_id"]
tokens=packed["retained_revisions"]
assert len(tokens)==2 and tokens[1]["revision"]==1 and tokens[1]["plot_id"]==tokens[0]["plot_id"]==prev["plot_id"]

def compose(target,page,revision,operations):
    return call(f"Page layout {page} r{revision}","compose","archive-apply",target,"--page",page,
                *(("--expected-revision",revision) if revision is not None else ()), "--operations",json.dumps(operations))
def inspect(target,page):
    return call(f"Page {page} from {target.name}","compose","archive-inspect",target,"--page",page)["page_token"]
def select(label,token,policy="current"):
    return {"kind":"page","policy":policy,"label":label.replace(" ","-"),"expected_page":token,"formats":["pdf","tiff_300","source_data"]}
def paper(target,label,items,**addons):
    work=root/(label+" review")
    request={"version":1,"mode":"review","project_file":str(target),"expected_project_id":pid,"title":label,
             "out":str(root/label),"items":items,**addons}
    state=call(label+" reviewed","task","paper","start","--request",wire(request),"--paper-dir",work)
    return work,state

# Two earlier approved pages give changed Main and objectively unaffected SI.
for key,label in (("main","Main native"),("si","Supplementary independent layout")):
    compose(archive,key,None,[{"op":"create_page","name":label,"rows":1,"columns":1,"width_mm":125,"height_mm":94},
             {"op":"add_figure","id":"coordinates","plot_id":plot,"row":0,"column":0}])
main=inspect(archive,"main")
si=inspect(archive,"si")
first_review,r=paper(archive,"Initial issued",[select("Initial main",main),select("Stable SI",si)])
issue=call("First exact issue","task","paper","approve",first_review,"--review-id",r["review_id"])
prior=outputs(issue["result"]["items"][0])
control=outputs(issue["result"]["items"][1])
frozen={str(x):h(x) for x in (*prior.values(),*control.values())}

# Independent native process owns the next edit; selected current old layout
# rebinds, unselected SI is held exact as an already approved item.
(root/"old").rename(root/"offline original")
old.rename(root/"offline legacy conversion")
moved=archive.rename(root/"Relocated exact final.sciplot")
opened=call("Moved archive with original offline","plot","open",moved,"--direct")
local=call("Review newer presentation edit","plot","intent",moved,"--direct","--request",wire({
 "mode":"plan","plot_id":plot,"base_revision":1,"expected_revision":opened["revision_token"],
 "expected_project_id":pid,"idempotency_key":"cross-process-newer-label",
 "property":"axis.label","target_id":"axis:x","value":"Recovered test time (s)"}))
current=call("Apply approved edit from independent process","plot","intent",moved,"--direct","--request",wire(local["apply_request"]))
assert current["revision"]==2 and current["scientific_hash"]==tokens[0]["scientific_hash"]
compose(moved,"main",0,[{"op":"rebind_figure","id":"coordinates","expected_plot_revision":2}])
new_main=inspect(moved,"main")
target,review=paper(moved,"New main and exact earlier",[select("Main approved",new_main),select("Earlier main",main,"exact")])
dest=root/"New main and exact earlier"
old_content=h(moved)
params=StdioServerParameters(command=str(launcher),args=[*args,"mcp","--profile","daily"],cwd=root,env=env)
async def cross():
    first=monotonic()
    async with Client(params,read_timeout_seconds=120) as peer:
        seen=need(await peer.call_tool("sciplot_paper_inspect",{"paper":str(target)}))
        assert seen["review_id"]==review["review_id"]
        assert len(seen["preview_resources"])==2
        bad=await peer.call_tool("sciplot_paper_approve",{"paper":str(target),"review_id":"decoy-wrong-review"})
        assert bad.is_error and not dest.exists() and h(moved)==old_content
    later=moved.rename(root/"Moved after official review.sciplot")
    async with Client(params,read_timeout_seconds=120) as fresh:
        final=need(await fresh.call_tool("sciplot_paper_approve",{"paper":str(target),"review_id":review["review_id"],"project_file":str(later)}))
    second=monotonic()
    async with Client(params,read_timeout_seconds=120) as fresh:
        replay=need(await fresh.call_tool("sciplot_paper_approve",{"paper":str(target),"review_id":review["review_id"],"project_file":str(later)}))
    assert final["result"]["items"]==replay["result"]["items"] and h(later)==old_content
    records["Restarted Daily"]={"approve_seconds":second-first,"lookup_seconds":monotonic()-second}
    return final,later
latest,later=anyio.run(cross)
assert all(h(p)==f for p,f in frozen.items())
later_si=inspect(later,"si")
assert all(later_si[key]==si[key] for key in ("project_id","page_id","revision","member_sha256"))
for launched,desired_revision,desired_title in zip(latest["result"]["items"],[2,1],["Recovered test time","Elapsed time"], strict=True):
    evidence=outputs(launched)
    with evidence["source_data"].open() as s:
        measured=list(csv.DictReader(s))
    assert len(measured)==count*2
    assert {r["plot_revision"] for r in measured}=={str(desired_revision)}
    assert {r["source_sha256"] for r in measured}=={packed["coordinate_sha256"]}
    assert {r["pdf_sha256"] for r in measured}=={h(evidence["pdf"])}
    leaves={(r["quantity"],r["raw_unit"],float(r["raw_value"]),int(r["row_0"])) for r in measured}
    assert leaves=={("x","s",v,2+i) for i,v in enumerate(x)}|{("y","V",v,2+i) for i,v in enumerate(y)}
    assert all(vsz_hash in r["notes"] and "not original instrument data" in r["notes"] for r in measured)
    with fitz.open(evidence["pdf"]) as document, Image.open(evidence["tiff_300"]) as image:
        assert desired_title in document[0].get_text() and document[0].get_text() and len(document[0].get_drawings())>0
        assert image.info["dpi"]==(300.0,300.0)
records["final archive"]={"path":str(later),"sha256":h(later),"id":pid,"current":current["revision_token"],"earlier":tokens[1]}
(root/"proof.json").write_text(json.dumps(records,indent=2))
