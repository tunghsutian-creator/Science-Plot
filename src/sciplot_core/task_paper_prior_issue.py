"""Carry a specifically selected, already-issued page trio into one paper review."""

from csv import DictReader
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sciplot_core.delivery import native_snapshot
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_paper_contract import PAPER_PAGE_TRIO, archive_paper_artifact_name


@dataclass(frozen=True)
class PriorPage:
    origin: dict[str, str]
    issue_out: Path
    files: dict[str, dict[str, Any]]
    publication: dict[str, Any]


def _invalid(message: str, *, code: str = "invalid") -> TaskControlError:
    return TaskControlError("paper_prior_issue_"+code, message)


def _page_pin(token: dict[str, Any]) -> tuple:
    # The global generation is a history locator, not the contents of this page.
    return tuple(token[key] for key in ("project_id","page_id","revision","member_sha256"))


def _page_receipt(prior: dict[str, Any], item: dict[str, Any], publication: dict[str, Any], out: Path,
                  origin: dict[str, str]) -> PriorPage:
    pin = _page_pin(item["expected_page"])
    if (_page_pin(prior["expected_page"])!=pin or prior.get("panels")!=item["panels"]
            or prior.get("artwork")!=item["artwork"]
            or ("selected_page_inputs" in prior and prior["selected_page_inputs"]!=item.get("selected_page_inputs"))):
        raise _invalid("That prior artifact belongs to another exact layout, input, or figure revision. Select its exact page or redraw.",
                       code="page_mismatch")
    exports = prior["exports"]
    if len(exports)!=len(PAPER_PAGE_TRIO) or {file["format"] for file in exports}!=set(PAPER_PAGE_TRIO):
        raise _invalid("The selected prior page did not issue a complete PDF, TIFF and Source Data trio. Redraw it.",code="formats")
    files = {file["format"]:file for file in exports}
    for fmt,file in files.items():
        name = archive_paper_artifact_name(prior["stem"],fmt)
        if (file["relative_path"]!=name or file["path"]!=str(out/name)
                or publication["files"].get(name)!=file["sha256"]):
            raise _invalid("The selected prior artifact does not match its approved file inventory.")
    pdf = files["pdf"]["sha256"]
    if (prior.get("pdf_sha256")!=pdf or prior.get("tiff_source_pdf_sha256")!=pdf or prior.get("dpi")!=300
            or type(prior.get("data_rows")) is not int or prior["data_rows"]<1):
        raise _invalid("The issued TIFF and Source Data lack their exact PDF-bound provenance. Redraw this page.",code="formats")
    return PriorPage(origin,out,files,{key:prior[key] for key in ("pdf_sha256","tiff_source_pdf_sha256","dpi","data_rows")})


def select_prior_pages(request: dict[str, Any], selected: list[tuple], root: Path) -> dict[int, PriorPage]:
    """Verify one explicit completed issue and its exact requested page membership."""
    from sciplot_core.task_paper_archive import ARCHIVE_PAPER, _installed, _overlap, _require_review_id
    from sciplot_core.task_papers import _load

    if "reuse_issue" not in request:
        return {}
    ref = request["reuse_issue"]
    checkpoint = Path(ref["paper_dir"])
    destination = Path(request["out"])
    archive = Path(request["project_file"])
    if any(_overlap(checkpoint,path) for path in (root,destination,archive)):
        raise _invalid("Keep the previous issue's checkpoint separate from the new manuscript, checkpoint, and delivery.",
                       code="scope")
    try:
        prior = _load(checkpoint,issued=True)
        if prior.get("kind")!=ARCHIVE_PAPER or prior.get("status")!="complete":
            raise _invalid("The selected prior issue was not confirmed complete.")
        _require_review_id(prior,ref["review_id"])
        publication = prior["publication"]
        result = publication["result"]
        out = Path(prior["request"]["out"])
        if canonical_path(out)!=out or result["path"]!=str(out) or result["project_id"]!=request["expected_project_id"]:
            raise _invalid("The prior delivery does not belong to this exact manuscript project.")
    except (OSError,TypeError,ValueError,KeyError) as exc:
        raise _invalid("The selected prior issue is missing, not approved, or no longer matches its exact receipt.") from exc
    if any(_overlap(out,path) for path in (root,destination,archive,checkpoint)):
        raise _invalid("Use separate locations for the already-issued files and this new handoff.",code="scope")
    if not _installed(out,publication,flat=True):
        raise _invalid("The previously issued file inventory is missing or altered. Restore the exact files or redraw.",code="artifacts")

    eligible = {item["label"]:item for item in result["items"] if item.get("kind")=="page"}
    adopted = {}
    for _,_,item in selected:
        if "reuse_from" not in item:
            continue
        source = item["reuse_from"]
        label = source["prior_label"]
        prior_page = eligible.get(label)
        if prior_page is None or prior_page["expected_page"]["page_id"]!=source["page_id"]:
            raise _invalid("The requested label and page ID do not identify one exact issued page.",code="page_mismatch")
        origin = {"kind":"prior_issue","review_id":ref["review_id"],
                  "page_id":source["page_id"],"prior_label":label}
        adopted[item["order"]] = _page_receipt(prior_page,item,publication,out,origin)
    return adopted


def copy_prior_page(prior: PriorPage, item: dict[str, Any], stage: Path, out: Path) -> dict[str, Any]:
    """Own independent staged bytes after adoption, not links to the prior folder."""
    exports = []
    try:
        for fmt in item["formats"]:
            previous = prior.files[fmt]
            name = archive_paper_artifact_name(item["stem"],fmt)
            target = stage/name
            native_snapshot.copy_sealed_file(prior.issue_out/previous["relative_path"],target,previous["sha256"])
            exports.append({"format":fmt,"path":str(out/name),"relative_path":name,"sha256":previous["sha256"]})
            if fmt=="source_data":
                _require_pdf_bound_rows(target,item["expected_page"],prior.publication)
    except (OSError,ValueError) as exc:
        raise _invalid("The selected issued trio changed or lost its PDF-bound evidence during the exact copy.",code="artifacts") from exc
    return {**item,**prior.publication,"exports":exports,"artifact_origin":prior.origin}


def _require_pdf_bound_rows(path: Path, pin: dict[str, Any], proof: dict[str, Any]) -> None:
    expected = {"project_id":pin["project_id"],"page_id":pin["page_id"],"page_revision":str(pin["revision"]),
                "pdf_sha256":proof["pdf_sha256"]}
    with path.open(encoding="utf-8",newline="") as handle:
        count = 0
        for row in DictReader(handle):
            if any(row.get(key)!=value for key,value in expected.items()):
                raise ValueError("The selected Source Data row does not bind to the exact issued PDF and page revision.")
            count += 1
        if count!=proof["data_rows"]:
            raise ValueError("The selected Source Data membership is incomplete.")
