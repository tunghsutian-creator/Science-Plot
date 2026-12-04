"""One exact shared archive for independently admitted original scientific tasks."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.project_lifecycle.project_file_managed_group import ARCHIVE_GROUP_RULES, append_managed_group, archive_group_member
from sciplot_core.project_lifecycle.project_file_catalog import project_file_read_session
from sciplot_core.studio_core.project_session import external_project_session
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_group_storage import save_group
from sciplot_core.task_semantic_contract import archive_group_parent, archive_task_target
from sciplot_core.task_storage import load_task, save_task


def batch_target(request: dict[str, Any]) -> Path | None:
    """Detect explicit repeated archive targets, never implicit output reuse."""
    children = [item["request"] for item in request["items"]]
    targets = [canonical_path(Path(target)) for child in children if (target := archive_task_target(child)) is not None]
    if len(set(targets)) == len(targets):
        return None
    if (len(targets) != len(children) or len(set(targets)) != 1 or "sample_style_preset" in request
            or any("presentation" in item for item in request["items"])
            or any("append_to" not in child or "intent" not in child
                   or child["intent"].get("rule_id", "ordinary_xy") not in ARCHIVE_GROUP_RULES for child in children)
            or len({child["expected_generation"] for child in children}) != 1):
        raise TaskControlError("group_shared_archive_incompatible",
                               "Batch supported original XY, DSC or FTIR appends to one file at the same reviewed generation.")
    # Public archive admission keeps the original locator, not a resolved alias.
    raw = Path(children[0]["append_to"]).expanduser().absolute()
    if any(Path(child["append_to"]).expanduser().absolute() != raw for child in children):
        raise TaskControlError("group_shared_archive_incompatible", "Select one exact archive path for all the figures.")
    return raw


def admit_batch(path: Path, request: dict[str, Any]) -> dict[str, str]:
    generation = request["items"][0]["request"]["expected_generation"]
    with project_file_read_session(path) as session:
        if session.opened_generation != generation:
            raise TaskControlError("project_file_generation_conflict", "Read the latest .sciplot before preparing this group.")
        return {"project_file": str(session.path), "project_id": session.project_id, "expected_generation": generation}


def publish_ready_batch(root: Path, state: dict[str, Any]) -> None:
    batch = state["archive_batch"]
    if "saved" in batch:
        return
    children = []
    for item in state["items"]:
        if item.get("blocker") and "frozen_request" not in batch:
            return
        child = Path(item["steps"][0]["task_dir"])
        if not child.exists():
            return
        record = load_task(child)
        if record["phase"] not in {"awaiting_archive_group", "finished"} or archive_group_parent(record) != str(root):
            return
        children.append((item, child, record["managed_request"]))
    requests = {item["id"]: request for item, _, request in children}
    identity = canonical_json_sha256(list(requests.items()), allow_nan=False)
    if batch.get("frozen_request", identity) != identity:
        raise TaskControlError("group_archive_request_changed", "The approved figure preparations no longer match the frozen archive batch.")
    if "frozen_request" not in batch:
        batch["frozen_request"] = identity
        save_group(root, state)

    # Look up the frozen command before accessing an original table, so a
    # completed batch can be recovered after the raw originals are offline.
    # Old frozen checkpoints retain their original byte identity on replay.
    names = ({item["id"]: " ".join("".join(c for c in item["label"] if c.isprintable() or c.isspace()).split())
              for item in state["request"]["items"]} if batch.get("store_catalog") else None)
    receipt = append_managed_group(Path(batch["project_file"]), project_id=batch["project_id"],
                                   expected_generation=batch["expected_generation"], group_key=str(root),
                                   requests=requests, capabilities=capability_profile(), catalog_names=names)
    for (item, child, expected), figure in zip(children, receipt["figures"], strict=True):
        with external_project_session(child):
            record = load_task(child)
            if record["managed_request"] != expected:
                raise TaskControlError("group_archive_request_changed", "The staged member changed after publication. Inspect the saved archive.")
            record.update(status="complete", phase="finished", result=archive_group_member(receipt, figure))
            save_task(child, record)
        item.update(status="complete", finished=True)
        item.pop("blocker", None)
    batch["saved"] = receipt
    batch.pop("blocker", None)
    save_group(root, state)


# Reviewed intake is deliberately separate from the legacy auto-saving append.
def _review_control(root: Path) -> Path:
    return root / "archive-review"


def _item_origins(request: dict[str, Any]) -> tuple[str, ...]:
    return tuple(request["sources"]) if "sources" in request else (request["source"],)


def _intake_limits(root: Path, request: dict[str, Any]) -> None:
    from sciplot_core.foundation.research_destination import require_data_destination
    from sciplot_core.task_group_contract import reviewed_child_request
    from sciplot_core.task_storage import task_location

    archive = request["archive_review"]
    target = Path(archive["project_file"])
    if root == target or root.is_relative_to(target) or target.is_relative_to(root):
        raise TaskControlError("group_archive_path_overlap", "Use separate locations for intake state and saved archive.")
    if "expected_project_id" in archive:
        with project_file_read_session(target, logical=True) as opened:
            if (opened.project_id,opened.opened_generation) != (archive["expected_project_id"],archive["expected_generation"]):
                raise TaskControlError("group_archive_generation_conflict", "Open the exact existing receiving archive before planning.")
    else:
        require_data_destination(target)
        if target.exists() or target.is_symlink():
            raise TaskControlError("group_archive_destination_exists", "Choose a fresh .sciplot path; no existing archive is replaced.")
    for item in request["items"]:
        task = reviewed_child_request(item["request"],archive)
        task_location(task,root)
        for origin in map(Path,_item_origins(task)):
            if target == origin or target.is_relative_to(origin) or origin.is_relative_to(target):
                raise TaskControlError("group_archive_source_overlap", "Keep the archive separate from every selected original.")


def _observe_intake_sources(request: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from sciplot_core.foundation.source_tree import source_tree_sha256
    from sciplot_core.project_lifecycle.project_file_source_capture import _read, _shape

    observed = {}
    for item in request["items"]:
        for path in _item_origins(item["request"]):
            if path not in observed:
                source = Path(path)
                captured = _read(source,32*1024*1024)
                file_format,sheets = _shape(source,captured["bytes"])
                observed[path] = {"path":path,"file_name":source.name,"size_bytes":len(captured["bytes"]),
                                  "sha256":captured["sha256"],"format":file_format,"sheets":sheets,
                                  "retained_as_whole_file":True,"item_ids":[]}
            if "categorical" in item["request"] and "tree_sha256" not in observed[path]:
                observed[path]["tree_sha256"] = source_tree_sha256(Path(path))
            observed[path]["item_ids"].append(item["id"])
    return observed


def _changed_origins(state: dict[str, Any]) -> dict[str, list[str]]:
    from sciplot_core.foundation.file_hashing import file_sha256

    changed: dict[str, list[str]] = {}
    for path, source in state["originals"].items():
        try:
            literal = Path(path)
            exact = canonical_path(literal)==literal and literal.is_file() and file_sha256(literal)==source["sha256"]
        except (OSError,ValueError):
            exact = False
        if not exact:
            for item in source["item_ids"]:
                changed.setdefault(item,[]).append(path)
    return changed


def _intake_question(item: dict[str, Any], question: dict[str, Any]) -> dict[str, Any]:
    # Domain-owner question IDs already cover physical evidence. Bind one
    # additional public ID to its ordered cohort, preventing cross-item replay.
    owned = {k:v for k,v in question.items() if k!="question_id"}
    binding = item["state"]["source_hashes"]
    expected = canonical_json_sha256([item["id"],item["task_dir"],binding,question],allow_nan=False)
    versions = [{"path":path,"sha256":sha} for path,sha in binding.items()]
    if "plan" in owned and "sources" not in owned["plan"]:
        owned["plan"] = {**owned["plan"],"sources":versions}
    return {**owned,"question_id":expected,"source_versions":versions}


def _check_reviewed_responses(state: dict[str, Any], responses: list[dict[str, Any]],
                              changed: dict[str, list[str]]) -> dict[str, dict[str, Any]]:
    by_id = {item["id"]:item for item in state["intake_items"]}
    answers = {}
    for response in responses:
        key = response["item_id"]
        item = by_id.get(key)
        answer = response["response"]
        if key in answers or item is None or response["task_dir"]!=item["task_dir"] or "question" not in item:
            raise TaskControlError("stale_group_response", "Answer a current, distinct exact item question.")
        if key in changed:
            raise TaskControlError("group_archive_source_changed", "This answer's linked original has changed. Other item choices remain unchanged.")
        original = item["question"]
        if answer.get("expected_question_id")!=original["question_id"]:
            raise TaskControlError("stale_group_response", "The answer does not identify this item's exact observed question.")
        answers[key] = {**answer,"expected_question_id":item["state"]["question"]["question_id"]}
    return answers


def _prepare_intake(root: Path, state: dict[str, Any], responses: list[dict[str, Any]]) -> None:
    from copy import deepcopy
    from sciplot_core.source_tables.read_session import table_read_session
    from sciplot_core.task_archive_member import prepare_group_item

    changed = _changed_origins(state)
    answers = _check_reviewed_responses(state,responses,changed)
    items = deepcopy(state["intake_items"])
    with table_read_session():
        for item in items:
            key = item["id"]
            if key in changed:
                continue
            if "ready" in item or ("question" in item and key not in answers) or ("blocker" in item and key not in answers):
                continue
            try:
                observed = prepare_group_item(item["state"],answers.get(key))
            except (OSError,ValueError,RuntimeError) as exc:
                if key in answers:
                    raise  # Commit none of a mixed response batch on an invalid answer.
                item["blocker"] = {"reason_code":getattr(exc,"reason_code","group_archive_item_failed"),"message":str(exc)}
                continue
            item.pop("blocker",None)
            if observed["status"] == "needs_input":
                item["question"] = _intake_question(item,observed["question"])
            else:
                item.pop("question",None)
                item["ready"] = observed["evidence"]
    # Source bytes are verified before and after observing questions. The current
    # question and unrelated resolved siblings remain available on refusal.
    later = _changed_origins(state)
    if any(key in later and key not in changed for key in answers):
        raise TaskControlError("group_archive_source_changed", "An answered original changed during intake. Reply against its exact version.")
    for index,item in enumerate(items):
        if item["id"] in later:
            items[index] = state["intake_items"][index]
    state["intake_items"] = items
    state["changed_origins"] = later
    save_group(root,state)


_LAYOUT_REFUSAL = "figure_display_stack_label_layout"


def _review_archive(state: dict[str, Any]) -> dict[str, Any]:
    archive = state["request"]["archive_review"]
    return {**archive,"pages":state.get("revised_pages",archive["pages"])}


def revise_reviewed_intake_layout(root: Path, state: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    """Recover a real pre-review layout refusal without revisiting scientific answers."""
    from sciplot_core.task_group_contract import group_layout_revision_schema, validate_reviewed_pages, validate_shape

    validate_shape(decision,group_layout_revision_schema())
    archive = _review_archive(state)
    blocker = state.get("archive_review_blocker",{})
    if (state.get("archive_review_started") or _review_control(root).exists()
            or blocker.get("reason_code")!=_LAYOUT_REFUSAL
            or decision["expected_layout_id"]!=canonical_json_sha256(archive["pages"])):
        raise TaskControlError("group_archive_layout_stale", "Revise the currently blocked native layout, before any archive approval.")
    pages = decision["pages"]
    validate_reviewed_pages(pages,[item["id"] for item in state["intake_items"]])

    def panels(rows: list[dict[str, Any]]) -> dict[str, tuple[str, set[str]]]:
        return {page["id"]:(page["name"],{panel["item_id"] for panel in page["panels"]}) for page in rows}

    if panels(pages)!=panels(archive["pages"]):
        raise TaskControlError("group_archive_layout_scope", "Adjust panel placement or page dimensions without changing pages or their scientific figures.")
    if _changed_origins(state):
        raise TaskControlError("group_archive_source_changed", "A linked original has changed. This layout-only retry cannot change the science.")
    state["revised_pages"] = pages
    state.pop("archive_review_blocker")
    _review_intake(root,state)  # Native review rechecks the unchanged recipient and started stage.
    return reviewed_intake_overview(root,state,checked_origins=True)


def _review_intake(root: Path, state: dict[str, Any]) -> None:
    if (state.get("archive_review_started") or state.get("archive_review_blocker",{}).get("reason_code")==_LAYOUT_REFUSAL
            or state["changed_origins"]
            or not all("ready" in item for item in state["intake_items"])):
        return
    from sciplot_core.panel_assembly.errors import AssemblyError
    from sciplot_core.project_lifecycle import project_file_group_review

    # Freeze the exact ordered requests and catalogue labels; the native owner
    # stages candidate bytes and never saves here.
    try:
        result = project_file_group_review.review(_review_archive(state),str(root),
             {item["id"]:item["state"]["managed_request"] for item in state["intake_items"]},
             _review_control(root),catalog_names={item["id"]:item["label"] for item in state["intake_items"]})
    except AssemblyError as exc:
        state["archive_review_blocker"] = {"reason_code":exc.code,"message":str(exc),"issues":[
            {key:issue[key] for key in ("code","panel_id","plot_id") if key in issue} for issue in exc.issues]}
    except (OSError,ValueError,RuntimeError) as exc:
        code = getattr(exc,"reason_code","group_archive_review_failed")
        state["archive_review_blocker"] = {"reason_code":code,"message":str(exc)}
        if code == "project_file_protocol_incompatible":
            # The comparison owner emits only selected measurement scope and a
            # stable reason here, never a private renderer path or raw records.
            state["archive_review_blocker"].update(
                {key:exc.repair[key] for key in ("item_id","comparison_reason")})
    else:
        state.pop("archive_review_blocker",None)
        state["archive_review_started"] = True
        state["archive_review_id"] = result.get("review_id")
    save_group(root,state)


def reviewed_intake_overview(root: Path, state: dict[str, Any], *, recipient: Path | None = None,
                             checked_origins: bool = False) -> dict[str, Any]:
    from sciplot_core.task_next_step import task_next_step

    changed = (state.get("changed_origins", {}) if checked_origins or state.get("archive_review_started")
               else _changed_origins(state))
    rows, templates = [], []
    for item in state["intake_items"]:
        row = {key:item[key] for key in ("id","label","task_dir")}
        linked = changed.get(item["id"])
        if linked:
            row.update(status="blocked",blocker={"reason_code":"group_archive_source_changed","sources":linked})
        elif "blocker" in item:
            row.update(status="blocked",blocker=item["blocker"])
        elif "question" in item:
            question = item["question"]
            step = task_next_step(item["state"])
            if question["field"] == "exact_coordinate_columns":
                step = {"action":"confirm_exact_original_columns","response_template":{
                    "confirm_plan":True,
                    "choices":{decision["field"]:"CHOOSE AN ADVERTISED COLUMN ID"
                               for decision in question["plan"]["decisions"]}}}
            if question["field"] == "stacked_ftir_blocks":
                step = {"action":"confirm_exact_stacked_spectra","response_template":{
                    "confirm_plan":True,"choices":{"blocks":[]}}}
            if template := step.get("response_template"):
                template["expected_question_id"] = question["question_id"]
                templates.append({"item_id":item["id"],"task_dir":item["task_dir"],"response":template})
            if decline := step.get("cancel_response"):
                decline["expected_question_id"] = question["question_id"]
            row.update(status="needs_input",question=question,
                       task={"status":"needs_input","question":question,"next_step":step})
        else:
            row.update(status="resolved",evidence=item.get("ready"))
            # This reviewed member is held by the group, not by a child task
            # file that the client can inspect or replay on its own.
            row.pop("task_dir")
        rows.append(row)
    questions = [{"item_id":row["id"],"task_dir":row["task_dir"],"question":row["question"]}
                 for row in rows if row["status"]=="needs_input"]
    result = {"kind":"sciplot_task_group","version":1,"group_dir":str(root),
              "status":"needs_input" if questions else "blocked" if any(row["status"]=="blocked" for row in rows) else "planning",
              "title":state["request"]["title"],"items":rows,"questions":questions,
              "next_step":{"action":"review_group_items_then_resume","responses_template":templates}
                          if templates else {"action":"inspect_exact_archive_intake"},
              "archive_review":_review_archive(state),
              "complete_originals":[{k:v for k,v in source.items() if k!="tree_sha256"} for source in state["originals"].values()],
              "disclosure":"The editable archive keeps each listed original byte-for-byte, including hidden and unselected worksheets. "
                           "A separately approved paper export contains only the selected physical evidence."}
    if protocol := state.get("reference_protocol"):
        result["reference_protocol"] = protocol
        for row in rows:
            row["protocol"] = protocol["items"][row["id"]]
    if state.get("archive_review_started"):
        from sciplot_core.project_lifecycle import project_file_group_review

        native = project_file_group_review.inspect(_review_control(root),recipient=recipient)
        result.update(status=native["status"],native_review=native,
                      next_step=native.get("next_step",{"action":"review_native_archive"}))
        result.update({key:native[key] for key in ("review_id","previews","result","receipt","blocker") if key in native})
    elif "archive_review_blocker" in state:
        result.update(status="blocked",blocker=state["archive_review_blocker"])
        if not changed and result["blocker"]["reason_code"]==_LAYOUT_REFUSAL:
            pages = result["archive_review"]["pages"]
            result["next_step"] = {"action":"revise_layout","review_template":{
                "action":"revise_layout","expected_layout_id":canonical_json_sha256(pages),"pages":pages}}
    return result


def start_reviewed_intake(root: Path, request: dict[str, Any]) -> dict[str, Any]:
    """Begin the exact reviewed group under the existing group session lock."""
    from sciplot_core.foundation.research_destination import require_data_destination
    from sciplot_core.task_group_contract import reviewed_child_request
    from sciplot_core.task_group_storage import load_group

    if root.exists():
        state = load_group(root)
        if state["request"] != request:
            raise TaskControlError("group_already_exists", "This intake state belongs to a different experiment group.")
        return resume_reviewed_intake(root,state,[])
    _intake_limits(root,request)
    require_data_destination(root)
    archive = request["archive_review"]
    protocol = None
    if declaration := archive.get("reference_protocol"):
        from sciplot_core.project_lifecycle.project_file_reference_protocol import bind_reference_request, resolve_reference_protocol

        with project_file_read_session(Path(archive["project_file"]),logical=True) as session:
            if (session.project_id!=archive["expected_project_id"]
                    or session.opened_generation!=archive["expected_generation"]):
                raise TaskControlError("reference_protocol_recipient_changed", "Select the current receiving project generation and its reviewed reference.")
            protocol = resolve_reference_protocol(session,declaration).disclosure
    tasks = []
    for item in request["items"]:
        child = item["request"]
        if protocol is not None:
            child = bind_reference_request(child,protocol["items"][item["id"]]["recipe"])
        tasks.append(reviewed_child_request(child,archive))
    originals = _observe_intake_sources(request)
    members = []
    for item,task in zip(request["items"],tasks,strict=True):
        directory = str(root/"tasks"/item["id"]/"initial")
        versions = {path:originals[path]["sha256"] for path in _item_origins(task)}
        member = {"task_dir":directory,"request":task,"phase":"planning","status":"running","source_hashes":versions}
        if "categorical" in task:
            member["source_sha256"] = originals[task["source"]]["tree_sha256"]
        members.append({"id":item["id"],"label":item["label"],"task_dir":directory,"state":member})
    state = {"kind":"sciplot_task_group","version":1,"group_dir":str(root),"request":request,
             "intake_items":members,"originals":originals}
    if protocol is not None:
        state["reference_protocol"] = protocol
    root.mkdir(mode=0o700,parents=True)
    save_group(root,state)
    return resume_reviewed_intake(root,state,[])


def resume_reviewed_intake(root: Path, state: dict[str, Any], responses: list[dict[str, Any]]) -> dict[str, Any]:
    if state.get("archive_review_started"):
        if responses:
            raise TaskControlError("group_archive_request_frozen", "The native review already selects the complete scientific intake.")
    else:
        _prepare_intake(root,state,responses)
        _review_intake(root,state)
    return reviewed_intake_overview(root,state,checked_origins=True)
