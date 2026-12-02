"""Review curated flexural originals and save their two figures as one task."""

from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.mechanical_figure_contract import mechanical_figure_contract
from sciplot_core.task_errors import TaskControlError

if TYPE_CHECKING:
    from sciplot_core.semantic_sources.curated_mechanical_workbooks import CuratedMechanicalWorkbook

RULE = "flexural_curve"
REVIEW = "flexural_source_review"


def _observe(state: dict[str, Any]) -> tuple["CuratedMechanicalWorkbook", ...]:
    from sciplot_core.semantic_sources.curated_mechanical_workbooks import read_curated_mechanical_workbooks
    from sciplot_core.task_planning import assert_source_current

    source = assert_source_current(state)
    books = read_curated_mechanical_workbooks(source, rule_id=RULE) if source.is_dir() else None
    if not books:
        raise TaskControlError("flexural_portable_curated_required",
                               "Choose a folder of curated flexural workbooks with named representative and specimen sheets.")
    assert_source_current(state)
    return books


def _column(column: Any) -> dict[str, Any]:
    return {key: getattr(column, key) for key in ("quantity", "column_index", "header", "unit", "unit_row_index")}


def _evidence(books: tuple["CuratedMechanicalWorkbook", ...], digest: str) -> dict[str, Any]:
    from sciplot_core.semantic_sources.curated_mechanical_workbooks import REPRESENTATIVE_SHEET, SPECIMEN_SHEET

    curve, strength = mechanical_figure_contract(RULE).tasks
    workbooks = []
    for book in books:
        column, = (item for item in book.metric_columns if item.quantity == strength.y_metric)
        excluded = [row.row_index for row in book.specimens if dict(row.metrics)[column.quantity] is None]
        gaps = [row for row, x, y in book.curve_rows if x is None or y is None]
        if len(book.specimens) == len(excluded):
            raise TaskControlError("flexural_specimens_unavailable",
                                   f"{book.source.name} has no finite measured specimen strength.")
        workbooks.append({
            "file_name": book.source.name, "sha256": book.sha256, "sample": book.sample,
            "representative": {"sheet": REPRESENTATIVE_SHEET, "role": "supplied_representative",
                               "x": _column(book.x_column),
                               "y": _column(book.y_column), "row_count": len(book.curve_rows), "omitted_rows": gaps},
            "specimens": {"sheet": SPECIMEN_SHEET, "strength": _column(column),
                          "identity_column": _column(book.specimen_column),
                          "valid_n": len(book.specimens) - len(excluded), "total_n": len(book.specimens),
                          "omitted_rows": excluded},
        })
    return {"kind": "curated_flexural_source_review", "source_sha256": digest, "workbooks": workbooks,
            "figures": [{"figure_id": item.figure_id, "title": item.title} for item in (curve, strength)]}


def _question_id(state: dict[str, Any], evidence: dict[str, Any]) -> str:
    return canonical_json_sha256({"task": state["task_dir"], "request": state["request"], "evidence": evidence},
                                 allow_nan=False)


def run_flexural_archive(root: Path, state: dict[str, Any], target: Path) -> None:
    from sciplot_core.task_storage import save_task

    if target.is_relative_to(Path(state["request"]["source"])):
        raise TaskControlError("invalid_project_file_target", "Choose a project file outside its original input folder.")
    if "flexural_approval" not in state:
        evidence = _evidence(_observe(state), state["source_sha256"])
        question = {"field": REVIEW, "question_id": _question_id(state, evidence), "evidence": evidence}
        state.pop("blocker", None)
        state.update(status="needs_input", phase="scientific_choice", question=question)
        save_task(root, state)
        return

    _save_approved(root, state, target)


def _save_approved(root: Path, state: dict[str, Any], target: Path) -> None:
    from sciplot_core.plot_backends.figure_plan import capability_profile
    from sciplot_core.project_commands import SourceTreeRead
    from sciplot_core.project_lifecycle.project_file_managed_group import project_file_create_managed_group
    from sciplot_core.project_store.errors import ProjectConflict
    from sciplot_core.task_planning import assert_source_current
    from sciplot_core.task_storage import save_task

    original = SourceTreeRead(state["request"]["source"], state["source_sha256"])
    figures = {item.figure_id: item.title for item in mechanical_figure_contract(RULE).tasks}
    ids = tuple(figures)
    approved = state["flexural_approval"]
    with ExitStack() as scientific_inputs:
        def prepare() -> dict[str, dict[str, Any]]:
            books = _observe(state)
            if _question_id(state, _evidence(books, state["source_sha256"])) != approved:
                raise TaskControlError("source_changed", "The workbook no longer matches the reviewed physical selection.")
            from sciplot_core.workflow.flexural_archive_figures import flexural_fact_scope, prepare_flexural_figures

            scientific_inputs.enter_context(flexural_fact_scope(books))
            return prepare_flexural_figures(books, project_file=target)

        # The existing sealed receipt can be recovered without calling prepare
        # or reopening original workbooks, even after they have moved.
        try:
            result = project_file_create_managed_group(target, idempotency_key=str(root),
                request_identity={"kind": "curated_flexural_v1", "original": original.to_payload(), "review": approved},
                figure_ids=ids, prepare=prepare, capabilities=capability_profile(), source_tree=original, catalog_names=figures)
        except ProjectConflict:
            # Diagnose a changed input only when the original hash actually changed.
            assert_source_current(state)
            raise
    first = result["figures"][0]
    result.update(primary_figure_id=ids[0], export_performed=False, ready_to_use=False,
                  next_step={"action": "project.open", "arguments": first["open_arguments"]})
    state.pop("blocker", None)
    state.update(status="complete", phase="finished", result=result)
    save_task(root, state)


def answer_flexural_review(root: Path, state: dict[str, Any], response: dict[str, Any]) -> None:
    """Accept only an observed source-bound review; cancel without any archive write."""
    from sciplot_core.task_storage import save_task

    question = state.get("question", {})
    if (state["status"] != "needs_input" or question.get("field") != REVIEW
            or set(response) != {"expected_question_id", "confirm_plan"}
            or type(response["confirm_plan"]) is not bool):
        raise TaskControlError("invalid_task_response", "Answer the current flexural source review or retry the same work.")
    if response["expected_question_id"] != question["question_id"]:
        raise TaskControlError("stale_task_question", "Use the current flexural workbook review ID.")
    state.pop("question")
    if not response["confirm_plan"]:
        state.update(status="cancelled", phase="finished")
        save_task(root, state)
        return
    state["flexural_approval"] = question["question_id"]
    state.update(status="running", phase="creating")
    save_task(root, state)
    run_flexural_archive(root, state, Path(state["request"]["project_file"]))
