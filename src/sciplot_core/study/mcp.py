"""MCP over stdio. Stdout belongs exclusively to JSON-RPC."""

from contextlib import redirect_stdout
from pathlib import Path
import sys

from sciplot_core import __version__
from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from sciplot_core.plot_backends.managed import Renderer
from jsonschema import Draft202012Validator
from .mcp_results import (
    ledger_answer,
    discovery_answer,
    registration_answer,
    preflight_answer,
    answer,
    bounded,
    review_answer,
    workbench_answer,
    revision_answer,
    panel_answer,
    table_answer,
    warning_summary,
)
from .invariance import compact
from .milestones import ID as MILESTONE_ID
from .state import read
from . import app_resource, Study, brief, operate, recent, previews, proposals


def tool(name, description, properties=None, required=()):
    if name not in ("rules_catalog", "study_list", "study_discover", "domain_save"):
        properties = dict(properties or {}, paper=STRING)
    if name in {
        "study_brief",
        "rules_catalog",
        "study_list",
        "study_discover",
        "panel_inspect",
        "manuscript_ledger",
        "statistical_summary",
        "study_milestone",
        "panel_recipe",
        "table_inspect",
        "raw_inspect",
        "study_impact",
        "study_preflight",
    }:
        properties = dict(
            properties or {},
            cursor=dict(
                type="string",
                pattern=r"^[0-9a-f]{64}:[0-9]+$",
                description="Reuse query with next_cursor.",
            ),
        )
    schema = dict(type="object", properties=properties or {}, additionalProperties=False)
    if required:
        schema["required"] = list(required)
    return dict(name="sciplot_" + name, description=description, inputSchema=schema)


STRING = dict(type="string")
OBJECT = dict(type="object")
COLUMN = dict(type=["string", "integer"], minimum=0, minLength=1)
ROWS = dict(type="array", items=OBJECT)


def proposal_tools():
    """One request vocabulary. Only saving a proposal can return a preview."""
    fields = dict(
        kind=dict(type="string", enum=list(proposals.PROPOSAL_KINDS)),
        title=STRING,
        agent=STRING,
        note=STRING,
        base_generation=dict(type=["string", "null"]),
        paper_config=dict(
            OBJECT,
            description=(
                "Paper palette (ID or 2–16 #RRGGBB), conditions (light to dark), tables, samples, "
                "scale_groups and color_groups. Explicit samples override table or Sample styles. "
                "Without tables supply marker and color or a palette."
            ),
        ),
        theme=STRING,
        journal=STRING,
        imports=dict(
            type="array",
            minItems=1,
            items=dict(
                type="object",
                properties=dict(
                    source_paper=STRING,
                    generation=STRING,
                    panels=dict(type="object", minProperties=1, additionalProperties=STRING),
                    sample_map=dict(type="object", additionalProperties=STRING),
                ),
                required=["source_paper", "panels"],
                additionalProperties=False,
            ),
            description="Import accepted panels from discovered absolute source_paper directories. Map source panel names to new names and sample_map from old IDs to shared paper IDs. Optionally pin each generation.",
        ),
        harmonize_style=dict(type="boolean", default=True),
        retarget_widths=dict(type="boolean", default=False),
        target_journal=dict(type="string", enum=["house", "nature", "wiley", "acs", "elsevier"]),
        figures=dict(
            ROWS,
            description=(
                "Name each figure. Omit panel_size for automatic house sizing from 60x55 mm (three across). "
                "Set explicit sizes for fixed slots. Curves use rule_id, source, x and y. Composites use "
                "bindings and views (primary id=main, including categorical). For long tables set "
                "paper_config.tables={id:{source,layout:'records'}} at create, then table=id, rule_id, "
                "x and y per figure. Sample sets series, colors and markers. Bind one y per named "
                "series and a measured sample_id even for one point. Labels alone lack identity. "
                "Preserve measured and fitted line styles. Mark fits with series_role=fit. "
                "Geometry uses layer mappings for x/y and style per mark. Cartesian figures or views "
                "take x_direction/y_direction, x_scale/y_scale, x_label/y_label, limits and ticks. "
                "For missing units use x_unit_unreported or y_unit_unreported (alias unit_unreported). "
                "Check unresolved_units. Clone via clone_from, new bindings and overrides. "
                "Mean ± SD and boxes need only quantity and replicates={source} with Sample, Value "
                "and optional Condition, Specimen. Map headers via sample_id, value, condition, "
                "specimen_id. Use error_definition=SEM or projection.box=true as needed. Rainclouds "
                "also need external density. Reserve space above error bars for brackets and legends. "
                "Paired statistics use x_summary/x_replicates and y_summary/y_replicates with "
                "x_quantity/x_unit and y_quantity/y_unit. Bind color and size columns directly. "
                "Bubble area defaults to linear. Optional size_range_pt takes two positive diameters. "
                "A parameter column shares one colorbar. Zoom views inherit style and take only "
                "id, zoom, placement and optional axis_layout."
            ),
        ),
        preference=OBJECT,
        proposal_id=dict(
            type="string",
            description="Edit a pending candidate via adjust, replace, revise, rename, remove or a batch of those steps. Pass this ID only at top level. The successor stays pending.",
        ),
        resolve_pins=dict(
            type="array",
            items=STRING,
            uniqueItems=True,
            description="Retire only these pin IDs, or omit for all reviewed pins on edited panels. Renames retain open pins by default. Removed panels archive all their pins.",
        ),
        panel=STRING,
        prepared=dict(
            OBJECT,
            description="With revise and panel, supply a replacement measurement binding with source and column selectors such as x and y. Retain the existing units, series labels and sample identity.",
        ),
        panels=dict(type="array", items=STRING, minItems=1, uniqueItems=True),
        renames=dict(type="object", additionalProperties=STRING),
        edits=OBJECT,
        patch=OBJECT,
        ops=dict(
            ROWS,
            description=(
                "Ordered adjust operations. Use {target,set} for properties. New data: "
                '{"op":"add_binding","id":"aux","binding":{"source":"prepared/input.csv","x":0,"y":1}} '
                'then {"op":"add_layer","target":"view:main","layer":{"id":"aux","binding_id":"aux"}}. '
                "Rule layers inherit marks or take a single string. Use add_view with view.bindings for a new source. To zoom frozen data use add_view with view={id,zoom:{view,x,y,callout},placement:{parent_view,box}} without add_binding. Box pins supply data_box.x/y and view_relative_box.box. "
                "Use placement.anchor top-right, top-left, bottom-right, bottom-left or auto. Reserve bottom and left margins for tick labels and titles. For categorical insets with explicit "
                "sample labels, omit the generic x title via axis_layout.x.label_visible=false."
            ),
        ),
        grid_target=dict(
            type="string",
            description="For create, existing group ID for the new panels, e.g. a rebuttal group. Omit to use the first group. Replace retains the existing group.",
        ),
        base_grid_hash=STRING,
        group=STRING,
        cells=ROWS,
        tracks=OBJECT,
        grid=ROWS,
        refresh=dict(
            ROWS,
            description=(
                "Named tables only. When an independently reviewed table depends on upstream data "
                "via review_with, propose the upstream refresh first, then after acceptance read "
                "study_brief drift and submit the reviewed dependents with {table,review:true}. "
                "Verify accepted refreshes via study_rebuild status=current."
            ),
        ),
        steps=dict(
            ROWS,
            description="For batch, use import first followed by grid or compose, or give 2–12 ordered create, adjust, revise, replace, remove, rename, grid or compose proposals with kind. For revise give revision operations.",
        ),
        profiles=ROWS,
        request=OBJECT,
    )
    check = tool(
        "study_preflight",
        "Check study_propose without saving. Use measure=true for native clearance and omit return_preview.",
        dict(fields, measure=dict(type="boolean")),
        ["kind"],
    )
    submit = tool(
        "study_propose",
        "Submit once after native preflight is ready. Await human review while pending. "
        "Use figures for create/replace, panels for remove, old-to-new renames for rename, "
        "panel + ops/patch or edits by panel for adjust (panel_inspect targets), panel + prepared "
        "or refresh/profiles/steps for revise. Group via grid (section main/si/rebuttal, R or FigR "
        "prefix for rebuttal). Compose via group and zero-based cells. Use preference={level,scope,set,apply_to}. "
        "Set paper_config.scale_groups or paper_config.color_groups on create or revise.",
        dict(
            fields,
            return_preview=dict(
                type="boolean",
                default=False,
                description="Append a 150 dpi PNG of up to six candidate PDFs, uniformly reduced if needed to fit 1024 px.",
            ),
        ),
        ["kind"],
    )
    return check, submit


TOOLS = [
    tool(
        "study_milestone",
        "List or inspect sealed submissions, or create a permanent read-only snapshot with a new milestone_id. Never replaces one.",
        dict(
            action=dict(enum=["list", "inspect", "create"]),
            milestone_id=dict(type="string", pattern=MILESTONE_ID),
            title=STRING,
            note=STRING,
            base_generation=STRING,
            base_grid_hash=STRING,
        ),
        ["action"],
    ),
    tool(
        "statistical_summary",
        "Read the accepted manuscript statistical report as Markdown with its SHA-256. Includes exact recorded n, exclusions, tests, Methods, legends and pending confirmations. No file writes.",
        dict(expected=STRING, grid_hash=STRING),
    ),
    tool(
        "manuscript_ledger",
        "Read accepted figure numbering, renames, sample identities, quantitative facts, changes since submission and consistency warnings. Use baseline_sample for the control and since_milestone for an exact sealed revision diff, or since_generation.",
        dict(
            baseline_sample=STRING,
            since_milestone=dict(type="string", pattern=MILESTONE_ID),
            since_generation=dict(type="string", pattern="^[0-9a-f]{64}$"),
        ),
    ),
    tool(
        "study_rebuild", "Propose changed prepared measurements; report locks and stale statistics."
    ),
    tool(
        "study_brief",
        "Read focus, notes, pins, locks and drift. Use revision_queue for open annotations in grid order, full for the paper.",
        dict(scope=dict(enum=["focus", "full", "registry", "preferences", "revision_queue"])),
    ),
    tool(
        "study_impact",
        "Trace one dependency through tables, panels, reviews and locks. For review_panels requiring separate verification, refresh the upstream table alone first. Recheck drift after acceptance before submitting reviewed results.",
        dict.fromkeys(("raw_id", "script_id", "table", "sample_id", "panel"), STRING),
    ),
    tool(
        "study_register",
        "Register raw [{id,path,kind,note}] and scripts [{id,path,inputs,outputs}] together. inputs are raw IDs, outputs prepared/ paths. Set paper to the study directory.",
        dict(raw=ROWS, scripts=ROWS),
    ),
    *proposal_tools(),
    dict(
        tool(
            "raw_inspect",
            "Read only. Map raw or unregistered study-relative TXT/CSV/TSV or XLS/XLSX files to encoding, "
            "delimiter and data blocks. Both row bases are explicit. No processing or registration.",
            dict(source=STRING, sheet=STRING),
            ["source"],
        ),
        annotations=dict(readOnlyHint=True),
    ),
    dict(
        tool(
            "table_inspect",
            "Read a prepared/ source. Check sheet, units and turns (zero omitted in text). "
            "Test rule_id with x/y by header or zero-based index, z only for grids. "
            "Specialist selectors belong in figures[]. Rows are zero-based. group_by defaults to Sample. "
            "Only binding_ready=true confirms the binding for study_preflight.",
            dict(
                source=STRING,
                sheet=STRING,
                rule_id=STRING,
                x=COLUMN,
                y=COLUMN,
                z=COLUMN,
                group_by=COLUMN,
                **dict.fromkeys(
                    ("x_quantity", "y_quantity", "x_unit", "y_unit", "x_label", "y_label"), STRING
                ),
                **dict.fromkeys(
                    ("unit_unreported", "x_unit_unreported", "y_unit_unreported"),
                    dict(type="boolean"),
                ),
                **dict.fromkeys(("x_scale", "y_scale"), dict(enum=["linear", "log"])),
                **dict.fromkeys(
                    ("x_direction", "y_direction"), dict(enum=["ascending", "descending"])
                ),
                exotherm=dict(enum=["up", "down"]),
                endotherm=dict(enum=["up", "down"]),
                unit_row=dict(type=["integer", "null"], minimum=1),
                sample_row=dict(type=["integer", "null"], minimum=1),
            ),
            ["source"],
        ),
        annotations=dict(readOnlyHint=True),
    ),
    tool(
        "proposal_preview",
        "Read a pending proposal's candidate PDFs as a 150 dpi print preview. "
        "Select 1–6 panel names in order or omit for the first six. "
        "Check preview.scale for reduction to fit 1024 px.",
        dict(
            proposal_id=dict(type="string", pattern="^[0-9a-f]{32}$"),
            panels=dict(
                type=["array", "null"],
                items=dict(type="string", minLength=1),
                minItems=1,
                maxItems=6,
                uniqueItems=True,
            ),
        ),
        ["proposal_id"],
    ),
    tool(
        "panel_inspect",
        "Read compact topology and styles. For repeated edits across panels use the same primary view ID (main). Supply an exact target or prefix (layer:main:) for edit fields, full for pins and properties. Optional watch such as {layer:main:A:[{i:0}]}.",
        dict(
            panel=STRING,
            watch=OBJECT,
            proposal_id=STRING,
            target=dict(type="string", minLength=1),
            detail=dict(enum=["compact", "full"], default="compact"),
        ),
        ["panel"],
    ),
    tool(
        "panel_recipe",
        "Read the donor's data-free recipe. Use source_paper (recent title or v4 folder) "
        "with panel. Preserve binding slot names. For a different journal set both "
        "overrides.journal and overrides.panel_size on the clone. Inherit other view settings.",
        dict(panel=STRING, source_paper=STRING),
        ["panel"],
    ),
    tool(
        "rules_catalog",
        "List domains and archetypes. Use domain, query or rule_id for contracts, archetype for a visual template (e.g. raincloud, grouped_bars, bubble_4d, tradeoff_cross, parametric_curves, step_area_zoom).",
        dict(query=STRING, category=STRING, rule_id=STRING, domain=STRING, archetype=STRING),
    ),
    tool(
        "domain_save",
        "Save once under a new domain_id. Define only novel quantities (label, dimension, unit). "
        "Reuse canonical IDs for recognized headers, e.g. stress, time, temperature. "
        "Check existing axes via rules_catalog before saving. Rule and quantity IDs cannot be overwritten.",
        dict(domain=OBJECT),
        ["domain"],
    ),
    tool(
        "study_init",
        "Initialize and select a new study at an explicit absolute paper directory. Put input tables in prepared/.",
        dict(title=STRING),
        ["paper"],
    ),
    tool("study_list", "Recent papers."),
    dict(
        tool(
            "study_discover",
            "Inventory accepted panels and sample IDs in local study directories (up to three levels). Use absolute roots and include_recent=false for a scoped search.",
            dict(
                roots=dict(
                    type="array", items=dict(type="string", minLength=1), minItems=1, maxItems=16
                ),
                include_recent=dict(type="boolean", default=True),
            ),
        ),
        annotations=dict(readOnlyHint=True),
    ),
    tool("study_switch", "Select paper by absolute path or recent name.", {}, ["paper"]),
    tool(
        "panel_crop",
        "Crop a panel or proposal. Box [left,top,right,bottom] in 0–1 coordinates.",
        dict(
            panel=STRING,
            proposal_id=STRING,
            box=dict(
                type="array",
                minItems=4,
                maxItems=4,
                items=dict(type="number", minimum=0, maximum=1),
            ),
        ),
        ["panel", "box"],
    ),
]
TOOLS.extend(
    [
        tool("open_workbench", "Open the current paper for interactive review."),
        tool(
            "app",
            "Workbench callbacks.",
            dict(
                action=dict(
                    enum=[
                        "view",
                        "image",
                        "vector",
                        "derivation",
                        "panel_points",
                        "pdf_view",
                        "context",
                        "accept",
                        "reject",
                        "plate",
                        "palette",
                        "rollback",
                    ]
                ),
                panel=STRING,
                target=STRING,
                viewport=dict(
                    type="array",
                    items=dict(type="integer", minimum=0, maximum=65536),
                    minItems=6,
                    maxItems=6,
                ),
                points_offset=dict(type="integer", minimum=0),
                palette=STRING,
                history_id=STRING,
                vector_cursor=dict(type="string", pattern=r"^[0-9a-f]{64}:[0-9]+$"),
                view_cursor=dict(type="string", pattern=r"^[0-9a-f]{64}:[0-9]+$"),
                selected_panel=STRING,
                selected_group=STRING,
                selected_proposal=STRING,
                lock=STRING,
                unlock=STRING,
                group=STRING,
                cells=ROWS,
                tracks=OBJECT,
                edit=OBJECT,
                base_generation=dict(type=["string", "null"]),
                base_grid_hash=STRING,
                proposal_id=STRING,
                review_token=STRING,
                panels=dict(type="array", minItems=1, uniqueItems=True, items=STRING),
                side=dict(enum=["before", "after"]),
                note=STRING,
                reason=STRING,
                restore_missing=dict(type="boolean"),
                base_note=STRING,
                base_pin_text=STRING,
                add_pin=OBJECT,
                update_pin=OBJECT,
                remove_pin=STRING,
            ),
            ["action", "paper"],
        ),
    ]
)
for spec in TOOLS:
    if spec["name"] in ("sciplot_study_brief", "sciplot_study_propose", "sciplot_open_workbench"):
        spec["_meta"] = app_resource.LINK
    if spec["name"] in (
        "sciplot_panel_recipe",
        "sciplot_manuscript_ledger",
        "sciplot_statistical_summary",
        "sciplot_proposal_preview",
        "sciplot_study_preflight",
    ):
        spec["annotations"] = dict(readOnlyHint=True)
    if spec["name"] == "sciplot_app":
        spec["_meta"] = dict(ui=dict(visibility=["app"]))
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def rules(args):
    from sciplot_core.rendering_contract.domains import using

    from sciplot_core.rendering_contract import archetypes

    if "archetype" in args:
        return archetypes.recipe(args["archetype"])
    if args.keys() == {"query"} and (name := archetypes.match(args["query"])):
        return archetypes.recipe(name)
    with using({}, local=True) as data:
        groups = data["domains"]
        if not args:
            return dict(
                domains={k: len(v) for k, v in groups.items()},
                archetypes=list(archetypes.NAMES),
                hint="Use multi_view to compose. condition_colors is for auto conditions only.",
            )
        rows = []
        owners = {rule: name for name, ids in groups.items() for rule in ids}
        owners["multi_view"] = "general"
        requested = data["rule_aliases"].get(args.get("rule_id"), args.get("rule_id"))
        for name, rule in {**data["rules"], "multi_view": data["multi_view"]}.items():
            contract = rule
            domain = owners[name]
            if args.get("domain", domain) != domain or requested not in (None, name):
                continue
            if args.get("rule_id") == "waterfall":
                contract = dict(
                    contract,
                    marks="line",
                    waterfall={},
                    description=data["multi_view"]["waterfall"],
                )
            if name in {"dsc_curve", "dsc_offset_curve"}:
                contract = dict(
                    contract,
                    description="Check domain_window_hint. Declare exotherm up or down (Exo 放热方向) from instrument evidence.",
                )
            if requested == name and (example := archetypes.rule_example(name)):
                contract = dict(contract, **example)
            category = contract.get("marks", "line")
            summary = f"{category} · {contract.get('x', 'x')} / {contract.get('y', name)}"
            key = " ".join(
                [name, summary, contract.get("keywords", ""), contract.get("description", "")]
            ).lower()
            if any(args.get(field, "").lower() not in key for field in ("category", "query")):
                continue
            keys = [
                q
                for role in "xyz"
                for q in contract.get(role + "_options", [contract.get(role)])
                if isinstance(q, str) and q in data["axes"]
            ]
            rows.append(
                dict(
                    rule_id=name,
                    domain=domain,
                    summary=summary,
                    contract=contract,
                    axes={k: data["axes"][k] for k in keys},
                    dimensions={k: data["definitions"][k]["dimension"] for k in keys},
                )
            )
        return dict(rules=rows, condition_colors_usage=data["condition_colors_usage"])


def focus(study, scope):
    if scope in {"preferences", "revision_queue"}:
        return operate(study, dict(op="brief", scope=scope))
    if scope == "registry":
        with study.locked():
            state = read(study.state)
            return {k: state[k] for k in ("raw_files", "scripts")}
    if scope == "focus":
        return brief(study, focus=True)
    view = brief(study, sidebar=True)
    view["preflight_errors"] = view["preflight"]["contract"]
    return {k: v for k, v in view.items() if k not in ("lineage", "reviews", "history")}


def crop(study, worker, args):
    from io import BytesIO
    from PIL import Image
    import base64

    name = args["panel"]
    if "proposal_id" in args:
        raw = proposals.artifact(study, proposals.load(study, args["proposal_id"]), name, "after")
    else:
        raw = previews.preview(study, worker, name)
    with Image.open(BytesIO(raw)) as img:
        x, y, right, bottom = [
            round(n * size) for n, size in zip(args["box"], img.size * 2, strict=True)
        ]
        if right <= x or bottom <= y:
            raise ValueError("Crop must have positive area.")
        tile = img.crop((x, y, right, bottom))
        tile.thumbnail((768, 768))
        out = BytesIO()
        tile.save(out, "PNG")
    return dict(
        content=[
            dict(type="image", mimeType="image/png", data=base64.b64encode(out.getvalue()).decode())
        ]
    )


def bind_study(path, op, args, server):
    if op in ("catalog", "list", "save", "discover"):
        return None
    selector = args.pop("paper", None)
    if selector is not None and not selector.strip():
        raise ValueError("Supply a nonempty paper selector.")
    if op == "init":
        if not Path(selector).is_absolute():
            raise ValueError("Supply the absolute directory for the new study.")
        return Study(selector)
    if op == "recipe" and "source_paper" in args:
        return None
    if (
        op
        in ("table_inspect", "raw_inspect", "recipe", "ledger", "summary", "preview", "preflight")
        or op == "milestone"
        and args["action"] != "create"
    ) and (selector or not (server or path)):
        return Study(recent.read_only_path(selector))
    if selector:
        return Study(recent.resolve(selector))
    if server:
        return server.bound()
    return Study(path) if path else recent.bound()


def preview_blocks(study, worker, proposal_id, panels=None):
    from base64 import b64encode

    raw, info = proposals.preview(study, proposal_id, panels, renderer=worker)
    return info, dict(type="image", mimeType="image/png", data=b64encode(raw).decode("ascii"))


def invoke(study, worker, op, args, server):
    if op == "discover":
        from .consolidate import discover

        return discovery_answer(discover(**args))
    if op == "raw_inspect":
        from . import raw_inspect

        return answer(raw_inspect.inspect(study, **args))
    if op == "summary":
        from .statistical_report import summary

        data = summary(study, **args)
        # Keep the complete Markdown in the structured result. Text-only clients
        # get the audit, digest and open items without duplicating the manuscript.
        body = data["markdown"]
        audit = body.split("\n## 2.", 1)[0]
        pending = body.rsplit("\n### ", 1)[-1]
        return answer(data, f"{audit}\nSHA-256 {data['sha256']}\n\n### {pending}")
    if op == "ledger":
        from .manuscript_ledger import ledger

        return ledger_answer(ledger(study, **args))
    if op == "recipe":
        from . import recipes

        return answer(recipes.public(study, **args))
    if op == "catalog":
        result = rules(args)
        for row in result.get("rules", []):
            example = row["contract"].get("example", {})
            if "paper" in example:
                example["paper_config"] = example.pop("paper")
        return answer(result)
    if op == "save":
        from sciplot_core.rendering_contract import domains

        return answer(domains.save(args["domain"]))
    if op == "list":
        return answer(dict(papers=recent.papers()))
    if op == "init":
        if study.state.exists() or study.file.exists():
            raise ValueError("Study already exists. Use sciplot_study_switch.")
        result = study.init(args.get("title"))
        if server:
            server.activate(study, result["title"])
        return answer(result)
    if op == "switch":
        if server:
            _, title = server.switch(str(study.root))
        else:
            state, _, doc, _ = study.snapshot()
            proposals.validate_grid(state["grid"], doc)
            title = state["title"]
            recent.papers(study, title)
        return answer(dict(title=title, path=str(study.root)))
    if op == "crop":
        return crop(study, worker, args)
    if op == "preview":
        info, image = preview_blocks(study, worker, **args)
        result = answer(dict(proposal_id=args["proposal_id"], preview=info))
        result["content"].append(image)
        return result
    if op == "app":
        return answer(app_resource.action(study, worker, args), "")
    if op == "workbench":
        data = app_resource.view(study)
        data["app"] = dict(paper=str(study.root))
        from .daemon import wake

        wake(study, data, explicit=True)
        return workbench_answer(data)
    if op == "brief":
        data = focus(study, args.get("scope", "focus"))
        if "revision_queue" in data:
            return revision_answer(data)
        if "context" not in data:
            return answer(data)
        if args.get("scope") != "full":
            data.pop("project_file")
            data["soft_warnings"] = warning_summary(data["soft_warnings"])
        data["app"] = dict(paper=str(study.root), panel=data["context"]["selected_panel"])
        return review_answer(data)
    if "paper_config" in args:
        args["paper"] = args.pop("paper_config")
    return_preview = op == "propose" and args.pop("return_preview", False)
    data = operate(study, {**args, "op": op}, renderer=worker)
    if op in {"preflight", "propose"} and "soft_warnings" in data:
        data["soft_warnings"] = warning_summary(data["soft_warnings"])
    if op == "preflight":
        return preflight_answer(data)
    if op == "propose":
        app = dict(
            paper=str(study.root),
            proposal_id=data["proposal_id"],
            panel=data.get("focus_panel") or next(iter(data["panels"]), None),
        )
        panels = list(data["panels"])
        sizes = {n: r["after_size"] for n, r in data["panels"].items() if r.get("after_size")}
        changes = {name: info["change_kinds"] for name, info in data["panels"].items()}
        data = {
            k: data[k]
            for k in (
                "proposal_id",
                "supersedes",
                "resolved_annotations",
                "focus_panel",
                "status",
                "title",
                "layout_ok",
                "unresolved_units",
                "display_gaps",
                "unlinked_tables",
                "check_inherited_note",
                "quality_notes",
                "layout_issues",
                "soft_warnings",
                "review_panels",
                "preference",
                "retarget",
                "import_summary",
                "steps",
                "invariance_report",
                "renames",
                "warnings",
            )
            if k in data and (k != "warnings" or data[k])
        }
        data["panels"] = panels
        if sizes:
            data["size_mm"] = sizes
        if ["linked_scale_sync"] in changes.values():
            data["change_kinds"] = changes
        from .daemon import wake

        data["app"] = app
        wake(study, data)
        if "invariance_report" in data:
            data["invariance_report"] = {
                n: compact(proof) for n, proof in data["invariance_report"].items()
            }
        if not return_preview:
            return review_answer(data)
        try:
            info, image = preview_blocks(study, worker, data["proposal_id"])
        except (ValueError, OSError, KeyError) as exc:
            # The proposal already exists. Never ask the caller to submit it twice.
            data["preview_error"] = str(exc)
            return review_answer(data)
        data["preview"] = info
        result = review_answer(data)
        result["content"].append(image)
        return result
    if op == "register":
        return registration_answer(data)
    if op == "inspect":
        return panel_answer(data)
    if op == "table_inspect":
        return table_answer(data)
    return answer(data)


def schema_example(name):
    """One valid input per tool. Never guess a scientific value for a failed request."""
    import json

    samples = {
        "study_init": dict(paper="/absolute/path/to/study", title="Study"),
        "study_switch": dict(paper="/absolute/path/to/study"),
        "study_brief": dict(scope="focus"),
        "study_milestone": dict(action="list"),
        "study_impact": dict(panel="Fig1a"),
        "study_register": dict(
            raw=[dict(id="a", path="raw/a.csv")],
            scripts=[
                dict(id="p", path="scripts/prepare.py", inputs=["a"], outputs=["prepared/data.csv"])
            ],
        ),
        "study_preflight": dict(kind="adjust", panel="Fig1a", patch={"view:main.legend": True}),
        "study_propose": dict(kind="adjust", panel="Fig1a", patch={"axis:main:y.limits": [0, 100]}),
        "panel_inspect": dict(panel="Fig1a", target="view:main", detail="compact"),
        "panel_recipe": dict(panel="Fig1a"),
        "proposal_preview": dict(proposal_id="0" * 32, panels=["Fig1a"]),
        "panel_crop": dict(panel="Fig1a", box=[0, 0, 0.5, 0.5]),
        "raw_inspect": dict(source="raw/export.csv"),
        "table_inspect": dict(source="prepared/data.csv"),
        "manuscript_ledger": dict(baseline_sample="Control"),
        "rules_catalog": dict(rule_id="ordinary_xy"),
        "domain_save": dict(
            domain=dict(
                domain_id="lab",
                quantities=dict(elapsed=dict(label="Elapsed", dimension="time", unit="ms")),
                rules=dict(lab_signal=dict(x="elapsed", y="stress", marks="line")),
            )
        ),
        "app": dict(paper="/absolute/path/to/study", action="view"),
    }
    return "Example " + json.dumps(
        samples.get(name.removeprefix("sciplot_"), {}), separators=(",", ":")
    )


def validated(name, args):
    spec = next((t for t in TOOLS if t["name"] == name), None)
    if not spec:
        raise ValueError("Unknown tool.")
    error = next(Draft202012Validator(spec["inputSchema"]).iter_errors(args), None)
    if error:
        if name == "sciplot_table_inspect" and isinstance(args, dict):
            from .table_inspect import selector_hint

            hint = selector_hint(args.get("rule_id"))
            detail = error.message
            if "mapping" in args:
                detail = "mapping is a result field."
            elif "binding" in args or "figures" in args:
                detail = (
                    "Pass binding as study_preflight arguments. Put source at the top level here."
                )
            raise ValueError(
                f"{name} requires source under prepared/. {detail} {hint} {schema_example(name)}"
            )
        if (
            name in ("sciplot_study_propose", "sciplot_study_preflight")
            and isinstance(args, dict)
            and "binding" in args
        ):
            raise ValueError(
                "Pass table_inspect.binding contents at the top level with kind, figures and any paper_config."
            )
        if name == "sciplot_study_propose" and isinstance(args, dict):
            try:
                proposals.proposal_fields(args.get("kind"), args.get("request", args))
            except ValueError as exc:
                raise ValueError(f"{name}: {error.message} {exc} {schema_example(name)}") from exc
            if isinstance(args.get("paper"), dict):
                raise ValueError(
                    "Pass the study path in paper and table or sample definitions in paper_config."
                )
        field = ".".join(map(str, error.absolute_path)) or "arguments"
        if error.validator == "required":
            field = next(k for k in error.validator_value if k not in error.instance)
        raise ValueError(f"{name}.{field}: {error.message} {schema_example(name)}")
    return args.copy()


def dispatch(path, worker, name, args, server=None):
    """Share selection, pagination and rendering without flattening Study exceptions."""
    cursor = args.pop("cursor", None)
    op = (
        name.removeprefix("sciplot_")
        if name in ("sciplot_table_inspect", "sciplot_raw_inspect")
        else name.split("_")[-1]
    )
    action = args["action"] if op == "app" else op
    if "view_cursor" in args:
        if action not in ("view", "pdf_view", "derivation"):
            raise ValueError("Only a view can be resumed.")
        cursor = args.pop("view_cursor")
    if op == "milestone" and args["action"] == "create" and cursor is not None:
        raise ValueError("Only milestone list and inspect support a cursor.")
    study = bind_study(path, op, args, server)
    result = invoke(study, worker, op, args, server)
    if op == "milestone" and args["action"] == "create":
        action = "create_milestone"
    return bounded(result, action, cursor, paper=str(study.root) if study else None)


def json_request(path, renderer, op, fields):
    from sciplot_core.current.publication import worker

    name = "sciplot_" + op
    args = validated(name, fields)
    if op == "app" and args["action"] not in {
        "view",
        "image",
        "vector",
        "pdf_view",
        "panel_points",
        "derivation",
    }:
        raise ValueError("Use the interactive workbench for App changes.")
    if op in ("app", "panel_crop"):
        with worker(renderer) as engine:
            result = dispatch(path, engine, name, args)
    else:
        result = dispatch(path, renderer, name, args)
    data = result.get("structuredContent", {})
    for block in result["content"]:
        if block["type"] == "image":
            data = dict(data, image=block)
    return data


def call(path, worker, params, server=None):
    from sciplot_core.cli.entrypoint import _failure

    name = params.get("name")
    args = validated(name, params.get("arguments", {}))
    try:
        return dispatch(path, worker, name, args, server)
    except Exception as exc:
        result = _failure(exc)
        return dict(
            answer(result, result["message"] if name == "sciplot_app" else None), isError=True
        )


def reply(path, worker, msg, server=None):
    response = dict(jsonrpc="2.0", id=msg.get("id") if isinstance(msg, dict) else None)

    def error(code, message):
        return dict(**response, error=dict(code=code, message=message))

    if (
        not isinstance(msg, dict)
        or msg.get("jsonrpc") != "2.0"
        or not isinstance(msg.get("method"), str)
    ):
        return error(-32600, "Invalid request")
    if "id" not in msg:
        return None
    method, params = msg["method"], msg.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Invalid params")
    if method == "initialize":
        version = params.get("protocolVersion")
        result = dict(
            protocolVersion=version if version in VERSIONS else VERSIONS[0],
            serverInfo=dict(name="sciplot", version=__version__),
            capabilities=dict(tools={}, resources={}),
        )
    elif method == "ping":
        result = {}
    elif method == "resources/list":
        result = dict(resources=[app_resource.RESOURCE])
    elif method == "resources/read":
        if params.get("uri") != app_resource.URI:
            return error(-32002, "Unknown resource")
        result = dict(contents=[app_resource.resource()])
    elif method == "tools/list":
        result = dict(tools=TOOLS)
    elif method == "tools/call":
        try:
            result = call(path, worker, params, server)
        except (TypeError, ValueError) as exc:
            return error(-32602, str(exc))
    else:
        return error(-32601, "Method not found")
    return dict(**response, result=result)


def serve(path=None):
    source, out = sys.stdin.buffer, sys.stdout.buffer
    with redirect_stdout(sys.stderr), Renderer() as worker:
        while line := source.readline():
            if not line.strip():
                continue
            header = line.lower().startswith(b"content-length:")
            try:
                if header:
                    size = int(line.split(b":", 1)[1])
                    if size < 0:
                        raise ValueError("Invalid length.")
                    while source.readline().strip():
                        pass
                    line = source.read(size)
                msg = decode_json(line)
                response = reply(path, worker, msg)
                if (
                    response
                    and not response.get("result", {}).get("isError", True)
                    and msg.get("params", {}).get("name")
                    in ("sciplot_study_switch", "sciplot_study_init")
                ):
                    # A temporary paper has no global MRU entry. Keep the
                    # selection local to this stdio session instead.
                    data = response["result"]["structuredContent"]
                    selected = data.get("path") or str(Path(data["project_file"]).parent)
                    path = None if recent.tracked(selected) else selected
            except ValueError:
                response = dict(
                    jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error")
                )
            if response is not None:
                raw = encode_json_line(response)
                if header:
                    raw = raw.rstrip()
                    out.write(f"Content-Length: {len(raw)}\r\n\r\n".encode())
                out.write(raw)
                out.flush()
    return 0
