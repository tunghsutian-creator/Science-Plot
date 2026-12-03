"""Non-timed R10 actual source update/stale control on a preserved scientific study."""
import argparse
import csv
from pathlib import Path
from shutil import copyfile

from r10_native_cold_pair import Cold, _approve_release, _artifact_proof, _snapshot
from test_project_history_recovery_native import _figure_item,_page_item


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("runtime",type=Path)
    parser.add_argument("real_study",type=Path)
    parser.add_argument("--scale",type=int,choices=(2,8),default=2)
    args=parser.parse_args()
    folder=args.folder.resolve()
    folder.mkdir()
    target=folder/"Scientific change in a preserved study.sciplot"
    copyfile(args.real_study,target)
    c=Cold(args.runtime.resolve(),folder)
    cat=c("catalog","project","catalog",target)
    pos=next(x for x in cat["items"] if x["figure_id"]=="balance")
    old=c("open-original","plot","open",target,"--figure",pos["plot_id"],"--direct")
    control=c("unaffected-page","compose","archive-inspect",target,"--page","c-si")["page_token"]
    layer,=(key for key,value in old["edit_targets"].items() if value["kind"]=="layer")
    raw=folder/"Independent measured replacement balance.csv"
    with raw.open("w",newline="",encoding="utf-8") as stream:
        csv.writer(stream).writerows([("Time","Mass","Mass"),("s","%","%"),
            ("Pressure step","Pressure step","Pressure step"),
            *((i if i!=9 else 8,None if i==6 else 46.5+i*.125,4901+i)
              for i in range(19 if args.scale==2 else 281))])
    bytes_approved=raw.read_bytes()
    update=["plot","replace-series-source",target,raw,"--plot-id",pos["plot_id"],"--revision",old["revision"],
            "--expected-generation",old["generation"],"--x-column",0,"--y-column",1,"--layer-id",layer,"--direct"]
    baseline=_snapshot(target)
    reviewed=c("review-exact-science",*update)
    staged=reviewed["apply_request"]
    approve=update+["--apply","--plan-id",staged["plan_id"],"--source-sha256",staged["source_sha256"]]
    assert _snapshot(target)==baseline
    raw.write_bytes(bytes_approved.replace(b"46.5,4901",b"42.1,4901",1))
    assert raw.read_bytes()!=bytes_approved
    try:
        c("reject-changed-original",*approve)
    except RuntimeError as failure:
        stdout=failure.args[0][2]
        assert "source_changed" in stdout or "source_version" in stdout, stdout
    else:
        raise AssertionError("An approved native scientific source changed before apply.")
    assert _snapshot(target)==baseline
    raw.write_bytes(bytes_approved)
    c("approve-exact-original",*approve)
    current=c("exact-new","plot","open",target,"--figure",pos["plot_id"],"--direct")
    assert current["revision_token"]["scientific_hash"]!=old["revision_token"]["scientific_hash"]
    current_page=c("exact-same-unaffected","compose","archive-inspect",target,"--page","c-si")["page_token"]
    assert {k:v for k,v in current_page.items() if k!="generation"}=={k:v for k,v in control.items() if k!="generation"}
    original_sha=staged["source_sha256"]
    raw.rename(folder/"Truly offline measured replacement.csv")
    released=_approve_release(c,target,cat["project_id"],[
        _figure_item(current["revision_token"],"Current_exact_replacement"),
        _figure_item(old["revision_token"],"Earlier_exact_original",policy="exact"),
        _page_item(current_page,"Unrelated_current_science")])
    proof=_artifact_proof(released)
    assert len(proof)==3
    for source_csv in released.glob("*.csv"):
        records=list(csv.DictReader(source_csv.open(newline="")))
        assert any(row["source_sha256"]==original_sha for row in records)==("Current_exact_replacement" in source_csv.name)
    print("Actual stale scientific update refused; exact same approved bytes changed science once, "
          "kept old figure and unaffected study while three verified native outputs published offline.",flush=True)


if __name__=="__main__":
    main()
