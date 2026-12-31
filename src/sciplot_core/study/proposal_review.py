"""Preflight uses the proposal builder on a private snapshot, stopping before publication."""

from sciplot_core.current import (
    color_review,
    display_gaps,
    feedback,
    figure,
    measurement,
    print_review,
    project,
    publication,
    thermal,
    unit_review,
)
from sciplot_core.current.planning import Review
from . import media_preflight

INVALID = (ValueError, TypeError, KeyError, OSError, IndexError)


def problem(panel, code, message, /, **fields):
    field = fields.get("field") or fields.get("path") or fields.get("semantic_id") or "figure"
    target = (
        fields.get("semantic_id")
        or fields.get("axis_id")
        or fields.get("target")
        or panel
        or "paper"
    )
    repair = fields.get("suggestion") or message or f"Check {field}."
    return dict(
        dict(
            panel_id=panel,
            scope="panel" if panel else "paper",
            severity="error",
            field=field,
            target=target,
            actual=fields.get(
                "gap_mm", fields.get("bounds_mm", fields.get("ticks", fields.get("series")))
            ),
            expected=fields.get(
                "threshold_mm", fields.get("allowed_bounds_mm", fields.get("constraint"))
            ),
            repair=repair,
            code=code,
            message=message,
        ),
        **fields,
    )


def details(panel, exc, **fields):
    code = getattr(exc, "reason_code", "invalid_request")
    message = f"Missing field or identifier: {exc}" if isinstance(exc, KeyError) else str(exc)
    fields.update(getattr(exc, "axis_policy", {}))
    if hasattr(exc, "unit_conflict"):
        axis = fields.get("field")
        fields.update(
            field=f"{axis}_unit" if axis in ("x", "y") else "unit",
            actual=exc.unit_conflict,
            expected="one consistent unit",
            repair="Verify the heading, unit row and declared unit. Convert values upstream if necessary.",
        )
    if hasattr(exc, "actual"):
        fields["actual"] = exc.actual
    for row in getattr(exc, "issues", None) or [{}]:
        values = {**fields, **row}
        if (
            "path" in row
            and "constraint" in row
            and row.keys() & {"expected", "missing", "unsupported"}
        ):
            from sciplot_core.plot_document.validation import issue_message

            values.setdefault("message", issue_message(row))
        yield problem(panel, values.pop("code", code), values.pop("message", message), **values)


def referenced_tables(row):
    from sciplot_core.current.intervals import ROLES

    yield row.get("table")
    for group in row.get("groups", []):
        if isinstance(group, dict):
            yield group.get("table")
    # Malformed rows are reported per panel before source resolution.
    bindings = row.get("bindings", {})
    if not isinstance(bindings, dict):
        return
    for binding in bindings.values():
        if not isinstance(binding, dict):
            continue
        yield binding.get("table")
        for role in ("summary", "replicates", *ROLES):
            if isinstance(binding.get(role), dict):
                yield binding[role].get("table")


class Report(Review):
    def __init__(self, rows, *, measure=False):
        super().__init__(rows, discover=False)
        self.measure = measure
        self.assets = {}
        self.capacity = None
        self.measured = []
        self.ready = {}
        self.consistency = {}

    def record(self, fig, item, doc):
        self.ready[fig["name"]] = fig

    def add(self, panel_id, code, message, **fields):
        self.issues.append(problem(panel_id, code, message, **fields))

    def problem(self, name, exc, **fields):
        self.issues.extend(details(name, exc, **fields))

    def error(self, exc, **fields):
        self.problem(self.panel.get("name"), exc, **fields)

    def table_error(self, key, exc):
        self.problem(None, exc, field=f"paper.tables.{key}", target=key, scope="table")
        for row in self.definitions:
            if key in referenced_tables(row):
                self.add(
                    row.get("name"),
                    "dependency_blocked",
                    f"Check table {key}.",
                    field="table",
                    actual=key,
                )

    def reject(self):
        issue = self.issues[0]
        error = ValueError(issue["message"])
        error.issues = self.issues
        error.reason_code = issue["code"]
        raise error

    def check_capacity(self, doc, base):
        self.capacity = media_preflight.capacity(doc, project.archive_size(base)["archive_bytes"])
        if self.capacity["remaining_bytes"] < 0:
            media_preflight.overflow(self, list(self.ready), self.capacity)

    def finish(self, renderer):
        print_notes = {}
        if (
            self.measure
            and self.ready
            and not any(i.get("code") == "project_capacity" for i in self.issues)
        ):
            with publication.worker(renderer) as worker:
                for name, fig in self.ready.items():
                    try:
                        self.measured.append(name)
                        info = measurement.probe(fig, worker, include_soft=True)
                        failures = info["attempts"][info["selected"]]["failures"]
                        if not failures:
                            # Include native text/mark intersections as well as structural
                            # clipping. Use the selected placement, including any repairs.
                            ir = figure.compile_plot(fig)
                            print_notes[name] = print_review.advice(fig, preflight=True, ir=ir)
                            for code in feedback.layout_issues(
                                dict(
                                    warnings=publication.layout_warnings(ir, info),
                                    zoom_layers=feedback.zoom_layers(fig),
                                )
                            ):
                                self.add(
                                    name,
                                    code,
                                    "Check axis limits, legend placement and displayed geometry.",
                                )
                        for item in failures:
                            self.issues.append(
                                problem(
                                    name,
                                    item.get("code", "layout"),
                                    item.get("message", "Check layout."),
                                    **item,
                                )
                            )
                    except INVALID as exc:
                        self.problem(name, exc)
        elif not self.measure:
            for name, fig in self.ready.items():
                try:
                    ir = figure.compile_plot(fig)
                    print_notes[name] = print_review.advice(fig, preflight=True, ir=ir)
                except INVALID as exc:
                    self.problem(name, exc)
        for issue in self.issues:
            if "panel_id" not in issue:
                issue["panel_id"] = issue.get("name")
        blocked = {i["panel_id"] for i in self.issues}
        panels = {
            name: dict(status="blocked" if name in blocked else "ready") for name in self.ready
        }
        for name in blocked - {None}:
            panels[name] = dict(status="blocked")
        soft = {}
        for name, fig in self.ready.items():
            rows = list(thermal.warnings(fig))
            if name not in blocked:
                rows.extend(color_review.accessibility_warnings(fig))
                rows.extend(print_notes.get(name, ()))
            if rows:
                soft[name] = rows
        for name, rows in self.consistency.items():
            soft.setdefault(name, []).extend(rows)
        return dict(
            status="blocked" if self.issues else "ready",
            **({"soft_warnings": soft} if soft else {}),
            issues=self.issues,
            panels=panels,
            measured=self.measured,
            **({"capacity": self.capacity} if self.capacity else {}),
            **unit_review.receipt(self.ready.values()),
            **display_gaps.receipt(self.ready.values()),
        )


def preflight(study, request, renderer):
    from .proposals import PROPOSAL_KINDS, propose

    req = dict(request)
    if req.get("kind") not in PROPOSAL_KINDS:
        raise ValueError("Preflight supports " + ", ".join(PROPOSAL_KINDS) + ".")
    measure = req.pop("measure", False)
    if type(measure) is not bool:
        raise ValueError("Use a boolean measure.")
    body = req.get("request", req)
    if not isinstance(body, dict):
        raise ValueError("Use an object for the request.")
    report = Report(body.get("figures", []), measure=measure)
    try:
        propose(study, req, renderer, review=report)
    except INVALID as exc:
        report.problem(None, exc)
    return report.finish(renderer)
