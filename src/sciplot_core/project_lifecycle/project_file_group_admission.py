"""Adopt already prepared members into the existing private review Store."""

from sciplot_core.project_commands import ProjectCommand, ProjectCommands
from sciplot_core.project_store.save_as_sources import FILE_MANAGED_GROUP_ADAPTER, bind_staged_source_copies

from .errors import EngineError


def admit_reviewed_group(store, snapshot, key, mutation, *, candidate_id, new=False):
    command = ProjectCommand.create("semantic_record", key, project_id=snapshot["project_id"],
        expected_generation=snapshot["generation"],
        read_set={name: snapshot["files"].get(name, {}).get("sha256") for name in mutation.writes},
        write_set=sorted(mutation.writes), request={"adapter": FILE_MANAGED_GROUP_ADAPTER,
            "prepared_digest": mutation.prepared_digest, "managed_group": {"destination": str(store.root),
            "figure_ids": [row["figure_id"] for row in mutation.result["figures"]],
            "intent": "reviewed_intake", "candidate_id": candidate_id}})
    app = ProjectCommands(store)
    if new:
        draft = app.stage_prepared(command, mutation)
        bind_staged_source_copies(store, command)
        saved = app.decide(command, decision_id=draft["decision_id"], accept=True)
    else:
        saved = app.publish_prepared(command, mutation)
    if saved["phase"] != "complete":
        raise EngineError("project_file_group_review_unconfirmed", "The private work did not complete. No archive was saved.")
    return saved
