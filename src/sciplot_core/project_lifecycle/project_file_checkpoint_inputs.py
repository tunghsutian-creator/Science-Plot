"""Exact intent and input observations for one experiment checkpoint."""

from collections.abc import Iterator, Sequence
from copy import deepcopy
from dataclasses import dataclass
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.panel_assembly.schema import measured_comparison_page_schema
from sciplot_core.mapping_contract.table_metadata import metadata_confirmations_schema
from sciplot_core.mapping_contract.table_selection import table_selection_schema
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed, project_file_revision_schema
from sciplot_core.source_inspection.acquisition_independence import acquisition_schema, measured_pair_fields

from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_page_pins import page_rebinds_schema
from .project_file_correction_inputs import (
    ReplacementSource, _capture_host, correction_replacement_schema, correction_source_selector,
    normalized_correction_request, replacement_source, verify_replacement_source,
)


def role_columns_schema() -> dict[str, Any]:
    return closed({role: {"type": "integer", "minimum": 0} for role in ("sample", "value", "condition")}, [])


def correction_schema() -> dict[str, Any]:
    fields = {"expected_project_id": IDENTIFIER, "expected_generation": {"type": "string", "minLength": 1},
              "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
              "shared_source": correction_source_selector(),
              "source": {"type": "string", "pattern": "^/"},
              "archived_source": correction_source_selector()}

    required = [key for key in fields if key not in {"source", "archived_source"}]
    fields["page_rebinds"] = page_rebinds_schema()
    fields["mode"] = {"enum": ["plan", "review", "apply"]}
    fields.update(plan_id=DIGEST, replacement_sha256=DIGEST)
    selection = correction_replacement_schema(closed(fields, [*required, "mode"]))
    selection["allOf"] = [{"if": {"required": ["page_rebinds"]},
                           "then": {"properties": {"mode": {"const": "review"}}}},
                          {"if": {"properties": {"mode": {"const": "apply"}}},
                          "then": {"required": ["plan_id", "replacement_sha256"]},
                          "else": {"not": {"anyOf": [{"required": ["plan_id"]}, {"required": ["replacement_sha256"]}]}}}]
    return {"oneOf": [selection, checkpoint_schema(standalone=False), closed({"mode": {"enum": ["review_preview", "approve", "lookup", "cancel"]},
                                       "expected_project_id": IDENTIFIER, "review_id": DIGEST})]}


def checkpoint_schema(*, standalone: bool = True) -> dict[str, Any]:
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
    pair = closed({"figure_id": IDENTIFIER, "reference_revision": revision, "observed_figure_id": IDENTIFIER,
                   **measured_pair_fields()},
                  ["figure_id", "reference_revision", "observed_figure_id", "condition"])
    schema = closed({
        "mode": {"const": "review"}, "expected_project_id": IDENTIFIER, "expected_generation": name,
        "idempotency_key": {**name, "maxLength": 128}, "page_rebinds": page_rebinds_schema(),
        "new_comparisons": {"type": "array", "minItems": 1, "maxItems": 12, "items": pair},
        "comparison_page": measured_comparison_page_schema(),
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
    if standalone:
        from sciplot_core.task_schema_compaction import compact_discovery_schema

        # This fragment can be inspected independently or embedded in a tool.
        # A resource boundary keeps its anchors independent of both enclosing roots.
        operations = compact_discovery_schema(schema["properties"]["operations"])
        schema["properties"]["operations"] = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "urn:sciplot:checkpoint:operations", **operations,
        }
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
    old: set[str] = set()
    retests: set[str] = set()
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


def acquisition_operation_schema() -> dict[str, Any]:
    from sciplot_core.task_bound_heatmap import heatmap_request_schema
    from sciplot_core.task_semantic_contract import intent_schema

    anchor = {"kind": {"const": "new_acquisition"}, "source": {"type": "string", "pattern": "^/"},
              "figure_id": IDENTIFIER}
    dma = intent_schema()
    dma["properties"]["rule_id"] = {"const": DMA_TEMPERATURE_RULE_ID}
    dma["required"] = [*dma["required"], "rule_id"]
    heatmap = heatmap_request_schema()["properties"]["heatmap"]
    return {"oneOf": [
        closed({**anchor, "intent": dma}, [*anchor, "intent"]),
        closed({**anchor, "heatmap": heatmap}, [*anchor, "heatmap"]),
    ], "description": "Acquire one new, independent measured DMA temperature sweep or exact original XLSX scalar map; the compound review owns approval."}


@dataclass(frozen=True)
class PreparedAcquisition:
    request: dict[str, Any]
    evidence: dict[str, Any]


def prepare_checkpoint_acquisition(op: dict[str, Any], captured: ReplacementSource, *,
                                   key: str) -> PreparedAcquisition:
    """Prepare and attest exact captured measurements without saving or showing a standalone task."""
    from sciplot_core.plot_engine.contracts import validate_create
    from sciplot_core.task_bound_heatmap import prepare_bound_heatmap
    from sciplot_core.task_dma_archive_review import dma_review_evidence
    from sciplot_core.task_semantic_contract import validate_intent
    from sciplot_core.task_semantic_creation import build_managed_request
    from sciplot_core.task_semantic_plan import prepare_plan

    literal = captured.literal
    if (captured.archived or not literal.is_absolute() or literal.suffix.casefold() != ".xlsx"
            or str(literal) != op["source"]):
        raise EngineError("checkpoint_acquisition_original_required",
                          "Choose one newly captured original XLSX at the exact supplied location.")
    task = {"version": 1, "action": "create"}
    state: dict[str, Any] = {"task_dir": f"{key}:{op['figure_id']}", "request": task,
                             "source_hashes": {str(literal): captured.sha256}, "intent_revision": 1,
                             "creation_admission": {"route": "managed_plot"}}
    if "intent" in op:
        intent = validate_intent(op["intent"])
        if intent.get("rule_id") != DMA_TEMPERATURE_RULE_ID:
            raise EngineError("checkpoint_acquisition_unsupported", "Choose a measured DMA temperature sweep.")
        task.update(sources=[str(literal)], intent=intent)
        plan = prepare_plan([literal], intent, read_path=captured.read_path)
        if plan["decisions"]:
            raise EngineError("checkpoint_acquisition_selection_required",
                              "Bind the exact original measured DMA blocks or coordinates before review.",
                              decisions=plan["decisions"])
        state["semantic_plan"] = plan
        managed = build_managed_request(state, read_path=captured.read_path)
        evidence = dma_review_evidence(state)
        rule = DMA_TEMPERATURE_RULE_ID
    else:
        task.update(source=str(literal), heatmap=deepcopy(op["heatmap"]))
        managed, evidence = prepare_bound_heatmap(state, read_path=captured.read_path)
        rule = BOUND_HEATMAP_RULE
    managed = validate_create(managed)
    assert managed["rule_id"] == rule
    return PreparedAcquisition(managed, {"rule_id": rule, "physical_source": evidence})


def require_distinct_scalar_original(session: ProjectFileSession, baseline: dict[str, Any], pair: dict[str, Any],
                                     op: dict[str, Any], captured: ReplacementSource) -> None:
    from .attachment_sources import registered_source_version
    from .contracts import RevisionToken
    from .project_file_source_delta import same_measured_worksheet
    from .project_file_sources import archived_source
    from .project_file_catalog import saved_project_file_figure

    token = RevisionToken.from_payload(pair["reference_revision"])
    _, reference = saved_project_file_figure(session, token.plot_id, exact_plot_id=True)
    if RevisionToken.of(reference) != token:
        raise EngineError("checkpoint_comparison_stale", "Select the exact current scalar reference again.")
    if reference["scientific"]["provenance"]["managed"]["rule_id"] != BOUND_HEATMAP_RULE:
        return  # The existing measured comparator diagnoses unlike science.
    original, = reference["scientific"]["data_sources"]
    identity = registered_source_version(baseline, original["path"], original["sha256"])
    if identity is None:
        raise EngineError("checkpoint_acquisition_original_required", "The exact retained scalar original is unavailable.")
    with archived_source(session, identity[0], original["sha256"]) as (literal, prior):
        if literal.suffix.casefold() not in {".xlsx", ".xlsm"}:
            return  # Cross-format scrutiny still uses exact measured comparison evidence.
        if same_measured_worksheet(prior.read_bytes(), original["table_selection"]["sheet"],
                                   captured.read_path.read_bytes(), op["heatmap"]["table_selection"]["sheet"]):
            raise EngineError("checkpoint_comparison_same_scalar_acquisition",
                              "The candidate worksheet contains the same original observations. A new selection is not a new acquisition.")
