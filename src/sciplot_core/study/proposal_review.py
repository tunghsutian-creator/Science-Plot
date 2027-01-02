"""Preflight uses the proposal builder on a private snapshot, stopping before publication."""

from sciplot_core.current import (
    color_review,
    display_gaps,
    figure,
    measurement,
    print_review,
    project,
    publication,
    thermal,
    unit_review,
)
from sciplot_core.current.planning import Review
from . import diagnostics, media_preflight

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


def details(panel, exc, *, submitted=None, **fields):
    code = getattr(exc, "reason_code", "invalid_request")
    message = f"Missing field or identifier: {exc}" if isinstance(exc, KeyError) else str(exc)
    fields.update(getattr(exc, "axis_policy", {}))
    if hasattr(exc, "input_target"):
        fields["target"] = exc.input_target
    if hasattr(exc, "input_field"):
        fields["field"] = exc.input_field
    if hasattr(exc, "unit_conflict"):
        axis = fields.get("field")
        code = "unit_conflict"
        fields.update(
            field=f"{axis}_unit" if axis in ("x", "y") else "unit",
            actual=exc.unit_conflict,
            expected="one consistent unit",
            repair="Verify the heading, unit row and declared unit. Convert values upstream if necessary.",
        )
    for field in ("actual", "expected"):
        if hasattr(exc, field):
            fields[field] = getattr(exc, field)
    rows = getattr(exc, "issues", None) or [{}]
    if code == "figure_spec_invalid":
        rows = diagnostics.figure_issues(rows, submitted or {})
    for row in rows:
        values = {**fields, **row}
        if (
            "path" in row
            and "constraint" in row
            and row.keys() & {"expected", "missing", "unsupported"}
        ):
            from sciplot_core.plot_document.validation import issue_message

            values.setdefault("message", issue_message(row))
        if (
            hasattr(exc, "input_view")
            and values.pop("explicit_views", False)
            and "binding_id" not in values
        ):
            prefix = f"views[{exc.input_view}]"
            values["field"] = prefix + ("." + values["field"] if values.get("field") else "")
        values.pop("explicit_views", None)
        yield problem(panel, values.pop("code", code), values.pop("message", message), **values)


def table_references(row, prefix=""):
    """Only traverse declaration slots. A column mapping or derived input is not a table ID."""
    from sciplot_core.current.intervals import ROLES

    if not isinstance(row, dict):
        return
    for key, value in row.items():
        location = diagnostics.at(prefix, key)
        if key == "table" and isinstance(value, str):
            yield value, location
        elif key in ("summary", "replicates", "records", *ROLES):
            yield from table_references(value, location)
        elif key == "bindings" and isinstance(value, dict):
            for name, child in value.items():
                yield from table_references(child, diagnostics.at(location, name))
        elif key in ("series", "groups", "views", "layers") and isinstance(value, list):
            for i, child in enumerate(value):
                yield from table_references(child, diagnostics.at(location, i))


def panel_path(issue, row, root):
    field = issue["field"]
    if issue.get("semantic_id"):
        if issue["code"] == "tick_labels_omitted":
            dim = issue.get("axis", "x")
            if dim in row.get("ticks", {}):
                return root + ".ticks." + dim
            for i, view in enumerate(row.get("views", [])):
                if "view:" + view.get("id", "main") == issue.get("view_id") and dim in view.get(
                    "ticks", {}
                ):
                    return f"{root}.views[{i}].ticks.{dim}"
        # Generated ink has a semantic target, never a request key.
        if issue.get("expected") is None and issue.get("deficit_mm") is not None:
            issue["expected"] = "within available bounds (mm)"
        if "panel_size" in row:
            return root + ".panel_size"
        return root
    if field == "figure":
        return root
    key = issue.get("binding_id")
    if key and key in row.get("bindings", {}):
        path = diagnostics.at(root + ".bindings", key)
        binding = row["bindings"][key]
        if field == "bindings":
            return path
        if field in binding.get("mappings", {}):
            return path + ".mappings." + field
        if field.split(".")[0] in binding:
            return path + "." + field
        for i, view in enumerate(row.get("views", [])):
            for j, layer in enumerate(view.get("layers", [])):
                if layer.get("binding_id") == key and field in layer.get("mappings", {}):
                    return root + f".views[{i}].layers[{j}].mappings." + field
        return path
    position = issue.get("binding")
    if (
        isinstance(row.get("series"), list)
        and isinstance(position, int)
        and 0 < position <= len(row["series"])
    ):
        entry = row["series"][position - 1]
        if field not in row or isinstance(entry, dict) and field in entry:
            root += f".series[{position - 1}]"
            if isinstance(entry, dict):
                row = entry
    if field in row:
        return diagnostics.at(root, field)
    if isinstance(row.get("mappings"), dict) and field in row["mappings"]:
        return diagnostics.at(root + ".mappings", field)
    if field.startswith("views[") and "views" not in row:
        key = field.removeprefix("views[0].")
        return root + "." + key if key.split(".")[0].split("[")[0] in row else root
    if issue.get("code") == "unknown_field" and not field.startswith("views["):
        return diagnostics.at(root, field)
    if field.endswith("_unit") and field not in row and "." not in field:
        role = field.removesuffix("_unit")
        if role in row:
            return root + "." + role
        if "source" in row:
            return root + ".source"
    return root + "." + field


def edit_path(body, name, location):
    """Translate an operation index back to its submitted property, list or single operation."""
    if "edits" in body:
        root = diagnostics.at("edits", name)
        edits = body["edits"][name]
    else:
        root = "patch" if "patch" in body else "ops"
        edits = body.get(root)
    if not location.startswith("ops["):
        return root
    index, _, suffix = location[4:].partition("]")
    if isinstance(edits, list):
        return root + location[3:]
    if isinstance(edits, dict):
        if "target" in edits or "op" in edits:
            return root + suffix
        if index.isdecimal() and int(index) < len(edits):
            key = list(edits)[int(index)]
            path = diagnostics.at(root, key)
            if isinstance(edits[key], dict) and "." not in key and suffix.startswith(".set"):
                path += suffix.removeprefix(".set")
            return path
    return root


def measured_panel(fig):
    from sciplot_core.current.panel import panel_size

    # Only return selection counts for grouped trajectories. Preserve exact
    # source indices and selectors in the frozen datasets available via inspect.
    counts = {}
    for src in fig["sources"]:
        if not (src.get("record_selection") or "link" in src):
            continue
        sources = fig["datasets"][src["dataset_id"]]["provenance"]["sources"]
        if sources and "rows" in sources[0]:
            counts[src["binding_id"]] = len(sources[0]["rows"])
    return dict(size_mm=panel_size(fig), **({"binding_rows": counts} if counts else {}))


def layout_problems(name, failures):
    return [
        problem(name, item.get("code", "layout"), item.get("message", "Check layout."), **item)
        for item in failures
    ]


class Report(Review):
    def __init__(self, rows, *, measure=False):
        super().__init__(rows, discover=True)
        self.measure = measure
        self.step = None
        self.step_count = 0
        self.assets = {}
        self.capacity = None
        self.measured = []
        self.group_defaults = {}
        self.width_trials = []
        self.ready = {}
        self.consistency = {}
        self.wrapper = ""
        self.paper_key = "paper_config"
        self.origins = {}
        self.refs = {}
        self.declared = []
        self.failed_tables = set()
        self.dependents = set()
        self.body = {}

    def _identify(self, item, cache):
        return super()._identify(item, cache, explicit_pair=True)

    def begin(self, req):
        """Remember the actual spelling before aliases, defaults or links expand."""
        if self.step is None:
            self.wrapper = "request." if "request" in req else ""
        body = req.get("request", req)
        self.body = body if isinstance(body, dict) else {}
        self.paper_key = "paper" if isinstance(self.body.get("paper"), dict) else "paper_config"
        rows = self.body.get("figures", [])
        self.definitions = rows if isinstance(rows, list) else []
        self.refs = {}
        self.declared = []
        self.failed_tables.clear()
        self.dependents.clear()
        self.origins.pop(None, None)
        for i, row in enumerate(self.definitions):
            if not isinstance(row, dict):
                continue
            name = row.get("name")
            if isinstance(name, str) or (name is None and len(self.definitions) == 1):
                self.origins[name] = (self.step, i, row)
            for key, location in table_references(row, f"figures[{i}]"):
                self.refs.setdefault(key, {}).setdefault(
                    name if isinstance(name, str) else None, location
                )

    def check_references(self, config, paths, saved):
        """Distinguish new declarations from available study resources."""
        tables = config.get("tables", {})
        if not isinstance(tables, dict):
            raise ValueError("Supply named source tables.")
        self.declared = list(tables)
        for key, refs in self.refs.items():
            if key in tables:
                continue
            if key in paths and key in saved:
                config.setdefault("tables", {})[key] = dict(source=paths[key])
                continue
            names = [name for name in refs if name]
            self.dependents.update(names)
            self.add(
                None,
                "missing_table",
                f"Unknown table {key}.",
                scope="table",
                field="table",
                path=next(iter(refs.values())),
                target=key,
                actual=key,
                expected=list(dict.fromkeys([*tables, *saved])),
                repair=f"Check the table ID or declare its source in {self.paper_key}.tables.",
                affected_panels=names,
            )

    def unused_tables(self, used):
        # On a failed panel only static references are known. Never infer
        # non-use from a partial set of successfully compiled sources.
        extra = [k for k in self.declared if k not in used and k not in self.failed_tables]
        if extra:
            keep = [k for k in self.declared if k in used]
            field = self.paper_key + ".tables"
            fix = f"Keep only {keep} in {field}" if keep else f"Omit {field} from this request"
            panels = [
                r["name"]
                for r in self.definitions
                if isinstance(r, dict) and isinstance(r.get("name"), str)
            ]
            self.add(
                None,
                "unused_table",
                "Reference each declared table. These definitions are unused in this step.",
                field=field,
                target=panels[0] if len(panels) == 1 else "paper",
                actual=extra,
                expected=keep,
                repair=fix
                + ". Keep the files and existing registrations. To use a named table set figures[i].table to its ID.",
                affected_panels=panels,
            )
        return bool(extra)

    def locate(self):
        if self.issues and not any(i["code"] == "unused_table" for i in self.issues):
            self.unused_tables(self.refs)
        for issue in self.issues:
            name = issue.setdefault("panel_id", issue.get("name"))
            issue.setdefault("field", "figure")
            if "scope" not in issue:
                remedy = (
                    issue.get("message")
                    or f"Specify {issue['field']} from the measured quantity or column heading."
                )
                issue.setdefault("actual", "missing")
                issue.setdefault("expected", issue.get("columns") or issue["field"])
                issue.update(
                    problem(
                        name,
                        issue["code"],
                        remedy,
                        **{
                            k: v
                            for k, v in issue.items()
                            if k not in {"code", "panel_id", "message"}
                        },
                    )
                )
            location = issue.get("path", issue["field"])
            step = self.step
            edits = self.body.get("edits")
            if name and (
                (isinstance(edits, dict) and name in edits)
                or (name == self.body.get("panel") and self.body.keys() & {"ops", "patch"})
            ):
                location = edit_path(self.body, name, location)
                if "related_path" in issue:
                    issue["related_path"] = edit_path(self.body, name, issue["related_path"])
            elif name in self.origins and issue.get("scope") == "panel":
                step, index, row = self.origins[name]
                root = f"figures[{index}]"
                location = panel_path(issue, row, root)
                if "related_path" in issue:
                    related = issue["related_path"]
                    if "views" not in row:
                        related = related.removeprefix("views[0].")
                    issue["related_path"] = root + "." + related
            elif location.startswith("paper_config.") and self.paper_key == "paper":
                location = "paper." + location[len("paper_config.") :]
            elif location == "figure":
                location = next(
                    (k for k in ("edits", "ops", "patch", "figures", "kind") if k in self.body),
                    "arguments",
                )
            prefix = self.wrapper
            if step:
                issue["step"] = step
                prefix += f"steps[{step - 1}]."
            issue["path"] = prefix + location
            if "related_path" in issue:
                issue["related_path"] = prefix + issue["related_path"]

    def record(self, fig, item, doc):
        self.ready[fig["name"]] = fig

    def add(self, panel_id, code, message, **fields):
        self.issues.append(problem(panel_id, code, message, **fields))

    def problem(self, name, exc, **fields):
        for error in (exc, *getattr(exc, "sibling_errors", [])):
            context = dict(fields)
            if hasattr(error, "input_view"):
                context["explicit_views"] = (
                    name in self.origins and "views" in self.origins[name][2]
                )
            row = self.origins[name][2] if name in self.origins else None
            self.issues.extend(details(name, error, submitted=row, **context))
            if hasattr(error, "width_trial"):
                fig, columns = error.width_trial
                item = self.issues[-1]
                item.update(
                    field=item["guide_id"],
                    semantic_id=item["guide_id"],
                    target=item["guide_id"],
                    actual=item["available_size_mm"],
                    expected=item["required_size_mm"],
                )
                self.width_trials.append((fig, columns, item))

    def measure_widths(self, worker):
        for fig, columns, item in self.width_trials:
            measurement.width_advice(
                fig, worker, item, calls=[], budget=measurement.MAX_EXTRA, auto_columns=columns
            )

    def error(self, exc, **fields):
        if "name" not in self.panel and None in self.origins:
            fields.setdefault("scope", "panel")
        self.problem(self.panel.get("name"), exc, **fields)

    def table_error(self, key, exc):
        self.failed_tables.add(key)
        refs = self.refs.get(key, {})
        names = [name for name in refs if name]
        self.dependents.update(names)
        field = (
            diagnostics.at(self.paper_key + ".tables", key)
            if key in self.declared
            else next(iter(refs.values()), self.paper_key)
        )
        message = f"Check table {key}. {exc}"
        self.add(
            names[0] if len(names) == 1 else None,
            "dependency_blocked" if names else "invalid_table",
            message,
            field=field,
            scope="table",
            target=key,
            actual=key,
            expected="readable prepared table with the declared layout and sheet",
            repair="Verify the table ID, source, sheet and layout before checking dependent panels.",
            affected_panels=names,
        )

    def reject(self):
        if self.width_trials:
            with publication.worker() as worker:
                self.measure_widths(worker)
        self.locate()
        issue = self.issues[0]
        code = issue["code"]
        if code in {
            "unused_table",
            "unknown_field",
            "invalid_table",
            "missing_table",
            "dependency_blocked",
            "unit_conflict",
            "quantity_conflict",
            "conflicting_fields",
        }:
            code = "invalid_request"
        raise diagnostics.rejected(issue["message"], self.issues, code=code)

    def check_capacity(self, doc, base):
        self.group_defaults = doc.get("paper", {}).get("group_defaults", {})
        self.capacity = media_preflight.capacity(doc, project.archive_size(base)["archive_bytes"])
        if self.capacity["remaining_bytes"] < 0:
            media_preflight.overflow(self, list(self.ready), self.capacity)

    def finish(self, renderer):
        from .inspection import projection

        print_notes = {}
        projections = {}
        repairs = {}
        if (
            self.measure
            and (self.ready or self.width_trials)
            and not any(i.get("code") == "project_capacity" for i in self.issues)
        ):
            with publication.worker(renderer) as worker:
                self.measure_widths(worker)
                for name, fig in self.ready.items():
                    try:
                        info, ir = measurement.plan(
                            fig,
                            worker,
                            include_soft=True,
                            shared=fig["plot_id"] in self.group_defaults,
                        )
                        if info["measurements"]:
                            self.measured.append(name)
                        failures = info["attempts"][info["selected"]]["failures"]
                        if not failures:
                            if trials := info["attempts"][info["selected"]].get("margin_trials"):
                                repairs[name] = dict(
                                    margin_trials=trials,
                                    resolved_margins_mm=info["resolved_margins_mm"],
                                )
                            print_notes[name] = print_review.advice(fig, preflight=True, ir=ir)
                            projections[name] = projection(fig, ir)
                            failures = measurement.layout_failures(fig, ir, info)
                        self.issues.extend(layout_problems(name, failures))
                    except INVALID as exc:
                        self.problem(name, exc)
        elif not self.measure:
            for name, fig in self.ready.items():
                try:
                    ir = figure.compile_plot(fig)
                    projections[name] = projection(fig, ir)
                    print_notes[name] = print_review.advice(fig, preflight=True, ir=ir)
                except INVALID as exc:
                    self.problem(name, exc)
        self.locate()
        blocked = {i["panel_id"] for i in self.issues} | self.dependents
        panels = {
            name: dict(status="blocked" if name in blocked else "ready") for name in self.ready
        }
        for name in sorted(blocked - {None}):
            panels[name] = dict(status="blocked")
        for name in self.measured:
            if name not in blocked:
                panels[name].update(measured_panel(self.ready[name]))
                if name in repairs:
                    panels[name]["layout_repair"] = repairs[name]
        for name, views in projections.items():
            panels[name]["projection"] = views
            panels[name]["rule_id"] = self.ready[name]["rule_id"]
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
        return diagnostics.limit(
            dict(
                status="blocked" if self.issues else "ready",
                **({"soft_warnings": soft} if soft else {}),
                issues=self.issues,
                panels=panels,
                measured=self.measured,
                **(
                    {"skipped_steps": list(range(self.step + 1, self.step_count + 1))}
                    if self.step and self.step < self.step_count
                    else {}
                ),
                **({"capacity": self.capacity} if self.capacity else {}),
                **unit_review.receipt(self.ready.values()),
                **display_gaps.receipt(self.ready.values()),
            )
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
    report = Report([], measure=measure)
    report.begin(req)
    try:
        propose(study, req, renderer, review=report)
    except INVALID as exc:
        affected = [
            r.get("name") for r in report.definitions if isinstance(r, dict) and r.get("name")
        ]
        report.problem(None, exc, **({"affected_panels": affected} if affected else {}))
    return report.finish(renderer)
