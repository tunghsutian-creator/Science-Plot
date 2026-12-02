"""Plan a scoped correction or independent new batch of raw mechanical repeats."""
from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.data_mapping.original_tables import source_table_snapshot
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256 as digest
from sciplot_core.plot_document.replicates import RULE
from sciplot_core.plot_document.schema import closed, DIGEST
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.categorical_replicates import resolve_replicates
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.studio_render.categorical_bindings import categorical_table_facts
from sciplot_core.task_categorical_archive import build_archive_request
from sciplot_core.task_semantic_axes import ordinary_axis
from .batch_publish import affected_pages, publish_batch
from .context import repository_scope
from .errors import EngineError
from .project_file_summary import project_file_figure


def _request(wire: dict) -> None:
    string={"type":"string","minLength":1}
    validate_wire(wire, closed({"operation":{"enum":["correct_batch","new_batch"]},"mode":{"enum":["plan","apply"]},
        "source":{**string,"pattern":"^/"},"out":{**string,"pattern":"^/.*\\.sciplot$"},"plan_id":DIGEST,"source_sha256":DIGEST,
        "expected_generation":string,"base_revision":{"type":"integer","minimum":0},"plot_id":string,
        "replace_samples":{"type":"array","items":string,"minItems":1,"uniqueItems":True},
        "table_selection": {"type":"object"}},
        ["operation","mode","source","expected_generation","base_revision","plot_id"]),code="invalid_batch_request")
    correction=wire["operation"]=="correct_batch"
    if (("out" in wire)==correction or ("replace_samples" in wire)!=correction
            or (wire["mode"]=="apply")!=("plan_id" in wire and "source_sha256" in wire)):
        raise EngineError("invalid_batch_request","Specify replace_samples for a correction, or an unused output file for a new batch. Apply only a confirmed plan.")


def _rebind(old: dict, new_path: Path, fields: list, wire: dict, old_row_count: int) -> tuple[dict,dict]:
    before=old["categorical"]
    binding=deepcopy(before)
    sha=file_sha256(new_path)
    selection=deepcopy(wire.get("table_selection",binding["table_selection"]))
    if "table_selection" not in wire and selection["data_end_row"]==old_row_count:
        catalog=source_table_snapshot(new_path,sheets=[selection["sheet"]],expected_sha256=sha)
        if catalog is None or not catalog["tables"]:
            raise EngineError("batch_table_missing","Choose an original table with the required worksheet.")
        selection["data_end_row"]=catalog["tables"][0]["row_count"]
    if before.get("metadata_confirmations"):
        raise EngineError("batch_role_confirmation_required","The first analysis used manually confirmed metadata. Confirm the replacement table separately; do not carry over its old SHA authorization.")
    binding.update(source_sha256=sha,source_namespace=str(new_path),table_selection=selection)
    candidates=categorical_table_facts(new_path,binding)["columns"]
    by_index={c["index"]:c for c in fields}
    def match(index):
        src=by_index[index]
        matches=[c for c in candidates if (c["header"],c["unit"])==(src["header"],src["unit"])]
        if len(matches)!=1:
            raise EngineError("batch_role_unresolved","Bind one exact original quantity, header and unit; no column-position fallback or implicit conversion.",
                              expected={"header":src["header"],"unit":src["unit"]},
                              candidates=[{k:c[k] for k in ("index","header","unit")} for c in candidates])
        return matches[0]["index"]
    roles={"sample":match(before["sample_column"]),"value":match(before["value_columns"][0]["column_index"])}
    binding["sample_column"]=roles["sample"]
    binding["value_columns"][0]["column_index"]=roles["value"]
    if "condition_column" in before:
        roles["condition"]=match(before["condition_column"])
        binding["condition_column"]=roles["condition"]
    return binding,roles


def run_mechanical_batch(path: Path, wire: dict) -> dict:
    _request(wire)
    source=canonical_path(Path(wire["source"]))
    with project_file_figure(path,wire["plot_id"],exact_plot_id=True) as (session,owner,document):
        if session.opened_generation!=wire["expected_generation"] or document["revision"]!=wire["base_revision"]:
            raise EngineError("batch_revision_conflict","Reopen the figure and plan against its current revision and generation.")
        if wire["operation"]=="new_batch" and Path(wire["out"]).exists():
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
            old_rows=old_catalog["tables"][0]["row_count"]
        binding,roles=_rebind(old,source,old_fields,wire,old_rows)
        # Preserve original scientific order regardless of the new physical order.
        binding["category_order"]=list(dict.fromkeys(g["sample"] for g in prior["groups"]))
        if "condition_column" in binding:
            binding["condition_order"]=list(dict.fromkeys(g["condition"] for g in prior["groups"]))
        missing=old["missing_values"]
        candidate=build_archive_request({"request":{"source":str(source)},"task_dir":str(path),
            "categorical_choice":binding,"scientific_presentation":{"missing_values":missing}})
        model=candidate["data_binding"]
        _,now,_=resolve_replicates(model["data_sources"][0],model["provenance"][RULE])
        if len(now["groups"])!=len(prior["groups"]):
            raise EngineError("batch_groups_changed","Every selected original group must be represented.")
        changed=[]
        for a,b in zip(prior["groups"],now["groups"],strict=True):
            if (a["quantity"],a["unit"],a["sample"],a["condition"])!=(b["quantity"],b["unit"],b["sample"],b["condition"]):
                raise EngineError("batch_groups_changed","The measured quantity, unit, sample and condition must match.")
            keys=("n","mean","sample_sd")
            delta=[{"old":x["value"],"new":y["value"],"old_row":x["row_index"],"new_row":y["row_index"]}
                   for x,y in zip(a["observations"],b["observations"]) if x["value"]!=y["value"]]
            if delta or a["n"]!=b["n"] or len(a["excluded"])!=len(b["excluded"]):
                changed.append({"sample":a["sample"],"condition":a["condition"],
                    "before":{k:a[k] for k in keys},"after":{k:b[k] for k in keys},
                    "changed_paired_observations":delta,
                    "removed_observations":a["observations"][b["n"]:], "added_observations":b["observations"][a["n"]:],
                    "excluded_before":a["excluded"],"excluded_after":b["excluded"]})
        if wire["operation"]=="correct_batch":
            allowed=set(wire["replace_samples"])
            if (not allowed<=set(binding["category_order"]) or any(g["sample"] not in allowed for g in changed)):
                raise EngineError("batch_sample_scope_conflict","The replacement table also changes an unapproved sample.",changed_groups=changed)
            if not changed:
                raise EngineError("batch_no_scientific_change","No selected observation changed; no correction was applied.")
        # Start from the saved figure, retain explicit edits, refresh only unedited numeric limits/ticks.
        spec=figure_spec(document)
        fresh=candidate["template_definition"]["figure_spec"]
        old_groups=prior["groups"]
        old_limits, old_ticks, _, _=ordinary_axis("y", {"quantity":old_groups[0]["quantity"]},
            old_groups[0]["unit"],[0., *(g["mean"]+sign*g["sample_sd"] for g in old_groups for sign in (-1,1))])
        for scale,new_scale in zip(spec["scales"],fresh["scales"],strict=True):
            if scale["dimension"]=="y" and scale["domain"]==old_limits:
                scale["domain"]=new_scale["domain"]
        for axis,new_axis in zip(spec["views"][0]["axes"],fresh["views"][0]["axes"],strict=True):
            if axis["side"]=="left" and axis["ticks"]==old_ticks:
                axis["ticks"]=new_axis["ticks"]
        candidate["template_definition"]["figure_spec"]=spec
        pages=affected_pages(session,document["plot_id"])
        impact={"selected_plot":document["plot_id"],"changed_groups":changed,"role_columns":roles,
                "referencing_pages":pages,"other_figures_modified":False,"saved_pages_modified":False}
        sha=binding["source_sha256"]
        approval=digest([session.project_id,{k:v for k,v in wire.items() if k not in {"mode","plan_id","source_sha256"}},sha,impact])
        if wire["mode"]=="plan":
            return {"status":"ready","saved":False,"impact":impact,"apply_request":{**wire,"mode":"apply","plan_id":approval,"source_sha256":sha}}
        if wire["plan_id"]!=approval or wire["source_sha256"]!=sha:
            raise EngineError("batch_plan_changed","The source or selected scope changed. Review a fresh plan.")
        return {**publish_batch(session,owner,document,wire,candidate,plan_id=approval),"impact":impact}
