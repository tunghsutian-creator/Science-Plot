"""Exact intent and input observations for one experiment checkpoint."""

from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.mapping_contract.table_metadata import metadata_confirmations_schema
from sciplot_core.mapping_contract.table_selection import table_selection_schema
from sciplot_core.plot_document.schema import IDENTIFIER, closed, project_file_revision_schema
from sciplot_core.source_inspection.acquisition_independence import acquisition_schema

from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_page_pins import page_rebinds_schema
from .project_file_correction_inputs import (
    ReplacementSource, _capture_host, correction_replacement_schema, correction_source_selector,
    normalized_correction_request, replacement_source, verify_replacement_source,
)


def checkpoint_schema() -> dict[str, Any]:
    from .mechanical_batch import role_columns_schema
    from .project_file_checkpoint_acquisition import acquisition_operation_schema
    from sciplot_core.task_group_contract import reference_protocol_schema
    path = {"type": "string", "pattern": "^/"}
    name = {"type": "string", "minLength": 1}
    workbook = correction_replacement_schema(closed({
        "kind": {"const": "workbook_correction"}, "shared_source": correction_source_selector(),
        "source": path, "archived_source": correction_source_selector(),
    }, ["kind", "shared_source"]))
    batch = {"source": path, "plot_id": name, "base_revision": {"type": "integer", "minimum": 0}}
    categorical = {"table_selection": table_selection_schema(), "metadata_confirmations": metadata_confirmations_schema(),
                   "role_columns": role_columns_schema()}
    choices = {"type": "array", "items": name, "minItems": 1, "uniqueItems": True}
    frequency_mapping = {"type": "object", "minProperties": 1, "propertyNames": name,
                         "additionalProperties": closed({"sample": name, "result": name})}
    required = ["kind", "source", "plot_id", "base_revision"]
    revision = project_file_revision_schema()
    comparison = closed({"expected_revision": revision, "action": {"enum": ["refresh", "keep_historical"]},
                         "operands": closed({side: revision for side in ("reference", "observed")}),
                         "acquisition": acquisition_schema()}, ["expected_revision", "action", "operands"])
    comparison["allOf"] = [{"if": {"properties": {"action": {"const": "keep_historical"}}},
                            "then": {"not": {"required": ["acquisition"]}}}]
    protocol = reference_protocol_schema()["properties"]
    item = protocol["items"]["additionalProperties"]["properties"]
    pair = closed({"figure_id": IDENTIFIER, "reference_revision": revision, "observed_figure_id": IDENTIFIER,
                   **{key: item[key] for key in ("condition", "specimens", "acquisition")}},
                  ["figure_id", "reference_revision", "observed_figure_id", "condition"])
    schema = closed({
        "mode": {"const": "review"}, "expected_project_id": IDENTIFIER, "expected_generation": name,
        "idempotency_key": {**name, "maxLength": 128}, "page_rebinds": page_rebinds_schema(),
        "new_comparisons": {"type": "array", "minItems": 1, "maxItems": 12, "items": pair},
        "comparison_page": protocol["comparison_page"],
        "comparison_updates": {"type": "array", "minItems": 1, "maxItems": 12, "items": comparison},
        "operations": {"type": "array", "minItems": 0, "maxItems": 32, "items": {"oneOf": [
            workbook,
            acquisition_operation_schema(),
            closed({**batch, **categorical, "kind": {"const": "scoped_retest"}, "replace_samples": choices},
                   [*required, "replace_samples"]),
            closed({**batch, "kind": {"const": "scoped_retest"}, "layers": choices},
                   [*required, "layers"]),
            {"oneOf": [
                closed({**batch, **categorical, "kind": {"const": "new_runs"}, "figure_id": IDENTIFIER, "batch_id": IDENTIFIER},
                       [*required, "figure_id"]),
                closed({**batch, "kind": {"const": "new_runs"}, "figure_id": IDENTIFIER,
                        "mapping": frequency_mapping}, [*required, "figure_id", "mapping"]),
            ]},
        ]}},
    }, ["mode", "expected_project_id", "expected_generation", "idempotency_key", "operations"])
    schema["allOf"] = [{"if": {"not": {"required": ["comparison_updates"]}},
                        "then": {"properties": {"operations": {"minItems": 2}}}}]
    schema["dependentRequired"] = {"new_comparisons": ["comparison_page"], "comparison_page": ["new_comparisons"]}
    return schema


def normalized_checkpoint_request(request: dict[str, Any]) -> dict[str, Any]:
    operations = [normalized_correction_request(op) for op in request["operations"]]
    acquisitions = {op["figure_id"] for op in operations if op["kind"] == "new_acquisition"}
    paired = request.get("new_comparisons", ())
    if (acquisitions != {row["observed_figure_id"] for row in paired}
            or len(acquisitions) != len(paired) or len({row["figure_id"] for row in paired}) != len(paired)):
        raise EngineError("checkpoint_new_comparison_scope", "Select one fresh comparison of each new independent acquisition.")
    if acquisitions and not any(op["kind"] == "workbook_correction" for op in operations):
        raise EngineError("checkpoint_new_comparison_scope", "Use ordinary reviewed intake unless also correcting a retained original.")
    old = set()
    retests = set()
    for op in operations:
        kind = op["kind"]
        if kind == "new_acquisition":
            continue
        key = op["shared_source"]["source_id"] if kind == "workbook_correction" else op["plot_id"]
        targets = old if kind == "workbook_correction" else retests
        if kind != "new_runs":
            if key in targets:
                raise EngineError("checkpoint_duplicate_target", "Choose one operation for each original or retest target.", target=key)
            targets.add(key)
    comparisons = [row["expected_revision"]["plot_id"] for row in request.get("comparison_updates", ())]
    if len(comparisons) != len(set(comparisons)):
        raise EngineError("checkpoint_duplicate_target", "Choose one disposition for each exact comparison.")
    return {**request, "operations": operations}


@contextmanager
def checkpoint_sources(session: ProjectFileSession, operations: Sequence[dict[str, Any]]) -> Iterator[list[ReplacementSource]]:
    """Capture each exact host locator once while keeping independent identities distinct."""
    with ExitStack() as stack:
        host: dict[Path, ReplacementSource] = {}
        archived: dict[tuple[str, str], ReplacementSource] = {}
        directory = Path(stack.enter_context(TemporaryDirectory(prefix="sciplot-checkpoint-")))
        result = []
        for op in operations:
            if "archived_source" in op:
                select = op["archived_source"]
                key = (select["source_id"], select["sha256"])
                if key not in archived:
                    archived[key] = stack.enter_context(replacement_source(session, op))
                observed = archived[key]
            else:
                literal = Path(op["source"])
                if literal not in host:
                    data, digest = _capture_host(literal)
                    parent = directory / str(len(host))
                    parent.mkdir()
                    snapshot = parent / literal.name
                    snapshot.write_bytes(data)
                    snapshot.chmod(0o400)
                    host[literal] = ReplacementSource(literal, snapshot, digest, False)
                observed = host[literal]
            if op["kind"] == "workbook_correction" and observed.sha256 == op["shared_source"]["sha256"]:
                raise EngineError("project_file_shared_source_changed", "Use changed original workbook bytes.",
                                  source=str(observed.literal))
            result.append(observed)
        yield result


def verify_checkpoint_sources(session: ProjectFileSession, operations: Sequence[dict[str, Any]],
                              expected_sha256s: Sequence[str]) -> None:
    """Bind approval to reviewed bytes at the recorded locator, not its basename."""
    verified: set[tuple[Path, str]] = set()
    for op, expected in zip(operations, expected_sha256s, strict=True):
        if "archived_source" in op:
            verify_replacement_source(session, op, expected)
            continue
        key = (Path(op["source"]), expected)
        if key not in verified and _capture_host(key[0])[1] != expected:
            raise EngineError("checkpoint_source_changed", "Review the changed input again.", source=str(key[0]))
        verified.add(key)
