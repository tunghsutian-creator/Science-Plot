"""Collect independent field errors after an ordinary edit has failed."""

from copy import deepcopy

from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_grammar.schema import guide_schema
from sciplot_core.plot_grammar.styles import style_schema
from . import contracts, project, service


def _check_value(scene, alias, target, prop):
    """Use the actual edited value, including normalized labels and auto stride."""
    if alias in scene.axes and prop == "label":
        contracts._check_axis(scene.fig["rule_id"], scene.scales[alias], target)
    elif prop in service.STYLES:
        kind, key = service.STYLES[prop]
        mark = next(m for m in target["marks"] if m["type"] == kind)
        validate_wire(
            mark["style"][key],
            style_schema(kind)["properties"][key],
            code="figure_spec_invalid",
        )
    elif alias in scene.guides:
        validate_wire(
            target[prop], guide_schema()["properties"][prop], code="figure_spec_invalid"
        )


def review(scene, edits):
    """Inspect one failed edit round. Leave coupled or unlocated errors to the caller."""
    if not isinstance(edits, dict) or len(edits) > 48:
        return []
    fig = dict(scene.fig, spec=deepcopy(scene.fig["spec"]))
    (view,) = fig["spec"]["views"]
    targets = {
        t["id"]: t
        for t in (view, *view["axes"], *view["layers"], *fig["spec"]["guides"])
    }
    issues = []
    accepted, offset = {}, 0
    for key, value in edits.items():
        expected = {}
        try:
            # Resolve the accepted prefix with this field to catch wildcard
            # collisions exactly as in intent. Apply only the newly added edits.
            candidate = {**accepted, key: value}
            changes = scene.intent([candidate])["changes"]
            new = changes[offset:]
            accepted, offset = candidate, len(changes)
            for change in new:
                target = change["target_id"]
                alias = scene.alias[target]
                prop = change["property"]
                if alias in scene.axes and prop == "label":
                    expected = dict(expected=scene.axes[alias]["label"])
                service.edit_target(fig, change)
                _check_value(scene, alias, targets[target], prop)
        except project.Conflict:
            raise
        except ValueError as exc:
            code = getattr(exc, "reason_code", "invalid_edit")
            message = str(exc)[:240]
            if code == "figure_spec_invalid" and exc.issues:
                message = f"Invalid value ({exc.issues[0]['constraint']})."
            issues.append(dict(field=key, code=code, message=message, **expected))
    return issues
