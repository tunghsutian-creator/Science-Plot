"""Discover the existing prepared native suite handoff from an archive."""

import json
from typing import Any

from .project_file import ProjectFileSession


def prepared_archive_handoff(session: ProjectFileSession) -> dict[str, Any] | None:
    """Discover sealed candidate IDs; only save-project can check eligibility."""
    from sciplot_core.workflow.native_suite_bindings import parse_suite_bindings

    generation = session.opened_generation
    observation = session.store.observe_members(("suite.json",), generation=generation, projection=False)
    manifest = observation.members["suite.json"].data
    if manifest is None:
        return None
    try:
        bindings = parse_suite_bindings(json.loads(manifest))
        plan = bindings.prepared_input
        documents = bindings.documents()
        if plan is None or not documents:
            return None
        snapshot = observation.selected
        plans = [versions[plan.version] for versions in snapshot["sources"].values() if plan.version in versions]
        if sum(candidate.get("locator") == plan.locator for candidate in plans) != 1:
            return None
        for document in documents:
            bindings.native_locator(document)
            if f"@delivery/editable/{document['id']}.vsz" not in snapshot["files"]:
                return None
    except (ValueError, KeyError, TypeError):
        return None
    target = str(session.path)
    return {"kind": "sciplot_project_file_prepared_migration", "version": 1, "read_only": True,
            "project_file": target, "project_id": session.project_id, "generation": generation,
            "prepared_plan_sha256": plan.version, "eligibility": "not_checked",
            "figures": [{"figure_id": document["id"]} for document in documents],
            "next_step": {"command": "sciplot rheology save-project --request REQUEST.json --json",
                          "required": ["project_file", "figure_ids"],
                          "request": {"version": 1, "source_project": target, "source_project_id": session.project_id,
                                      "source_generation": generation, "prepared_plan_sha256": plan.version,
                                      "idempotency_key": f"prepared-native-suite:{generation}"}}}
