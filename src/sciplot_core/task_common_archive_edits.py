"""Route portable common edits to the same exact typed plan as explicit edits."""

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import project_file_intent
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_figure

if TYPE_CHECKING:
    from sciplot_core.project_lifecycle.application import ProjectApplication


ARCHIVE_COMMON_FIELDS = ("legend_columns", "series_labels", "series_visibility")


def plan_archive_common_edit(
    owner: "ProjectApplication", path: Path, options: dict[str, Any], *,
    figure_id: str | None, task_dir: Path | None,
    compile_common: Callable[[dict[str, Any], dict[str, Any], str], dict[str, Any]],
) -> dict[str, Any]:
    unsupported = set(options).difference(ARCHIVE_COMMON_FIELDS)
    if unsupported:
        raise EngineError("common_edit_unavailable", "Use an exact saved-figure common edit or its advertised plot intent.",
                          action="correct_common_edit", fields=sorted(unsupported),
                          available=list(ARCHIVE_COMMON_FIELDS), request_executed=False)
    key = "archive-common:" + (canonical_json_sha256(str(task_dir)) if task_dir is not None else uuid4().hex)
    with project_file_read_session(path) as session:
        _, document = saved_project_file_figure(session, figure_id)
        changes = compile_common(document, options, key)["changes"]
        edits = [{"property": change["property"], "target_id": target, "value": change["value"]}
                 for change in changes for target in change["target"]]
        request = {"mode": "plan", "plot_id": document["plot_id"], "base_revision": document["revision"],
                   "idempotency_key": key, "expected_project_id": session.project_id,
                   "expected_revision": RevisionToken.of(document).to_payload(),
                   **(edits[0] if len(edits) == 1 else {"edits": edits})}
        result = project_file_intent(owner, session.path, request, preview_session=session)
    if "apply_request" in result:
        result = {**result, "next_step": {"action": "plot.intent", "plot": str(path),
                                        "request_field": "apply_request", "approval_required": True}}
    return result
