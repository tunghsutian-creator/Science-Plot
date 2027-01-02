"""Bound complete MCP responses by wire size, never by a character offset."""

from hashlib import sha256
import json

from sciplot_core.foundation.strict_json import encode_json_line

BUDGET = 2**20 - 512
COLOR_ADVICE = {
    "cvd_indistinguishable_series": "CVD advisory",
    "grayscale_indistinguishable_series": "Gray advisory",
    "off_palette_color": "Palette advisory",
}


def answer(data, text=None):
    if text is None:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return dict(content=[dict(type="text", text=text)], structuredContent=data, isError=False)


def entries(value, path=()):
    """Split oversized containers at field or record boundaries."""
    entry = dict(path=path, value=value)
    if len(encode_json_line(entry)) < BUDGET // 5:
        yield entry
    elif isinstance(value, (list, dict)):
        rows = enumerate(value) if isinstance(value, list) else value.items()
        for k, child in rows:
            yield from entries(child, (*path, k))
    elif isinstance(value, str):
        # Only an individual oversized string needs chunk offsets.
        size = BUDGET // 32
        for start in range(0, len(value), size):
            yield dict(path=path, offset=start, value=value[start : start + size])
    else:
        yield entry


def page_start(cursor, version):
    if not cursor:
        return 0
    token, offset = cursor.split(":")
    if token != version:
        raise ValueError("Result changed. Restart without cursor.")
    return int(offset)


def view_page(result, cursor):
    raw = encode_json_line(result["structuredContent"])
    if not cursor and len(raw) + 128 < BUDGET:
        return result
    version = sha256(raw).hexdigest()
    start = page_start(cursor, version)
    text = raw.decode()
    if start >= len(text):
        raise ValueError("Invalid cursor.")
    end = start + (BUDGET - 512) // 4
    page = dict(fragment=text[start:end])
    if end < len(text):
        page["next_cursor"] = f"{version}:{end}"
    return answer(page, "")


def workbench_fields(data):
    keys = ("workbench_url", "workbench_opened", "workbench_error", "first_review_guide")
    return {k: data[k] for k in keys if k in data}


def workbench_answer(data):
    fields = workbench_fields(data)
    return (
        summarized(data, dict(title=data["title"], **fields))
        if fields
        else answer(data, data["title"])
    )


def bounded(result, op, cursor, *, paper):
    if op in ("view", "pdf_view", "derivation"):
        return view_page(result, cursor)
    encoded = encode_json_line(result)
    if not cursor and len(encoded) < BUDGET:
        return result
    if op == "crop":
        raise ValueError("Choose a smaller crop to fit the 1 MiB image limit.")
    data = result["structuredContent"]
    if op == "workbench":
        # The embedded App will fetch its state via the paper-bound view tool.
        fields = workbench_fields(data)
        return summarized(dict(app=data["app"], **fields), fields)
    if op in (
        "register",
        "rebuild",
        "propose",
        "init",
        "switch",
        "accept",
        "reject",
        "plate",
        "palette",
        "rollback",
        "context",
    ):
        # Never request a second mutation to fetch the rest of a receipt.
        scope = "registry" if op == "register" else "full"
        summary = {
            k: data[k] for k in ("proposal_id", "status", "app", "locked_panels") if k in data
        }
        summary.update(
            read=dict(tool="sciplot_study_brief", scope=scope, paper=paper), completed=True
        )
        if op == "accept":
            summary.update(
                {
                    k: data[k]
                    for k in ("generation", "remaining_proposal_id", "reviewed_generation")
                    if k in data
                }
            )
            for key in ("accepted_panels", "remaining_panels"):
                if key in data:
                    summary[key + "_count"] = len(data[key])
        if op == "register":
            summary.update(registered={k: len(data[k]) for k in ("raw_files", "scripts")})
        if op == "propose":
            # The oversized receipt has no panels list for the App to fall back on.
            if data.get("panels") and not data.get("focus_panel"):
                summary["focus_panel"] = next(iter(data["panels"]))
            summary.update(workbench_fields(data))
            summary.update(
                {
                    k: data[k]
                    for k in (
                        "preview",
                        "preview_error",
                        "supersedes",
                        "revised_panels",
                        "focus_panel",
                        "resolved_annotations",
                    )
                    if k in data
                }
            )

        # Keep the requested proof when abbreviating a long receipt. Count it on the wire.
        def receipt():
            reply = answer(summary)
            if "preview" in summary:
                reply["content"].extend(result["content"][1:])
            return reply

        reply = receipt()
        if len(encode_json_line(reply)) >= BUDGET:
            summary.pop("locked_panels", None)
            reply = receipt()
            if "preview" in summary and len(encode_json_line(reply)) >= BUDGET:
                summary.pop("preview")
                summary["preview_error"] = "Use sciplot_proposal_preview with fewer panels."
                return answer(summary)
        return reply
    if op == "create_milestone":
        return answer(
            dict(
                milestone_id=data["milestone_id"],
                generation=data["generation"],
                completed=True,
                read=dict(
                    tool="sciplot_study_milestone",
                    action="inspect",
                    paper=paper,
                    milestone_id=data["milestone_id"],
                ),
            )
        )
    if op not in (
        "milestone",
        "catalog",
        "list",
        "recipe",
        "ledger",
        "summary",
        "inspect",
        "preflight",
        "table_inspect",
        "raw_inspect",
        "discover",
        "impact",
        "brief",
    ):
        raise ValueError("Response exceeds 1 MiB. Request a smaller selection.")
    version = sha256(encoded).hexdigest()
    start = page_start(cursor, version)
    rows = list(entries(data))
    if not (0 <= start < len(rows)):
        raise ValueError("Invalid cursor.")
    page = dict(total=len(rows), start=start, entries=[])
    if "app" in data:
        page["app"] = data["app"]
    size = 0
    for row in rows[start:]:
        size += len(encode_json_line(row))
        if size > BUDGET // 4 and page["entries"]:
            break
        page["entries"].append(row)
    end = start + len(page["entries"])
    if end < len(rows):
        page["next_cursor"] = f"{version}:{end}"
    reply = answer(page)
    if len(encode_json_line(reply)) >= BUDGET:
        raise ValueError("Individual field path exceeds response budget.")
    return reply


def warning_summary(by_panel, *, compact=False, focus=False):
    """Project print advice for the agent without editing the full receipt."""
    out = {}
    advised = set()

    def color_hint(row):
        # Keep each distinct suggestion once per response, and every measured pair.
        code = row["code"]
        if (focus and "vision_modes" in row) or code in advised:
            return {k: v for k, v in row.items() if k not in {"message", "suggestion"}}
        if not advised:
            note = "Review only. No need to resubmit a pending proposal."
            row = dict(row, message=note + (" " + row["message"] if row.get("message") else ""))
        advised.add(code)
        return row

    for panel, rows in by_panel.items():
        groups = {}
        hints = []
        for row in rows:
            code = row["code"]
            if code in {"nonstandard_canvas", "small_type_ratio", "polygon_fill_opacity"}:
                continue
            if code != "off_palette_color":
                hints.append(color_hint(row) if code in COLOR_ADVICE else row)
                continue
            layers, colors = groups.setdefault(row["palette_id"], (set(), {}))
            layers.add(row["layer_id"])
            colors.setdefault(row["mark_id"], {}).update(
                dict.fromkeys(row["channels"], row["color"])
            )
        for key, (layers, colors) in groups.items():
            if compact and len(colors) > 1:
                hints.append(
                    dict(
                        code="off_palette_color",
                        palette_id=key,
                        mark_count=len(colors),
                        message="Review only. For colors use panel_inspect detail=full.",
                    )
                )
                continue
            palette = dict(
                code="off_palette_color",
                palette_id=key,
                marks=colors,
                message="Consider inherited colors or paper_config.palette.",
            )
            # Keep the direct target for one-layer edits. A multi-layer palette
            # already names every target in its mark IDs, unless imported IDs
            # follow a different convention.
            if len(layers) == 1 or {mark.rsplit(":", 2)[0] for mark in colors} != layers:
                palette["layers"] = sorted(layers)
            hints.append(color_hint(palette))
        if hints:
            out[panel] = hints
    return out


def summarized(data, body):
    """Keep text-only clients actionable without mirroring the structured payload."""
    return answer(
        data, json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    )


def discovery_answer(data):
    """List importable panels without mirroring plot IDs and the full sample registry."""
    studies = [
        dict(
            study_path=row["study_path"],
            title=row["title"],
            generation=row["generation"],
            samples=list(row["samples"]),
            panels={p["name"]: p["rule_id"] for p in row["panels"]},
        )
        for row in data["studies"]
    ]
    return summarized(data, dict(studies=studies))


def registration_answer(data):
    """Acknowledge the registered paths. Every digest stays in the structured receipt."""
    paths = {
        name: {k: v["path"] for k, v in data[name].items()}
        for name in ("raw_files", "scripts")
        if name in data
    }
    if data.get("unresolved_units"):
        paths["unresolved_units"] = data["unresolved_units"]
    return summarized(data, paths)


def catalog_answer(data):
    """A reusable declaration in text, the complete runnable fixture in structuredContent."""
    if "csv" in data and "example" in data:
        return summarized(data, {k: v for k, v in data.items() if k != "csv"})
    rules = data.get("rules", [])
    if len(rules) == 1 and "csv" in (contract := rules[0]["contract"]) and "example" in contract:
        return summarized(
            data,
            dict(
                rules=[
                    dict(
                        rule_id=rules[0]["rule_id"],
                        contract={
                            k: contract[k] for k in ("description", "example") if k in contract
                        },
                    )
                ]
            ),
        )
    return answer(data)


def short_projection(views):
    """Emphasise the actual marks and statistical choices. Exact axes stay in the receipt."""
    return {
        name: {
            k: v
            for k, v in view.items()
            if k != "axes"
            and not (
                k in ("conditions", "samples") and v == view.get("legend") and isinstance(v, list)
            )
        }
        for name, view in views.items()
    }


def preflight_answer(data):
    """One correction per distinct cause, retaining every original issue on the wire."""
    capacity = data.get("capacity", {})
    if not capacity.get("asset_bytes") and capacity.get("remaining_bytes", 0) >= 0:
        data = {k: v for k, v in data.items() if k != "capacity"}
    body = without_empty(data, "issues", "measured")
    if panels := data.get("panels"):
        body["panels"] = {}
        for name, panel in panels.items():
            brief = body["panels"][name] = dict(panel)
            brief.pop("binding_rows", None)
            if panel.get("status") == data["status"]:
                brief.pop("status", None)
            if "projection" in panel:
                brief["projection"] = short_projection(panel["projection"])
        if not any(body["panels"].values()):
            body.pop("panels")
    if not data["issues"]:
        return summarized(data, body)
    grouped = {}
    for row in data["issues"]:
        item = {
            k: v
            for k, v in row.items()
            if v is not None and k not in ("binding", "severity", "scope")
        }
        if item.get("repair") == item.get("message"):
            item.pop("repair", None)
        elif "binding_example" in item:
            item.pop("message", None)
        if item.get("target") == item.get("panel_id"):
            item.pop("target", None)
        if item.get("path", "").endswith("." + item.get("field", "")) and item.get("constraint"):
            item.pop("field", None)
        if isinstance(item.get("expected"), dict):
            for key in ("allowed", "constraint", "missing", "unsupported"):
                item.pop(key, None)
        if "suggestion" in item and item["suggestion"] == item.get("message"):
            item.pop("suggestion")
        if data.get("message") and item.get("message") == data["message"]:
            # A submission error already states the primary cause at the top.
            item.pop("message")
        if "semantic_id" in item and item["semantic_id"] == item.get("target"):
            item.pop("semantic_id")
            item.pop("field", None)
        key = json.dumps(item, sort_keys=True, ensure_ascii=False)
        group = grouped.setdefault(key, item)
        if "binding" in row:
            group.setdefault("bindings", []).append(row["binding"])
    return summarized(data, dict(body, issues=list(grouped.values())))


def without_empty(data, *keys):
    """Elide only named placeholders. False, zero and unlisted fields are facts."""
    return {k: v for k, v in data.items() if k not in keys or v not in (None, [], {})}


def recipe_answer(data):
    """Clones inherit the donor's layout. Describe the slots to rebind, not its drawing tree."""
    body = {
        k: v
        for k, v in data.items()
        if k not in {"journal_profile", "views", "guides", "grid"} and v not in (None, [], {})
    }
    body["views"] = [
        {
            k: v
            for k, v in view.items()
            if k
            in {
                "id",
                "rule_id",
                "bindings",
                "projection",
                "connect",
                "zoom_of",
                "waterfall",
                "axis_break",
                "orientation",
                "clip_to_limits",
                "annotation_types",
                "media",
            }
        }
        for view in data["views"]
    ]
    return summarized(data, body)


def compact_coordinates(values):
    """Use exact JSON integers for whole layout coordinates within the safe range."""
    return [int(v) if type(v) is float and v.is_integer() and abs(v) < 2**53 else v for v in values]


def panel_answer(data):
    # A full inspection is already scoped by target/prefix in inspection.py.
    # Text-only clients need the same pins, styles and evidence as rich clients.
    if "properties" in data:
        return answer(data)
    if "size_mm" in data:
        data = dict(data, size_mm=compact_coordinates(data["size_mm"]))
    if "axes" in data:
        data = dict(
            data,
            axes={
                name: dict(axis, domain=compact_coordinates(axis["domain"]))
                for name, axis in data["axes"].items()
            },
        )
    body = {
        k: data[k]
        for k in (
            "panel",
            "proposal_id",
            "size_mm",
            "targets",
            "watch",
            "config",
            "configs",
            "quality_notes",
        )
        if data.get(k)
    }
    if "layers" in data:
        layers = {k: [v["label"], v["sample_id"], *v["marks"]] for k, v in data["layers"].items()}
        axes = {k: [v["label"], v["scale"], *v["domain"]] for k, v in data["axes"].items()}
        # Text clients also address marks by ID, including partial inspections.
        body.update(axes=axes, layers=layers)
        if hidden := [k for k, v in data["layers"].items() if v.get("visible") is False]:
            body["hidden_layers"] = hidden
        if reverse := [k for k, v in data["axes"].items() if v.get("direction") == "descending"]:
            body["descending_axes"] = reverse
    return summarized(without_empty(data, "watch", "decorations", "guides"), body)


def table_answer(data, *, full=False):
    if full:
        return answer(data)
    data = without_empty(data, "sheet", "sheet_rows", "sheets", "sample_row")
    body = {
        k: data[k]
        for k in (
            "sheets",
            "sheet_rows",
            "sheet_summaries",
            "sheets_truncated",
            "next_sheet",
            "sheet",
            "selection_required",
            "applicable_rules",
            "missing_roles",
            "unresolved_units",
            "binding_hint",
            "binding_example",
            "row_count",
            "diagnostics",
            "mapping",
            "warnings",
            "domain_window_hint",
            "instrument_status",
            "advice",
            "exotherm",
            "grouped_by",
            "row_counts",
        )
        if data.get(k)
    }
    if "sheet_summaries" in body:
        body.update(source=data["source"], sha256=data["sha256"])
    if "diagnostics" in body:
        # Preserve the full typed record. In text, do not repeat identical
        # instructions or null panel metadata for a standalone table.
        body["diagnostics"] = [
            {
                k: v
                for k, v in row.items()
                if v is not None
                and not (k == "repair" and v == row.get("message"))
                and not (k in {"target", "scope"} and v == "paper")
            }
            for row in body["diagnostics"]
        ]
    if data.get("binding_ready"):
        body.pop("binding_example", None)
        body.pop("mapping", None)
        body.pop("sheet", None)
        body.update(binding_ready=True, binding=data["binding"])
    elif "mapping" in body or "binding_example" in body:
        body["binding_ready"] = False
    if "columns" in data:
        from sciplot_core.rendering_contract.quantities import header

        body["columns"] = [
            {
                k: c[k]
                for k in (
                    "index",
                    "raw_header",
                    "kind",
                    "range",
                    "monotonicity",
                    "canonical_unit",
                    "unit_candidates",
                    "all_positive",
                    "turns",
                    "blank_count",
                    "invalid_count",
                    "examples",
                    "examples_truncated",
                    "per_group_max_turns",
                )
                if k in c
                and (
                    k in {"index", "raw_header", "per_group_max_turns"}
                    or (c.get("numeric_count") if k in {"monotonicity", "all_positive"} else c[k])
                )
            }
            for c in data["columns"]
        ]
        for col in body["columns"]:
            if col.get("range"):
                col["range"] = compact_coordinates(col["range"])
            # The raw heading already states an unchanged unit. Keep conversions and row units.
            if col.get("canonical_unit") == header(col["raw_header"].strip())[1]:
                col.pop("canonical_unit", None)
        # Keep each original heading and canonical unit. Avoid empty metadata and an
        # undefined range, sign or direction for purely categorical columns.
        data["columns"] = [
            {
                k: v
                for k, v in c.items()
                if not (
                    (k == "sample" and v is None)
                    or (k == "title" and v == c["raw_header"])
                    or (k == "unit" and not v and not c["canonical_unit"])
                    or (k in ("all_positive", "range", "monotonicity") and not c["numeric_count"])
                )
            }
            for c in data["columns"]
        ]
    return summarized(data, body)


def revision_answer(data):
    """Text clients need actionable locations and IDs. Configs remain inspectable."""

    def location(pin):
        brief = {
            k: v
            for k, v in pin.items()
            if k not in {"targets_config", "created_at", "resolved_target"}
        }
        resolved = pin.get("resolved_target")
        if resolved:
            brief["resolved_target"] = {
                k: v for k, v in resolved.items() if k != "config" and v is not None
            }
        return brief

    rows = [dict(row, pins=[location(p) for p in row["pins"]]) for row in data["revision_queue"]]
    return summarized(data, dict(data, revision_queue=rows))


def focus_answer(data):
    """Keep explicit null selections and print advice for structured clients."""
    data = without_empty(data, "preflight_errors", "targets")
    if "targets" in data:
        # The focus selector needs names. panel_inspect owns the object catalog.
        data["panels"] = list(data.pop("targets"))
    if data.get("revision_queue_summary") == dict(panel_count=0, pin_count=0, panels=[]):
        data.pop("revision_queue_summary")
    if not any(data["context"].values()):
        data["context"] = without_empty(data["context"], "panel_notes", "panel_pins")
    data["app"] = without_empty(data["app"], "panel")
    return review_answer(data)


def review_answer(data):
    body = {
        k: v
        for k, v in data.items()
        if (
            v
            or k
            in {
                "generation",
                "figure_count",
                "layout_ok",
                "current_export",
                "pending_proposal_count",
                "actionable_proposal_count",
                "stale_proposal_count",
            }
        )
        and k
        not in {
            "targets",
            "project_file",
            "app",
            "soft_warnings",
            "invariance_report",
            "context",
            "drift",
            "samples",
            "grid",
            "palettes",
            "preflight",
        }
    }
    if body.get("pending_proposal_count") == 0 and not any(
        body.get(k) for k in ("actionable_proposal_count", "stale_proposal_count")
    ):
        # Zero total entails both subcounts. Preserve all three in structuredContent.
        body.pop("actionable_proposal_count", None)
        body.pop("stale_proposal_count", None)
    if "proposal_id" in data:
        data = without_empty(data, "review_panels")
        if "projection" in data:
            body["projection"] = {
                name: short_projection(v) for name, v in data["projection"].items()
            }
        if body.get("panels") == list(body.get("size_mm", {})):
            # A removal, rename or mixed batch may include panels with no after size.
            body.pop("panels")
        # Keep custom titles and all issues. The structured receipt carries every field.
        if body.get("title") in {
            "create",
            "adjust",
            "replace",
            "revise",
            "batch",
            "retarget",
            "compose",
            "grid",
            "rename",
            "remove",
            "preference",
        }:
            body.pop("title")
        if body.get("layout_ok") is True:
            body.pop("layout_ok")
        body.update(workbench_fields(data))
    if not body.get("revision_queue_summary", {}).get("panel_count"):
        body.pop("revision_queue_summary", None)
    if "preview" in data:
        body["preview"] = {k: v for k, v in data["preview"].items() if k != "boxes_px"}
    # Empty selection and absent notes need no duplicate text. Structured
    # clients still receive the exact selection (including explicit nulls).
    if context := {k: v for k, v in data.get("context", {}).items() if v}:
        body["context"] = context
    # Only an explicit publication profile needs a reminder in compact
    # text. Full structured data includes the house default and drawer.
    if body.get("journal") == "house" and "figure_count" in data:
        body.pop("journal")
    if data.get("grid") and data.get("figure_count"):
        body["panels"] = [p["name"] for g in data["grid"] for p in g["panels"]]
    if data.get("drift"):
        body["drift"] = [
            {k: v for k, v in row.items() if v and k not in ("actual", "expected")}
            for row in data["drift"]
        ]
    if data.get("soft_warnings"):
        body["soft_warnings"] = {
            k: sorted({COLOR_ADVICE.get(h["code"], h["code"]) for h in v})
            for k, v in data["soft_warnings"].items()
        }
        from .consistency import DRIFT, SCALE

        comparisons = [
            {
                k: r[k]
                for k in ("code", "panels", "sample_id", "colors", "upper_limits", "unit")
                if k in r
            }
            for rows in data["soft_warnings"].values()
            for r in rows
            if r["code"] in {DRIFT, SCALE}
        ]
        if comparisons:
            body["cross_panel_consistency"] = comparisons
    if gaps := data.get("display_gaps"):
        # Keep the distinction between unstable readings and nonpositive data.
        # The structured receipt also identifies individual layers and source rows.
        body["display_gaps"] = {
            panel: {
                key: sum(item.get(key, 0) for item in records)
                for key in sorted({k for item in records for k in item if k.endswith("_count")})
            }
            for panel, records in gaps.items()
        }
    if imported := data.get("import_summary"):
        body["import_summary"] = dict(
            imported,
            batches=[
                {
                    k: v
                    for k, v in row.items()
                    if v and k not in {"batch_slug", "generation", "project_id"}
                }
                for row in imported["batches"]
            ],
        )
    if data.get("invariance_report"):
        body["invariance_report"] = {}
        for panel, proof in data["invariance_report"].items():
            summary = dict(
                proof,
                modified=[
                    # Keep the delta for spatial edits. Full before/after
                    # values, including nested configs, are in structuredContent.
                    [d["target"], d["property"]] + ([d["delta_mm"]] if "delta_mm" in d else [])
                    for d in proof["modified"]
                ],
            )
            if "preserved" in proof and not proof.get("unexpected_drift"):
                summary["preserved"] = {
                    k: v for k, v in proof["preserved"].items() if k in ("data_unchanged", "plate")
                }
            body["invariance_report"][panel] = summary
    return summarized(data, body)


def milestone_summary(diff):
    """Do not repeat integrity hashes, point arrays or full descriptive statistics in text."""

    def change(row):
        item = {
            k: v
            for k, v in row.items()
            if k not in {"plot_id", "before", "after"} and v is not None
        }
        for side in ("before", "after"):
            if values := row.get(side):
                item[side] = {
                    k: v
                    for k, v in values.items()
                    if k
                    in {
                        "unit",
                        "scope",
                        "mean",
                        "n",
                        "error_definition",
                        "pct_change",
                        "sd",
                        "sem",
                        "comparisons",
                    }
                    and v is not None
                }
        return item

    return dict(diff, numeric_shifts=[change(row) for row in diff["numeric_shifts"]])


def fact_summary(rows):
    return [
        {
            k: r[k]
            for k in ("panel", "sample_id", "quantity", "unit", "mean", "n", "error_definition")
            if r.get(k) is not None
        }
        | (
            {"changes": [[c["baseline_sample"], c["pct_change"]] for c in r["comparisons"]]}
            if r["comparisons"]
            else {}
        )
        for r in rows
    ]


def ledger_answer(data):
    figures = [
        {k: r[k] for k in ("figure", "panel", "group", "source_data")}
        | {"quantitative_facts": fact_summary(r["quantitative_facts"])}
        for r in data.get("rebuttal_figures", [])
    ]
    return summarized(
        data,
        dict(
            **{
                k: data[k]
                for k in (
                    "has_accepted_figures",
                    "figure_count",
                    "pending_proposal_count",
                    "actionable_proposal_count",
                    "stale_proposal_count",
                    "current_export",
                    "status",
                )
                if k in data
            },
            generation=data["generation"],
            quantitative_facts=fact_summary(data["quantitative_facts"]),
            **({"rebuttal_figures": figures} if figures else {}),
            **(
                {"milestone_diff": milestone_summary(data["milestone_diff"])}
                if "milestone_diff" in data
                else {}
            ),
            impacted_panels=sorted({r["panel"] for r in data["impacted_by_recent_updates"]}),
            drift=data["drift"],
            cross_panel_consistency=data["cross_panel_consistency"],
        ),
    )
