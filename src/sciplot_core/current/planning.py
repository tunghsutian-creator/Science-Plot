"""Check the exact drawing inputs, then deliver one verified drawing per panel."""

from pathlib import Path
from tempfile import TemporaryDirectory

from sciplot_core.rendering_contract.quantities import catalog, header
from . import external_stats, feedback, project, publication, width_repair, measurement
from sciplot_core.plot_layout.placements import candidates
from .brief import brief
from .contracts import needs_quantity, quantity, rule_for
from .figure import token
from .print_review import dpi_warnings
from .prepare import (
    _bindings,
    _column,
    _metadata,
    bound_axis,
    check_bound_label,
    bound_options,
    extra_columns,
    only_keys,
    statistical_request,
)
from .scene import Panel, reference
from .service import assemble
from .snapshot import open_source
from .tables import Table, index_for, snapshot


class Review:
    """Collect independent failures. Never label a guessed quantity as confirmed."""

    def __init__(self, definitions, discover):
        self.definitions = definitions
        self.discover = discover
        self.observations = []
        self.issues = []
        self.facts = []
        self.panel = {}

    def start(self, number, definition):
        self.panel = {"panel": number}
        if isinstance(definition, dict) and isinstance(definition.get("name"), str):
            self.panel["name"] = definition["name"]

    def error(self, exc, **fields):
        code = getattr(exc, "reason_code", None) or "invalid_figure"
        fields.update(getattr(exc, "axis_policy", {}))
        if details := getattr(exc, "issues", None):
            fields["failures"] = details
            if len(details) == 1 and "expected" in details[0]:
                fields.setdefault("expected", details[0]["expected"])
        self.issues.append(dict(self.panel, code=code, message=str(exc)[:280], **fields))

    def reject(self):
        error = ValueError("Resolve the reported issues before drawing. No output installed.")
        error.reason_code = "drawing_blocked"
        error.issues = self.issues
        raise error

    def _identify(self, item, cache, *, explicit_pair=False):
        """Study requires an explicit measured pair. Standalone drawing requires a plan."""
        from .guide import guide

        if (
            not self.discover
            or not item.get("source")
            or "series" in item
            or (explicit_pair and not {"x", "y"} <= item.keys())
        ):
            self.issues.append(
                dict(
                    self.panel,
                    code="rule_required",
                    field="rule_id",
                    message="Specify rule_id. Check source with table_inspect and select a compatible rule from rules_catalog.",
                )
            )
            return False
        table = snapshot(item["source"], item.get("sheet"), cache)
        headings = table.headers
        if len(headings) == 2 and not {"x", "y"} & item.keys():
            item.update(x=0, y=1)
        missing = [role for role in ("x", "y") if role not in item]
        if missing:
            self.issues.append(
                dict(
                    self.panel,
                    code="select_column",
                    fields=missing,
                    columns=[[j, h[:96]] for j, h in enumerate(headings[:8])],
                    count=len(headings),
                )
            )
            return False
        cols = {role: index_for(headings, item[role]) for role in ("x", "y")}
        _, _, ur = _metadata(table, cols, item)
        labels = {}
        for role, j in cols.items():
            title = headings[j]
            unit = table.rows[ur][j] if ur else None
            if not ur and not explicit_pair:
                unit = item.get(role + "_unit")
            if unit and header(title)[1] is None:
                title += f" ({unit})"
            labels[role] = title
        match = guide(labels)
        if explicit_pair:
            choices = (
                guide(labels, candidates=True).get("matches", [])
                if "need" in match
                else [match["rule_id"]]
            )
            if (
                len(choices) != 1
                or len(headings) != 2
                or any(
                    not header(label)[1]
                    or item.get(f"{role}_unit_unreported")
                    or item.get("unit_unreported")
                    for role, label in labels.items()
                )
                or len(set(cols.values())) != 2
            ):
                self.issues.append(
                    dict(
                        self.panel,
                        code="rule_required",
                        field="rule_id",
                        expected=choices or "rule_id",
                        headers=labels,
                        message="Confirm the measurement rule and source units. Set rule_id explicitly or inspect the table.",
                    )
                )
                return False
        if "need" in match:
            self.issues.append(
                dict(
                    self.panel,
                    code="rule_required",
                    field=match["need"],
                    headers=labels,
                    message=match["reason"],
                )
            )
            return False
        item.update(rule_id=match["rule_id"], **cols)
        return True

    def blocked(self, item, cache):
        """Check both coordinates even if one fails. Use the builder's frozen tables."""
        from .spatial import spatial

        from .rose import requested

        if (
            "views" in item
            or "joint_plot" in item
            or "mirror" in item
            or isinstance(item.get("facet"), dict)
            or item.keys() & {"facet_grid", "facet_wrap"}
            or spatial(item)
            or item.get("rule_id")
            in (
                "energy_pathway",
                "matrix_plot",
                "alluvial",
                "alluvial_flow",
                "parallel_coordinates",
            )
            or requested(item)
        ):
            return False
        from sciplot_core.plot_grammar.stacked_bars import expand_columns

        from .categories import ALIASES

        if (
            item.get("rule_id") in ("raincloud_distribution", "raincloud", "half_box_beeswarm")
            or "raincloud" in item
            or statistical_request(item, cache)
            or item.get("rule_id") in ALIASES
            or item.get("rule_id") == "categorical"
            and (
                isinstance(item.get("y"), list)
                or item.get("marks") in (*ALIASES, "point")
                or "records" in item
                or "condition" in item
                or ("low" in item and "y" not in item)
            )
        ):
            return False
        item = expand_columns(item)
        if "rule_id" not in item and not self._identify(item, cache):
            return True
        name, rule = rule_for(item.get("rule_id"))
        if name == "composite_plot":
            # Column bindings live on individual layers.
            return False
        before = len(self.issues)
        missing = {}
        for i, (table, opts) in enumerate(_bindings(item, name, rule, cache), 1):
            names, cols = table.headers, {}
            location = {"binding": i} if "series" in item else {}
            for role in ("x", "y"):
                key = opts.get(role)
                if key is None:
                    allowed = set(rule.get(role + "_options", [rule[role]])) | {role}
                    found = [
                        j for j, h in enumerate(names) if quantity(name, header(h)[0]) in allowed
                    ]
                    if len(found) > 1:
                        self.issues.append(
                            dict(
                                self.panel,
                                **location,
                                code="select_column",
                                field=role,
                                columns=[[j, names[j]] for j in found[:8]],
                                count=len(found),
                            )
                        )
                        continue
                try:
                    cols[role] = _column(names, key, role, name, rule)
                except ValueError as exc:
                    self.error(exc, field=role, actual=key, expected=names, **location)
            if not cols:
                continue
            extra = extra_columns(names, opts, rule.get("marks") == "grid")
            _, _, ur = _metadata(
                table,
                {**cols, **extra},
                opts,
                category=cols["x"] if rule["x"] == "category" else None,
            )
            for role, j in cols.items():
                title, unit = header(names[j])
                field = role + "_quantity"
                try:
                    if (
                        needs_quantity(rule, role)
                        and quantity(name, title) not in catalog()["axes"]
                        and quantity(name, title.partition("/")[0]) not in catalog()["axes"]
                        and bound_options(item, name, opts, role, title).get(field) is None
                    ):
                        missing.setdefault(field, []).append(i)
                        continue
                    observed = [unit]
                    if ur:
                        cell = str(table.rows[ur][j] or "")
                        if cell.strip():
                            observed.append(cell)
                    axis = bound_axis(item, name, rule, opts, role, title, observed)
                except ValueError as exc:
                    from .prepare import heading_error

                    self.error(heading_error(exc, names[j], rule, role), field=role, **location)
                    continue
                if role + "_label" not in item or (role == "y" and len(item.get("series", [])) > 1):
                    continue
                try:
                    check_bound_label(axis, item, name, rule, opts, role, title, observed)
                except ValueError as exc:
                    self.error(exc, field=role + "_label", **location)
        for field, bindings in missing.items():
            self.issues.append(
                dict(
                    self.panel,
                    code="quantity_assumed",
                    field=field,
                    bindings=bindings,
                    expected=rule.get(field.removesuffix("_quantity") + "_options", []),
                )
            )
        return len(self.issues) != before

    def record(self, figure, item, doc):
        original = self.definitions[self.panel["panel"] - 1]
        self.observations.append(feedback.request(Panel(figure), original))
        from .color_review import review

        layout = figure["spec"]["layout"]
        fact = dict(
            name=figure["name"],
            width_mm=layout["width_mm"],
            height_mm=layout["height_mm"],
            **brief(figure, item, doc),
        )
        report = review(figure, doc)
        fact["colors"] = report["colors"]
        from .series import bar_notices

        fact["soft_warnings"] = report["soft_warnings"] + list(bar_notices(figure))
        if report["warnings"]:
            fact.setdefault("warnings", []).extend(report["warnings"])
        if "rule_id" not in original and "views" not in original:
            fact["rule_from"] = "headers"
        missing = [w for w in fact.get("warnings", []) if w["code"] == "quantity_assumed"]
        if missing:
            for row in missing:
                self.issues.append(dict(self.panel, field=row["need"], **row))
        else:
            self.facts.append(fact)


def _context(source, req):
    doc, guards, baseline = project.new(), {}, None
    style = source
    if str(style) != "-":
        path, _, gen = open_source(style)
        guards[path] = gen
    return doc, guards, baseline


def _inputs(cache, guards):
    for key, value in cache.items():
        if isinstance(value, Table) and isinstance(key[0], Path):
            guards[key[0]] = value.sha256
        elif key[0] == "asset":
            guards[key[1]] = value[0]
        elif key[0] == "script":
            guards[key[1]] = value


def _stamp(req, guards, figures):
    snapshot = sorted((str(p), v) for p, v in guards.items())
    hashes = [token(fig) for fig in figures]
    spec = [[r["scientific_hash"], r["presentation_hash"]] for r in hashes]
    definition = {k: v for k, v in req.items() if k not in {"op", "plan", "out"}}
    return project.digest([definition, snapshot, spec])[:24]


def _draw(req, review, doc, guards, baseline, renderer, stamp, plan):

    verification = []
    project_file = "Paper.sciplot"
    rows = []
    with publication.publish(
        req["out"], guards, kind="draw", baseline=baseline, renderer=renderer
    ) as (
        dest,
        stage,
        renderer,
    ):
        indices = (
            measurement.select(doc["figures"], stamp, plan, renderer) if plan is not None else None
        )
        for i, (fig, fact) in enumerate(zip(doc["figures"], review.facts, strict=True), 1):
            review.start(i, fig)
            watch, values, view = review.observations[i - 1]
            pdf = f"{i:02}.pdf"
            try:
                with TemporaryDirectory(dir=stage) as tmp:
                    report = width_repair.render(fig, Path(tmp), renderer, watch)
                    if indices is not None:
                        verification.append(report["measurement"])
                    Path(tmp, "figure.pdf").rename(stage / pdf)
                panel = Panel(fig)
                preview = feedback.preview(panel, stage / pdf, report, watch, view)
            except ValueError as exc:
                review.error(exc)
                continue
            row = dict(
                name=fig["name"],
                pdf=pdf,
                colors=fact["colors"],
                soft_warnings=list(fact["soft_warnings"]),
                axes=[fact[r]["label"] for r in ("x", "y", "z") if r in fact],
                width_mm=fig["spec"]["layout"]["width_mm"],
                height_mm=fig["height_mm"],
                **preview,
            )
            if "views" in fact:
                row["views"] = fact["views"]
                row["measurement"] = dict(report["measurement"], stage="verified_export")
            if watch:
                observed = feedback.facts(panel, report, watch)
                observed.pop("warnings", None)  # Already reported on the panel.
                row["observed"] = dict(samples=values, **panel.channels(watch), **observed)
            if "repair" in report:
                row["repair"] = report["repair"]
            if report.get("media"):
                for warning in dpi_warnings(report["media"]):
                    if warning not in row["soft_warnings"]:
                        row["soft_warnings"].append(warning)
            warnings = fact.get("warnings", []) + report["warnings"]
            if warnings:
                row["warnings"] = warnings
            if "plan" not in req:
                row["marks"] = fact["marks"]
                if "applied" in fact:
                    row["applied"] = fact["applied"]
                ignored = {v["field"] for v in fact.get("ignored", [])} - fact.get(
                    "applied", {}
                ).keys()
                if ignored:
                    row["ignored"] = sorted(ignored)
            rows.append(row)
        if review.issues:
            review.reject()
        if indices is not None and measurement.receipt(stamp, indices, verification) != plan:
            raise project.Conflict("Native geometry or rendering contract changed. Plan again.")
        gen = project.save(stage / project_file, doc)
    result = dict(project=project_file, figures=rows)
    if len(rows) == 1:
        result["ref"] = reference(dest / project_file, gen, doc["figures"][0])
    else:
        for row, fig in zip(rows, doc["figures"], strict=True):
            row["ref"] = reference(dest / project_file, gen, fig)
    return result


def prepare(source, req, *, renderer=None):
    drawing = req["op"] == "draw"
    only_keys(
        req,
        {"op", "figures", "paper", "script"} | ({"out", "plan"} if drawing else set()),
    )
    figures = req.get("figures")
    if not isinstance(figures, list) or not figures:
        raise ValueError("Supply one or more prepared figures.")
    if drawing and "out" not in req:
        raise ValueError("Supply a fresh output directory.")
    doc, guards, baseline = _context(source, req)
    review = Review(figures, discover=not drawing or "plan" in req)
    # Keep observation requests in the pinned plan, outside scientific inputs.
    declarations = [
        {k: v for k, v in row.items() if k not in {"watch", "preview"}}
        if isinstance(row, dict)
        else row
        for row in figures
    ]
    added, unused, cache = assemble(doc, req, declarations, review=review)
    if review.issues:
        if drawing:
            review.reject()
        return dict(ready=False, issues=review.issues)
    if any("resources" in fig["spec"] for fig in added):
        if len(project.encode(project._archive(doc))) > project.MAX_BYTES:
            review.issues.append(
                dict(
                    code="project_size_limit",
                    message="Project exceeds the 256 MiB uncompressed limit.",
                )
            )
            if drawing:
                review.reject()
            return dict(ready=False, issues=review.issues)
    external_stats.require_current(doc, added)
    _inputs(cache, guards)
    publication.recheck(guards)
    stamp = _stamp(req, guards, added)
    plan = req.get("plan")
    if drawing and "plan" in req and not isinstance(plan, str):
        raise project.Conflict("Invalid measurement receipt. Plan again.")
    if not drawing or (plan is None and any(len(candidates(fig["spec"])) > 1 for fig in added)):
        with publication.worker(renderer) as worker:
            plan = measurement.inspect(added, review, worker, stamp)
        publication.recheck(guards)
        if review.issues:
            if drawing:
                review.reject()
            return dict(ready=False, issues=review.issues, figures=review.facts)
    if drawing:
        result = _draw(req, review, doc, guards, baseline, renderer, stamp, plan)
    else:
        result = dict(ready=True, figures=review.facts, plan=plan)
    if unused:
        result["unselected_records"] = unused
    return result
