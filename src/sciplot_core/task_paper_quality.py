"""Private, unissued physical review evidence for the existing paper portfolio."""
from pathlib import Path

from sciplot_core.delivery import native_snapshot
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.native_process import verified_runtime_identity
from sciplot_core.task_contract import TaskControlError


def enabled(request):
    return any(key in request for key in ("quality_review", "quality_resume", "minimum_raster_ppi"))


def _scope(request):
    def slot(item):
        selection = ({"page_id": item["expected_page"]["page_id"]} if "expected_page" in item else {})
        return {**selection, **{key: value for key, value in item.items() if key not in {"expected_page", "expected_revision"}}}

    return {key: value for key, value in request.items() if key not in {"items", "quality_resume", "quality_review"}} | {
        "items": [slot(item) for item in request["items"]]
    }


def _page_facts(item):
    return {key: value for key, value in item.items() if key != "expected_page"}


def retained(root, request, stage, selected, sealed_candidate):
    """Re-select live science before this step; copy only exact unchanged full pages."""
    ref = request.get("quality_resume")
    if ref is None:
        return {}
    source = Path(ref["paper_dir"])
    if source == root:
        raise TaskControlError("paper_quality_changed", "Choose the previous blocked quality review.")
    from sciplot_core.task_storage import load_paper_checkpoint

    prior = load_paper_checkpoint(source, issued=True)
    witness = prior.get("quality")
    if (not witness or prior["status"] != "quality_blocked"
            or prior.get("quality_id") != ref["quality_id"]
            or canonical_json_sha256([prior["request"], witness]) != ref["quality_id"]
            or _scope(prior["request"]) != _scope(request)
            or witness["runtime"] != verified_runtime_identity()):
        raise TaskControlError("paper_quality_changed", "The blocked review, policy, or rendering runtime changed.")
    try:
        previous = sealed_candidate({**prior, "publication": witness})
    except (OSError, ValueError) as exc:
        raise TaskControlError("paper_quality_changed", "Retained physical review artifacts changed.") from exc

    def equal(row, item):
        return row["kind"] == item["kind"] == "page" and row["inputs"] == _page_facts(item)

    prior_rows = {row["order"]: row for row in witness["items"]}
    result = {}
    for _, _, item in selected:
        row = prior_rows.get(item["order"])
        if row is None or not equal(row, item):
            continue
        for file in row["result"]["exports"]:
            name = file["relative_path"]
            native_snapshot.copy_sealed_file(previous / name, stage / name, file["sha256"])
        result[item["order"]] = {**row["result"], **item, "artifact_origin": {"kind": "retained_unissued_page"}}
    return result


def block_witness(publication, selected, items, issues):
    inputs = {item["order"]: _page_facts(item) for _, _, item in selected}
    return {"path": publication["path"], "directory_identity": publication["directory_identity"],
            "files": publication["files"], "runtime": verified_runtime_identity(), "issues": issues,
            "items": [{"kind": row["kind"], "order": row["order"], "inputs": inputs[row["order"]], "result": row}
                      for row in items]}


def assess_placement(prepare, session, proof, folder, item, quality):
    from sciplot_core.panel_assembly.errors import AssemblyError

    context = {key: item[key] for key in ("label", "name")}
    try:
        result = prepare(session, proof, folder, formats=item["formats"], physical_qa=True)
    except AssemblyError as exc:
        if exc.reason_code not in {"publication_qa_failed", "figure_layout_legend_no_space"} or not exc.issues:
            raise
        quality["issues"].extend({**issue, **context, "reason_code": exc.reason_code, "message": str(exc),
                                  "native_issues": (issue.get("native_publication_qa") or {}).get("hard", issue.get("layout_issues", []))} for issue in exc.issues)
        return None
    measurements = []
    threshold = quality["minimum"]
    blocked = False
    for panel in result.get("panels", []):
        evidence = panel["evidence"]
        if "effective_pixels_per_mm" not in evidence:
            continue
        density = [pixels * 25.4 for pixels in evidence["effective_pixels_per_mm"]]
        occurrence = {**context, "panel_id": panel["id"], "placement_mm": evidence["placement_mm"],
                      "crop": evidence.get("crop_box_pixels"), "effective_ppi": density,
                      "minimum_raster_ppi": threshold}
        measurements.append(occurrence)
        if threshold is not None and min(density) < threshold:
            quality["issues"].append({**occurrence, "reason_code": "paper_raster_ppi_below_minimum"})
            blocked = True
    quality["placements"][item["order"]] = measurements
    return None if blocked else result
