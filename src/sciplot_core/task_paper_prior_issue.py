"""Carry exact selected artifacts from an already-issued page into one paper review."""

from csv import DictReader
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sciplot_core.delivery import native_snapshot
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_paper_contract import PAPER_PAGE_TRIO, archive_paper_artifact_name


@dataclass(frozen=True)
class PriorItem:
    origin: dict[str, str]
    issue_out: Path
    files: dict[str, dict[str, Any]]
    publication: dict[str, Any]
    directory_identity: list[int]


def _invalid(message: str, *, code: str = "invalid") -> TaskControlError:
    return TaskControlError("paper_prior_issue_"+code, message)


def _page_pin(token: dict[str, Any]) -> tuple:
    # The global generation is a history locator, not the contents of this page.
    return tuple(token[key] for key in ("project_id","page_id","revision","member_sha256"))


def _input_identity(item: dict[str, Any], key: str) -> Any:
    payload = item.get(key)
    if key == "panel_occurrence" and payload is not None:
        return {**payload, "page_token": _page_pin(payload["page_token"])}
    return payload


def _item_receipt(prior: dict[str, Any], item: dict[str, Any], publication: dict[str, Any], recorded_out: Path,
                  delivery: Path, origin: dict[str, str], *, strong: bool) -> PriorItem:
    pin = _page_pin(item["expected_page"])
    kind = item["kind"]
    key = "panel_occurrence" if kind == "panel" else "selected_page_inputs"
    if prior.get("history_role") == "superseded" and item.get("history_role") != "superseded":
        raise _invalid("An already marked superseded exhibit must stay explicitly superseded.",
                       code="history_role")
    if (prior["kind"] != kind or _page_pin(prior["expected_page"]) != pin
            or prior.get("panel_id") != item.get("panel_id")
            or prior.get("panels") != item["panels"] or prior.get("artwork") != item["artwork"]
            or (strong and (key not in prior or key not in item))
            or (key in prior and _input_identity(prior, key) != _input_identity(item, key))):
        raise _invalid("That prior artifact belongs to another exact layout, input, or figure revision. Select its exact occurrence or redraw.",
                       code="page_mismatch")
    formats = item["formats"]
    files = _issued_files(prior)
    if not set(formats) <= files.keys():
        raise _invalid("Some requested formats were not issued for this exact occurrence. Choose an issued format or request a new native review.",
                       code="formats")
    selected = {fmt: files[fmt] for fmt in formats}
    for fmt, file in selected.items():
        name = archive_paper_artifact_name(prior["stem"], fmt)
        if (file["relative_path"] != name or file["path"] != str(recorded_out / name)
                or publication["files"].get(name) != file["sha256"]):
            raise _invalid("The selected prior artifact does not match its approved file inventory.")
    proof = {"pdf_sha256": selected["pdf"]["sha256"]}
    if "source_data" in selected:
        proof["data_rows"] = prior["data_rows"]
    if "tiff_300" in selected:
        proof.update(tiff_source_pdf_sha256=prior["tiff_source_pdf_sha256"], dpi=prior["dpi"])
    return PriorItem(origin, delivery, selected, proof, publication["directory_identity"])


def _issued_files(item: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Recognize only sealed issued formats that independently bind the same PDF."""
    exports = item["exports"]
    files = {file["format"]: file for file in exports}
    if (len(files) != len(exports) or files.keys() != set(item["formats"])
            or not files.keys() <= set(PAPER_PAGE_TRIO) or "pdf" not in files):
        return {}
    pdf = files["pdf"]["sha256"]
    if item.get("pdf_sha256") != pdf:
        return {}
    if (type(item.get("data_rows")) is not int or item["data_rows"] < 1):
        files.pop("source_data", None)
    if item.get("tiff_source_pdf_sha256") != pdf or item.get("dpi") != 300:
        files.pop("tiff_300", None)
    return files


def _read_prior_issue(ref, project_id, scopes, *, strong):
    from sciplot_core.task_paper_archive import ARCHIVE_PAPER, _directory_identity, _installed, _require_review_id
    from sciplot_core.task_paper_archive_evidence import paths_overlap
    from sciplot_core.task_papers import _load

    try:
        checkpoint = Path(ref["paper_dir"])
        if canonical_path(checkpoint) != checkpoint or any(paths_overlap(checkpoint, path) for path in scopes):
            raise _invalid("Use a separate, physical checkpoint directory for the previous issue.", code="scope")
        prior = _load(checkpoint, issued=True)
        if prior.get("kind") != ARCHIVE_PAPER or prior.get("status") != "complete":
            raise _invalid("The selected prior issue was not confirmed complete.")
        review_id = ref.get("review_id", prior.get("review_id"))
        try:
            _require_review_id(prior, review_id)
        except TaskControlError as exc:
            raise _invalid("The selected prior issue does not match its exact approved receipt.") from exc
        publication = prior["publication"]
        result = publication["result"]
        recorded = Path(prior["request"]["out"])
        if result["path"] != str(recorded) or result["project_id"] != project_id:
            raise _invalid("The prior delivery does not belong to this exact manuscript project.")
        delivery = Path(ref["delivery_dir"]) if strong else recorded
        if any(paths_overlap(delivery, path) for path in (*scopes, checkpoint)):
            raise _invalid("Use separate locations for the already-issued files and this new handoff.", code="scope")
        if strong:
            if canonical_path(delivery) != delivery or _directory_identity(delivery) != publication["directory_identity"]:
                raise _invalid("Choose the exact previously issued directory, even if its name has changed.", code="artifacts")
        elif canonical_path(recorded) != recorded or not _installed(delivery, publication, flat=True):
            raise _invalid("The previously issued file inventory is missing or altered. Restore the exact files or redraw.", code="artifacts")
    except TaskControlError:
        raise
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise _invalid("The selected prior issue is missing, not approved, or no longer matches its exact receipt.",
                       code="artifacts" if strong else "invalid") from exc
    return publication, recorded, delivery, result["items"], review_id


def _eligible_choices(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**{key: item[key] for key in ("kind", "label", "expected_page", "panel_id", "history_role") if key in item},
             "formats": list(files)}
            for item in items if item["kind"] in ("page", "panel")
            and ("panel_occurrence" if item["kind"] == "panel" else "selected_page_inputs") in item
            and (files := _issued_files(item))]


def issued_inventory(checkpoint: Path, delivery: Path, project_id: str) -> dict[str, Any]:
    """Identify one explicitly chosen prior issue for the existing GUI."""
    checkpoint, delivery = canonical_path(checkpoint), canonical_path(delivery)
    ref = {"paper_dir": str(checkpoint), "delivery_dir": str(delivery)}
    _, _, _, items, review_id = _read_prior_issue(ref, project_id, (), strong=True)
    return {**ref, "review_id": review_id, "items": _eligible_choices(items)}


def select_prior_items(request: dict[str, Any], selected: list[tuple], root: Path) -> dict[int, PriorItem]:
    """Bind each explicit item to its authenticated issue and selected source directory."""
    scopes = (root, Path(request["out"]), Path(request["project_file"]))
    strong = "reuse_issues" in request
    origins = request.get("reuse_issues", {}) if strong else {None: request["reuse_issue"]} if "reuse_issue" in request else {}
    held = {}
    adopted = {}
    for _, _, item in selected:
        source = item.get("reuse_from")
        if source is None:
            continue
        issue_id = source["issue_id"] if strong else None
        if issue_id not in held:
            ref = origins[issue_id]
            held[issue_id] = _read_prior_issue(ref, request["expected_project_id"], scopes, strong=strong)
        publication, recorded, delivery, issued, review_id = held[issue_id]
        label = source["prior_label"]
        matches = [entry for entry in issued if entry.get("kind") == item["kind"] and entry["label"] == label
                   and entry["expected_page"]["page_id"] == source["page_id"]
                   and entry.get("panel_id") == item.get("panel_id")]
        if len(matches) != 1:
            raise _invalid("The requested label and occurrence do not identify one exact issued item.", code="page_mismatch")
        origin = {"kind": "prior_issue", "review_id": review_id, "page_id": source["page_id"], "prior_label": label}
        if strong:
            origin["issue_id"] = issue_id
            if item["kind"] == "panel":
                origin["panel_id"] = item["panel_id"]
        adopted[item["order"]] = _item_receipt(matches[0], item, publication, recorded, delivery, origin, strong=strong)
    return adopted


def copy_prior_item(prior: PriorItem, item: dict[str, Any], stage: Path, out: Path) -> dict[str, Any]:
    """Own independent staged bytes after adoption, not links to the prior folder."""
    from sciplot_core.task_paper_archive import _directory_identity

    exports = []
    try:
        if _directory_identity(prior.issue_out) != prior.directory_identity:
            raise ValueError("The prior delivery directory changed before the selected copy.")
        for fmt in item["formats"]:
            previous = prior.files[fmt]
            name = archive_paper_artifact_name(item["stem"],fmt)
            target = stage/name
            native_snapshot.copy_sealed_file(prior.issue_out/previous["relative_path"],target,previous["sha256"])
            exports.append({"format":fmt,"path":str(out/name),"relative_path":name,"sha256":previous["sha256"]})
            if fmt=="source_data":
                _require_pdf_bound_rows(target,item["expected_page"],prior.publication,panel_id=item.get("panel_id"))
        if _directory_identity(prior.issue_out) != prior.directory_identity:
            raise ValueError("The prior delivery directory changed during the selected copy.")
    except (OSError,ValueError) as exc:
        raise _invalid("The selected issued artifacts changed or lost their PDF-bound evidence during the exact copy.",code="artifacts") from exc
    return {**item,**prior.publication,"exports":exports,"artifact_origin":prior.origin}


def _require_pdf_bound_rows(path: Path, pin: dict[str, Any], proof: dict[str, Any], *, panel_id: str | None = None) -> None:
    expected = {"project_id":pin["project_id"],"page_id":pin["page_id"],"page_revision":str(pin["revision"]),
                "pdf_sha256":proof["pdf_sha256"]}
    if panel_id is not None:
        expected["panel_id"] = panel_id
    with path.open(encoding="utf-8",newline="") as handle:
        count = 0
        for row in DictReader(handle):
            if any(row.get(key)!=value for key,value in expected.items()):
                raise ValueError("The selected Source Data row does not bind to the exact issued PDF and page revision.")
            count += 1
        if count!=proof["data_rows"]:
            raise ValueError("The selected Source Data membership is incomplete.")
