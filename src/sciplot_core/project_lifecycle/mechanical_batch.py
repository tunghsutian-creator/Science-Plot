"""Plan a scoped correction or independent new batch of raw mechanical repeats."""
from collections import Counter
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from typing import Any, overload

from sciplot_core.data_mapping.original_tables import source_table_snapshot
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.foundation.json_hashing import canonical_json_sha256 as digest
from sciplot_core.mapping_contract.table_metadata import metadata_confirmations_schema
from sciplot_core.mapping_contract.table_selection import table_selection_schema
from sciplot_core.plot_grammar import validate_figure_spec
from sciplot_core.plot_document.replicates import RULE, align_replicate_legend
from sciplot_core.plot_document.schema import closed, DIGEST
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.categorical_replicates import resolve_replicates
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.source_inspection.physical_selection import selection_witness
from sciplot_core.studio_render.categorical_bindings import categorical_table_facts
from sciplot_core.task_categorical_archive import build_archive_request
from sciplot_core.task_semantic_axes import ordinary_axis
from .batch_publish import PreparedBatch, affected_pages, publish_batch
from .context import repository_scope
from .errors import EngineError
from .project_file_summary import project_file_figure


def role_columns_schema() -> dict[str, Any]:
    return closed({role: {"type": "integer", "minimum": 0} for role in ("sample", "value", "condition")}, [])


def _request(wire: dict[str, Any], *, joined: bool = False) -> None:
    string={"type":"string","minLength":1}
    validate_wire(wire, closed({"operation":{"enum":["correct_batch","new_batch"]},"mode":{"enum":["plan","apply"]},
        "source":{**string,"pattern":"^/"},"out":{**string,"pattern":"^/.*\\.sciplot$"},"plan_id":DIGEST,"source_sha256":DIGEST,
        "expected_generation":string,"base_revision":{"type":"integer","minimum":0},"plot_id":string,
        "replace_samples":{"type":"array","items":string,"minItems":1,"uniqueItems":True},
        "table_selection": table_selection_schema(), "metadata_confirmations": metadata_confirmations_schema(),
        "role_columns": role_columns_schema()},
        ["operation","mode","source","expected_generation","base_revision","plot_id"]),code="invalid_batch_request")
    correction=wire["operation"]=="correct_batch"
    if (("out" in wire) != (not correction and not joined) or ("replace_samples" in wire)!=correction
            or any((wire["mode"]=="apply") != (key in wire) for key in ("plan_id", "source_sha256"))):
        raise EngineError("invalid_batch_request","Specify replace_samples for a correction, or an unused output file for a new batch. Apply only a confirmed plan.")


def _rebind(old: dict[str, Any], new_path: Path, fields: list[dict[str, Any]], wire: dict[str, Any], old_row_count: int) -> tuple[dict[str, Any],dict[str,int],dict[str,Any]]:
    before=old["categorical"]
    binding=deepcopy(before)
    sha=file_sha256(resolve_source_path(new_path))
    selection=deepcopy(wire.get("table_selection",binding["table_selection"]))
    if "table_selection" not in wire and selection["data_end_row"]==old_row_count:
        catalog=source_table_snapshot(new_path,sheets=[selection["sheet"]],expected_sha256=sha)
        if catalog is None or not catalog["tables"]:
            raise EngineError("batch_table_missing","Choose an original table with the required worksheet.")
        selection["data_end_row"]=catalog["tables"][0]["row_count"]
    # Declarations identify original bytes, not future tables. Read only evidence for the replacement.
    binding.pop("metadata_confirmations", None)
    # Style selectors identify groups in the OLD source. Presentation is carried
    # below by the actual sample/condition identity, never by stale source IDs.
    binding.pop("series_styles", None)
    if "metadata_confirmations" in wire:
        binding["metadata_confirmations"] = wire["metadata_confirmations"]
    binding.update(source_sha256=sha,source_namespace=str(new_path),table_selection=selection)
    selected = categorical_table_facts(new_path,binding)
    candidates = selected["columns"]
    by_index={c["index"]:c for c in fields}
    declared = wire.get("role_columns", {})
    if "condition" in declared and before.get("condition_column") is None:
        raise EngineError("batch_role_unresolved", "The saved recipe declares no condition column.")

    def match(role: str,index: int) -> int:
        src=by_index[index]
        matches=[c for c in candidates if (c["header"],c["unit"])==(src["header"],src["unit"])]
        if role in declared:
            matches = [item for item in matches if item["index"] == declared[role]]
        if len(matches)!=1:
            raise EngineError("batch_role_unresolved","Bind one exact original quantity, header and unit; no column-position fallback or implicit conversion.",
                              expected={"role":role,"header":src["header"],"unit":src["unit"]},
                              source_sha256=sha, sheet=selection["sheet"],
                              candidates=[{k:c[k] for k in ("index","header","unit")} for c in candidates],
                              selection_witness=selection_witness(selected, roles={"candidate": matches[0]["index"]} if matches else {}))
        return int(matches[0]["index"])
    roles={"sample":match("sample",before["sample_column"]),"value":match("value",before["value_columns"][0]["column_index"])}
    binding["sample_column"]=roles["sample"]
    binding["value_columns"][0]["column_index"]=roles["value"]
    if before.get("condition_column") is not None:
        roles["condition"]=match("condition",before["condition_column"])
        binding["condition_column"]=roles["condition"]
    return binding,roles,selection_witness(selected, roles=roles)


@overload
def run_mechanical_batch(path: Path, wire: dict[str, Any], *,
                       attached: None = None) -> dict[str, Any]: ...


@overload
def run_mechanical_batch(path: Path, wire: dict[str, Any], *,
                       attached: tuple[Any, Any, Any]) -> PreparedBatch: ...


def run_mechanical_batch(path: Path, wire: dict[str, Any], *,
                         attached: tuple[Any, Any, Any] | None = None) -> dict[str, Any] | PreparedBatch:
    _request(wire, joined=attached is not None)
    source=canonical_path(Path(wire["source"]))
    with (nullcontext(attached) if attached is not None else project_file_figure(
            path, wire["plot_id"], exact_plot_id=True)) as (session,owner,document):
        if session.opened_generation!=wire["expected_generation"] or document["revision"]!=wire["base_revision"]:
            raise EngineError("batch_revision_conflict","Reopen the figure and plan against its current revision and generation.")
        if attached is None and wire["operation"]=="new_batch" and Path(wire["out"]).exists():
            raise EngineError("batch_destination_exists","Choose an unused .sciplot file. The original stays unchanged.")
        root=owner.attachment.root
        with repository_scope(owner), owner.backend_scope(), owner.query_scope(root):
            old=resolve_provenance_value(root,document,"binding")[RULE]
            prior=resolve_provenance_value(root,document,"replicate_evidence")
            old_source=document["scientific"]["data_sources"][0]
            literal=Path(old_source["path"])
            old_fields=categorical_table_facts(literal,old["categorical"])["columns"]
            sheet=old["categorical"]["table_selection"]["sheet"]
            old_catalog=source_table_snapshot(literal,sheets=[sheet],expected_sha256=old_source["sha256"])
            assert old_catalog is not None  # The original table was admitted above.
            old_rows=old_catalog["tables"][0]["row_count"]
        binding,roles,witness=_rebind(old,source,old_fields,wire,old_rows)
        correction = wire["operation"] == "correct_batch"
        if correction:
            binding["category_order"]=list(dict.fromkeys(g["sample"] for g in prior["groups"]))
            if binding.get("condition_column") is not None:
                binding["condition_order"]=list(dict.fromkeys(g["condition"] for g in prior["groups"]))
        else:
            # A new experiment gets its own specimen IDs, conditions, order and display labels.
            for key in ("category_order","condition_order","include_categories","category_aliases"):
                binding.pop(key, None)
        candidate=build_archive_request({"request":{"source":str(source)},"task_dir":str(path),
            "categorical_choice":binding}, missing_values=old["missing_values"])
        model=candidate["data_binding"]
        _,now,_=resolve_replicates(model["data_sources"][0],model["provenance"][RULE])
        previous = {(g["sample"],g["condition"]): g for g in prior["groups"]}
        incoming = {(g["sample"],g["condition"]): g for g in now["groups"]}
        if correction and previous.keys() != incoming.keys():
            raise EngineError("batch_groups_changed","Every selected original group must be represented.")
        changed, rebound = [], []
        for ident, after in incoming.items():
            before = previous.get(ident)
            summary = {k: after[k] for k in ("n","mean","sample_sd")}
            if before is None:
                changed.append({"sample":ident[0],"condition":ident[1],"before":None,"after":summary})
                continue
            if (before["quantity"],before["unit"]) != (after["quantity"],after["unit"]):
                raise EngineError("batch_groups_changed","The measured quantity and unit must match.")
            # A raw-table correction binds every group to the replacement original. Explicitly
            # distinguish this provenance change from a genuine change in measurements.
            a,b = before["observations"], after["observations"]
            original_cells_changed = a != b or before["excluded"] != after["excluded"]
            rebound.append({"sample":ident[0],"condition":ident[1],
                "original_cells_changed":original_cells_changed,
                **({"observations_before":a,"observations_after":b,
                    "excluded_before":before["excluded"],"excluded_after":after["excluded"]}
                   if original_cells_changed else {})})
            old_values = Counter(x["value"] for x in a)
            new_values = Counter(x["value"] for x in b)
            if old_values != new_values or len(before["excluded"]) != len(after["excluded"]):
                changed.append({"sample":ident[0],"condition":ident[1],
                    "before":{k:before[k] for k in summary},"after":summary,
                    "removed_values":list((old_values-new_values).elements()),"added_values":list((new_values-old_values).elements()),
                    "rows_before":a, "rows_after":b, "excluded_before":before["excluded"],"excluded_after":after["excluded"]})
        fresh=candidate["template_definition"]["figure_spec"]
        if correction:
            allowed=set(wire["replace_samples"])
            if not allowed <= {sample for sample,_ in previous} or any(g["sample"] not in allowed for g in changed):
                raise EngineError("batch_sample_scope_conflict","The replacement table also changes an unapproved sample.",changed_groups=changed)
            if not changed:
                raise EngineError("batch_no_scientific_change","No selected observation changed; no correction was applied.")
            # Keep edited presentation. If a new auto-domain would cut off explicit retained ticks,
            # include both the new data envelope and those ticks before validating the full figure.
            spec=figure_spec(document)
            old_groups=prior["groups"]
            old_limits, old_ticks, _, _=ordinary_axis("y", {"quantity":old_groups[0]["quantity"]},
                old_groups[0]["unit"],[0., *(g["mean"]+sign*g["sample_sd"] for g in old_groups for sign in (-1,1))])
            scale=next(sc for sc in spec["scales"] if sc["dimension"]=="y")
            axis=next(ax for ax in spec["views"][0]["axes"] if ax["scale_id"]==scale["id"])
            new_scale=next(sc for sc in fresh["scales"] if sc["dimension"]=="y")
            new_axis=next(ax for ax in fresh["views"][0]["axes"] if ax["scale_id"]==new_scale["id"])
            if scale["domain"]==old_limits:
                retained = axis["ticks"] if axis["ticks"] != old_ticks else []
                limits = [*new_scale["domain"], *retained]
                scale["domain"] = [min(limits),max(limits)]
            if axis["ticks"]==old_ticks:
                axis["ticks"]=[v for v in new_axis["ticks"] if scale["domain"][0]<=v<=scale["domain"][1]]
            candidate["template_definition"]["figure_spec"]=spec
        else:
            # Transfer mark styling only when its experimental identity still exists; a new
            # sample gets the house style, never the old sample that occupied its position.
            saved=figure_spec(document)
            old_layers={layer["dataset_id"]:layer for layer in saved["views"][0]["layers"]}
            new_layers={layer["dataset_id"]:layer for layer in fresh["views"][0]["layers"]}
            for ident in incoming.keys() & previous.keys():
                old_layer=old_layers[previous[ident]["dataset_id"]]
                layer=new_layers[incoming[ident]["dataset_id"]]
                layer["style"]=deepcopy(old_layer["style"])
                for mark, old_mark in zip(layer["marks"],old_layer["marks"],strict=True):
                    mark["style"]=deepcopy(old_mark["style"])
            align_replicate_legend(fresh["views"][0]["layers"], now["groups"], binding.get("category_aliases", {}))
        validate_figure_spec(candidate["template_definition"]["figure_spec"])
        pages=affected_pages(session,document["plot_id"]) if attached is None and correction else []
        impact={"selected_plot":document["plot_id"],"changed_groups":changed,"role_columns":roles,
                "physical_selection": {**witness, "rule_id": RULE, "figure_id": document["plot_id"]},
                "referencing_pages":pages if correction else [],"other_figures_modified":False,"saved_pages_modified":False,
                "source_groups_rebound":rebound if correction else [],"source_sha256_before":prior["sha256"],
                "source_sha256_after":now["sha256"],"new_batch_groups":[list(i) for i in incoming] if not correction else []}
        sha=binding["source_sha256"]
        approval=digest([session.project_id,{k:v for k,v in wire.items() if k not in {"mode","plan_id","source_sha256"}},sha,impact])
        if attached is not None:
            return PreparedBatch(candidate, impact, sha, approval)
        if wire["mode"]=="plan":
            return {"status":"ready","saved":False,"impact":impact,"apply_request":{**wire,"mode":"apply","plan_id":approval,"source_sha256":sha}}
        if wire["plan_id"]!=approval or wire["source_sha256"]!=sha:
            raise EngineError("batch_plan_changed","The source or selected scope changed. Review a fresh plan.")
        return {**publish_batch(session,owner,document,wire,candidate,plan_id=approval),"impact":impact}
