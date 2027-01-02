"""MCP over stdio. Stdout belongs exclusively to JSON-RPC."""

from contextlib import redirect_stdout
from copy import copy
from pathlib import Path
import sys

from sciplot_core import __version__
from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from sciplot_core.plot_backends.managed import Renderer
from jsonschema import Draft202012Validator
from .mcp_results import (
    catalog_answer,
    ledger_answer,
    discovery_answer,
    registration_answer,
    preflight_answer,
    answer,
    bounded,
    review_answer,
    recipe_answer,
    focus_answer,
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
    if name in {"table_inspect", "raw_inspect"}:
        properties["sources"] = dict(
            type="array",
            items=STRING,
            minItems=1,
            maxItems=8,
            uniqueItems=True,
            description="Instead of source and its options, list relative files for separate sheet summaries. Never pool readings.",
        )
    schema = dict(type="object", properties=properties or {}, additionalProperties=False)
    if required:
        schema["required"] = list(required)
    return dict(name="sciplot_" + name, description=description, inputSchema=schema)


STRING = dict(type="string")
OBJECT = dict(type="object")
COLUMN = dict(type=["string", "integer"], minimum=0, minLength=1)
ROWS = dict(type="array", items=OBJECT)


def figure_schema():
    """Describe frequent forms. Declaration and binding still decide legal combinations."""
    marks = dict(
        type=["string", "array", "object"],
        description="Local ink: marks=[{type:'line',style:{line_width_pt:1.2}}].",
    )
    view = dict(
        type="object",
        properties=dict(
            id=STRING,
            rule_id=STRING,
            bindings=dict(type="array", items=STRING),
            layers=dict(
                type="array",
                items=dict(type="object", properties=dict(binding_id=STRING, marks=marks)),
            ),
            zoom=OBJECT,
            placement=dict(
                OBJECT,
                description="Inset: parent_view and one of anchor, box [left,top,width,height] fractions, box_mm.",
            ),
        ),
        description="Choose bindings IDs or layers. Put the rule on each view instead of the panel.",
    )
    return dict(
        type="object",
        properties=dict(
            name=STRING,
            rule_id=STRING,
            source=STRING,
            sha256=STRING,
            sheet=STRING,
            table=STRING,
            x=COLUMN,
            y=dict(type=["integer", "string", "array"]),
            z=COLUMN,
            panel_size=dict(STRING, description="Whole panel in mm, e.g. 60x55."),
            series=ROWS,
            marks=marks,
            quantity=STRING,
            unit=STRING,
            replicates=dict(
                OBJECT,
                properties=dict(
                    source=STRING,
                    sheet=STRING,
                    value=COLUMN,
                    sample_id=COLUMN,
                    specimen_id=COLUMN,
                    condition=COLUMN,
                ),
            ),
            summary=OBJECT,
            projection=OBJECT,
            error_definition=dict(enum=["SD", "SEM"]),
            bindings=OBJECT,
            views=dict(type="array", items=view),
        ),
    )


def proposal_tools():
    """One request vocabulary. Only saving a proposal can return a preview."""
    from sciplot_core.plot_grammar.styles import POINT_MARKERS

    fields = dict(
        kind=dict(type="string", enum=list(proposals.PROPOSAL_KINDS)),
        title=STRING,
        agent=STRING,
        note=STRING,
        base_generation=dict(type=["string", "null"]),
        paper_config=dict(
            OBJECT,
            properties=dict(
                tables=OBJECT,
                samples=dict(
                    OBJECT,
                    description="Optional map by sample ID. Omit to inherit. Marker names: "
                    + ", ".join(POINT_MARKERS),
                ),
            ),
            description=(
                "paper is a study directory. paper_config holds only referenced tables, palette (ID or 2–16 #RRGGBB), "
                "conditions light to dark, scale_groups, color_groups. Explicit samples override table styles. "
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
            type="array",
            items=figure_schema(),
            description=(
                "With absolute paper + relative CSV/XLSX, create initializes on success. Preflight is read-only. Auto from 60x55 mm. XY uses source, rule_id, x, y. "
                "Long tables use paper_config.tables={id:{source,layout:'records'}} and table=id. "
                "Bind one y and sample_id per measured series. Use series_role=fit for fits. "
                "Named bindings own columns and identity, views own axes (main first). "
                "Geometry maps per layer. "
                "Use marks[].style.line_width_pt. With mixed roles, panel/view pens default to "
                "matching measurements. Set other pens per series or layer. Check unresolved_units. "
                "Use quantity and replicates={source} with Sample, Value, optional Condition, Specimen "
                "for mean ± sample SD, error_definition=SEM or projection.box=true. Native whisker_definition "
                "is iqr or minmax. External boxes supply endpoints. Rainclouds need external density. "
                "Paired axes take x/y _summary or _replicates with _quantity and _unit. "
                "Clone via clone_from, bindings and overrides."
            ),
        ),
        preference=OBJECT,
        proposal_id=dict(
            type="string",
            description="Pending ID takes precedence. Omit for unique candidate-only panel names. On ambiguity choose a repair (proposal_id or accepted base_generation).",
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
                "Ordered {target,set} edits. For axis:main:y use set={maximum:50} or {limits:[0,50]}. For new data add_binding with id and binding, then add_layer "
                "with target and layer.binding_id or add_view with view.bindings. "
                "For a frozen inset use add_view with view={id,zoom:{view,x,y,callout},placement:{parent_view,box}}. "
                "Box pins give data_box.x/y and view_relative_box.box. Omit placement.anchor for auto."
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
            description="For batch, use import first followed by grid or compose, or give 2–12 ordered create, adjust, revise, replace, remove, rename, grid or compose proposals with kind. A pending batch can append a final create after adjust steps. For revise give revision operations.",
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
        "Submit a clear drawing once for measured review. Set return_preview=true to see it. Pending still awaits human review, even with preview_error. "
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
        "Read focus, notes, pins, locks and drift. Empty context means no selection or notes. Use revision_queue for open annotations, full for the paper.",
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
        ),
        annotations=dict(readOnlyHint=True),
    ),
    dict(
        tool(
            "table_inspect",
            "Read prepared/ or clean relative CSV/XLSX with absolute paper, even before init. Check sheet, units and turns (zero omitted in text). "
            "Test rule_id with x/y by heading or zero-based index. Use x/y/z together for 3D or grids. "
            "Other specialist selectors go in figures[]. Rows are zero-based. group_by defaults to Sample. "
            "Only when binding_ready=true, use binding for study_propose or read-only study_preflight. mapping is output only.",
            dict(
                source=STRING,
                sheet=STRING,
                rule_id=STRING,
                detail=dict(enum=["compact", "full"], default="compact"),
                x=COLUMN,
                y=COLUMN,
                z=COLUMN,
                condition=COLUMN,
                order=dict(type="array", items=STRING),
                conditions=dict(type="array", items=STRING),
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
        "Read topology and styles. Text lists axes and layers in their respective targets order. Pass target or prefix (layer:main:) for edit fields, full for pins and properties. Optional watch={layer:main:A:[{i:0}]}.",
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
        "Filter contracts by domain, query or rule_id. Use archetype for templates. For examples query single_values, connected_means, minmax, external_boxes, color_scale_id or warning_display.",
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
        "Initialize and select a new study at an explicit absolute paper directory. Optional for clean CSV/XLSX.",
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

    template = args.get("archetype")
    domain = args.get("domain")
    query = args.get("query", "")
    # Templates are general-purpose. Never bypass a requested domain or category.
    templates = domain in (None, "general") and "category" not in args
    if template is not None:
        if template in archetypes.NAMES and not templates:
            return dict(rules=[])
        if template in archetypes.NAMES:
            return archetypes.recipe(template)
        # A rule is not necessarily an archetype. Reuse the exact rule lookup.
        args = dict(args, rule_id=template)
    if templates and query and args.keys() <= {"query", "domain"}:
        if name := archetypes.match(query):
            card = archetypes.recipe(name)
            if name == "raincloud" and archetypes.terms(query) & {"violin", "小提琴图"}:
                card["usage"] = (
                    "Related half-density raincloud only. Supply external density and observed points. No automatic violin estimate."
                )
            return card
        if example := archetypes.authoring_example(query):
            return example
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
        if template is not None and requested not in owners:
            raise ValueError(
                "Unknown archetype. List templates with rules_catalog {} or query a rule_id."
            )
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
            keys = [
                q
                for role in "xyz"
                for q in contract.get(role + "_options", [contract.get(role)])
                if isinstance(q, str) and q in data["axes"]
            ]
            if query or "category" in args:
                aliases = [k for k, v in data["rule_aliases"].items() if v == name]
                labels = [data["axes"][k][0] for k in keys]
                key = " ".join([name, summary, *aliases, *labels, str(contract)]).casefold()
                if args.get("category", "").casefold() not in key:
                    continue
                if query and not archetypes.contains(key, query):
                    continue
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
        if query:
            exact = data["rule_aliases"].get(query.casefold(), query.casefold())
            rows.sort(
                key=lambda r: (
                    r["rule_id"] != exact,
                    archetypes.terms(r["rule_id"]) != archetypes.terms(query),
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
    if (
        op in {"table_inspect", "raw_inspect", "preflight", "propose"}
        and selector
        and Path(selector).is_absolute()
    ):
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
    if op in {"table_inspect", "raw_inspect"}:
        from . import raw_inspect

        if args.keys() == {"sources"}:
            return answer(
                raw_inspect.summaries(study, args["sources"], prepared=op == "table_inspect")
            )
        if "source" not in args or "sources" in args:
            raise ValueError(
                "Use one source with optional selectors, or sources alone for summaries."
            )
        if op == "raw_inspect":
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

        return recipe_answer(recipes.public(study, **args))
    if op == "catalog":
        result = rules(args)
        for row in result.get("rules", []):
            example = row["contract"].get("example", {})
            if "paper" in example:
                example["paper_config"] = example.pop("paper")
        return catalog_answer(result)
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
            data["soft_warnings"] = warning_summary(data["soft_warnings"], compact=True, focus=True)
        data["app"] = dict(paper=str(study.root), panel=data["context"]["selected_panel"])
        return answer(data) if args.get("scope") == "full" else focus_answer(data)
    if "paper_config" in args and op not in ("preflight", "propose"):
        args["paper"] = args.pop("paper_config")
    detail = args.pop("detail", "compact") if op == "table_inspect" else None
    return_preview = op == "propose" and args.pop("return_preview", False)
    data = operate(study, {**args, "op": op}, renderer=worker)
    if op in {"preflight", "propose"} and "soft_warnings" in data:
        data["soft_warnings"] = warning_summary(data["soft_warnings"], compact=op == "propose")
    if op == "preflight":
        return preflight_answer(data)
    if op == "propose":
        if server and data.get("initialized"):
            server.activate(study, study.root.name)
        app = dict(paper=str(study.root))
        panels = list(data["panels"])
        sizes = {n: r["after_size"] for n, r in data["panels"].items() if r.get("after_size")}
        repairs = {
            n: r["layout_repair"]
            for n, r in data["panels"].items()
            if r.get("layout_repair", {}).get("margin_trials")
        }
        changes = {name: info["change_kinds"] for name, info in data["panels"].items()}
        data = {
            k: data[k]
            for k in (
                "proposal_id",
                "initialized",
                "direct_sources",
                "direct_source_count",
                "supersedes",
                "revised_panels",
                "resolved_annotations",
                "focus_panel",
                "status",
                "title",
                "layout_ok",
                "projection",
                "edit_targets",
                "edit_target_panel_count",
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
        if repairs:
            data["layout_repair"] = repairs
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
            # A verified local edit already describes its precise changes. Keep
            # the full mapped drawing for new or rebound data and structural edits.
            for name, proof in data["invariance_report"].items():
                if proof.get("preserved", {}).get("data_unchanged") and not proof.get(
                    "unexpected_drift"
                ):
                    data.get("projection", {}).pop(name, None)
            if not data.get("projection"):
                data.pop("projection", None)
        if not return_preview:
            return review_answer(data)
        try:
            show = None
            if len(sizes) > 6 and data.get("revised_panels"):
                changed = [*data["revised_panels"], *data.get("edit_targets", {})]
                show = list(dict.fromkeys(n for n in changed + list(sizes) if n in sizes))[:6]
            info, image = preview_blocks(study, worker, data["proposal_id"], show)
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
        return table_answer(data, full=detail == "full")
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
        "study_propose": dict(
            kind="adjust",
            panel="Fig1a",
            patch={"axis:main:y.limits": [0, 100]},
            return_preview=True,
        ),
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
    from .diagnostics import rejected, safe_text, schema_issues

    errors = Draft202012Validator(spec["inputSchema"]).iter_errors(args)
    issues = list(schema_issues(errors))
    if issues:
        for row in issues:
            row.update(scope="arguments", severity="error", target=name)
        fields = ", ".join(row["path"] for row in issues[:8])
        hint = ""
        if isinstance(args, dict):
            if name == "sciplot_table_inspect":
                from .table_inspect import selector_hint

                hint = (
                    "Use a relative CSV/XLSX with absolute paper or a prepared/ source. "
                    + selector_hint(args.get("rule_id"))
                )
                if "mapping" in args:
                    hint = "mapping is a result field. " + hint
                elif "binding" in args or "figures" in args:
                    hint = "Pass binding as study_preflight arguments. " + hint
            if name in ("sciplot_study_propose", "sciplot_study_preflight"):
                if "binding" in args:
                    hint = "Pass table_inspect.binding contents at the top level with kind, figures and any paper_config."
                elif isinstance(args.get("paper"), dict):
                    hint = "Pass the study path in paper and table or sample definitions in paper_config."
                else:
                    try:
                        body = args.get("request", args)
                        if isinstance(body, dict):
                            proposals.proposal_fields(args.get("kind"), body)
                    except ValueError as exc:
                        hint = str(exc)
        if hint:
            for row in issues:
                if row["field"] in {"binding", "mapping", "paper", "figures", "source"}:
                    row["repair"] = hint
        detail = safe_text(f"{name}: {fields}. {issues[0]['message']} {hint}", 650)
        raise rejected(f"{detail} {schema_example(name)}", issues)
    return args.copy()


def dispatch(path, worker, name, args, server=None, *, explicit=True):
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
    selector = args.get("paper")
    chosen = Path(selector).is_absolute() if selector else bool(path and explicit)
    study = bind_study(path, op, args, server)
    if not chosen and op in {"table_inspect", "raw_inspect", "propose", "preflight"}:
        study = copy(study)
        study.explicit = False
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
        result = dispatch(path or ".", renderer, name, args, explicit=path is not None)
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
        if result.get("issues") and name in {"sciplot_study_preflight", "sciplot_study_propose"}:
            return dict(preflight_answer(result), isError=True)
        return dict(
            answer(result, result["message"] if name == "sciplot_app" else None), isError=True
        )


def reply(path, worker, msg, server=None):
    response = dict(jsonrpc="2.0", id=msg.get("id") if isinstance(msg, dict) else None)

    def error(code, message, **extra):
        return dict(**response, error=dict(code=code, message=message, **extra))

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
            if getattr(exc, "issues", None):
                from sciplot_core.cli.entrypoint import _failure

                return error(-32602, str(exc), data=_failure(exc))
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
                    and (
                        msg.get("params", {}).get("name")
                        in ("sciplot_study_switch", "sciplot_study_init")
                        or response["result"].get("structuredContent", {}).get("initialized")
                    )
                ):
                    # A temporary paper has no global MRU entry. Keep the
                    # selection local to this stdio session instead.
                    data = response["result"]["structuredContent"]
                    selected = (
                        data.get("path")
                        or data.get("app", {}).get("paper")
                        or str(Path(data["project_file"]).parent)
                    )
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
