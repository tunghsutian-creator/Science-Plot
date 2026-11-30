"""Compile one exact archived XY selection through the existing semantic planner."""

from pathlib import Path
from typing import Any

from sciplot_core.plot_document.schema import closed
from sciplot_core.task_semantic_contract import validate_intent
from sciplot_core.source_tables.read_session import table_read_session

from .context import digest
from .errors import EngineError


def archived_append_schema() -> dict[str, Any]:
    selector = closed({
        "source_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
        "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "table_id": {"type": "string", "pattern": "^table:[0-9]+$"},
        "block_id": {"type": "string", "pattern": "^block:[0-9]+$"},
    })
    coordinate = closed({"column_index": {"type": "integer", "minimum": 0},
                         "quantity": {"type": "string", "minLength": 1, "maxLength": 128},
                         "unit": {"type": "string", "maxLength": 64},
                         "source_unit": {"type": "string", "minLength": 1, "maxLength": 64}},
                        ["column_index", "quantity"])
    return closed({"idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
                   "archived_source": selector, "x": coordinate, "y": coordinate})


def compile_archived_append(request: dict[str, Any], *, literal: Path, read_path: Path) -> dict[str, Any]:
    from sciplot_core.task_semantic_figure import build_request
    from sciplot_core.task_semantic_plan import prepare_plan

    source = request["archived_source"]
    intent = validate_intent({"rule_id": "ordinary_xy",
        "selection": {"blocks": [{"source_id": "source:0", "table_id": source["table_id"], "block_id": source["block_id"]}]},
        **{axis: {**{key: value for key, value in request[axis].items() if key != "column_index"},
                  "column_id": f"column:{request[axis]['column_index']}"} for axis in ("x", "y")}})
    with table_read_session():
        plan = prepare_plan([literal], intent, read_path=read_path)
        if plan["decisions"]:
            raise EngineError("project_file_append_archived_choice_required",
                              "Resolve the remaining scientific choices before appending this archived source.",
                              decisions=plan["decisions"])
        # A stable project-local receipt label, not a scratch or host path.
        state = {"request": {"intent": intent}, "semantic_plan": plan, "intent_revision": 1,
                 "task_dir": "project-file-archived-append:" + request["idempotency_key"]}
        managed = build_request(state, read_path=read_path)
    if managed["rule_id"] != "ordinary_xy" or len(managed["data_binding"]["data_sources"]) != 1:
        raise EngineError("project_file_append_unsupported", "Choose one physical ordinary XY source block.")
    managed["data_binding"]["provenance"]["semantic_task"]["archived_source"] = dict(source)
    managed["data_binding"]["provenance"]["semantic_task"]["archived_append_request_sha256"] = digest(request)
    return managed
