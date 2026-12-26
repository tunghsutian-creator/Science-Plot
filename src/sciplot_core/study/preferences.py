"""Closed preference vocabulary, human review and one-time materialization."""

from contextlib import contextmanager
from copy import deepcopy
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from sciplot_core.current import project, figure, view_graph, themes
from sciplot_core.current.prepare import only_keys
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.rendering_contract import domains, journals
from sciplot_core.rendering_contract.quantities import catalog
from sciplot_core.rendering_contract.profiles import BUILTINS

BOUNDS = {"line_width_pt": (0, 8), "offset_fraction": (0, 10), "bar_panel_fraction": (0, 1)}
SWITCHES = {"frame_closed", "projection.points", "legend.frame_visible"}
PAPER = {"journal", "theme"}


def empty():
    return dict(defaults={}, domains={}, rules={})


def validate(settings, *, scoped=False):
    if not isinstance(settings, dict):
        raise ValueError("Supply named preferences.")
    for key, value in settings.items():
        if key in PAPER and scoped:
            raise ValueError("Journal and theme are paper defaults.")
        if key in BOUNDS:
            lo, hi = BOUNDS[key]
            valid = type(value) in (float, int) and lo < value <= hi and math.isfinite(value)
        elif key in SWITCHES:
            valid = type(value) is bool
        elif key == "errorbar.color":
            valid = isinstance(value, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", value)
        elif key == "journal":
            valid = isinstance(value, str) and value in journals.PROFILES
        elif key == "theme":
            valid = isinstance(value, str) and themes.canonical(value) in BUILTINS
        else:
            raise ValueError(f"Unsupported preference {key}.")
        if not valid:
            raise ValueError(f"Invalid preference {key}.")
    return settings


def validated(data, *, history=True):
    only_keys(data, {"defaults", "domains", "rules"} | ({"previous"} if history else set()))
    out = empty()
    out["defaults"] = validate(data.get("defaults", {}))
    for group in ("domains", "rules"):
        values = data.get(group, {})
        if not isinstance(values, dict) or len(values) > 256:
            raise ValueError("Invalid preference groups.")
        for key, settings in values.items():
            if not re.fullmatch("[a-z][a-z0-9_]{0,63}", key):
                raise ValueError("Invalid scope ID.")
            out[group][key] = validate(settings, scoped=True)
    if "previous" in data:
        out["previous"] = validated(data["previous"], history=False)
    return out


def path():
    file = Path.home() / ".sciplot/preferences.json"
    if (
        file.parent.is_symlink()
        or file.is_symlink()
        or file.exists()
        and (not file.is_file() or file.stat().st_size > 256 * 1024)
    ):
        raise ValueError("Use a regular local preference file.")
    return file


def personal():
    file = path()
    return validated(decode_json(file.read_bytes())) if file.exists() else empty()


def current(doc):
    return validated(doc.get("paper", {}).get("preferences", {}))


def active(store):
    return {k: store[k] for k in empty()}


def summary(doc):
    result = {}
    for name, store in (("personal", personal()), ("paper", current(doc))):
        result[name] = dict(active(store), can_undo="previous" in store)
    result["origins"] = {
        f["name"]: f["declaration"]["preference_origin"]
        for f in doc["figures"]
        if "preference_origin" in f["declaration"]
    }
    return result


def change(before, request):
    only_keys(request, {"level", "scope", "set", "action", "apply_to"})
    scope = request.get("scope", {})
    only_keys(scope, {"rule_id", "domain"})
    if len(scope) > 1:
        raise ValueError("Use a single domain or rule scope.")
    action = request.get("action", "set")
    data = deepcopy(active(before))
    if action == "undo":
        if "previous" not in before or scope or "set" in request:
            raise ValueError("No prior preferences or invalid undo.")
        data = deepcopy(before["previous"])
    elif action == "reset":
        if "set" in request or scope:
            raise ValueError("Reset a whole preference level.")
        data = empty()
    elif action == "set":
        settings = validate(request.get("set"), scoped=bool(scope))
        if not settings:
            raise ValueError("Supply a nonempty set of preferences.")
        dest = data["defaults"]
        if scope:
            field, key = next(iter(scope.items()))
            group = {"domain": "domains", "rule_id": "rules"}[field]
            if not isinstance(key, str) or key not in catalog()[group]:
                raise ValueError("Unknown preference scope.")
            dest = data[group].setdefault(key, {})
        dest.update(settings)
    else:
        raise ValueError("Use set, reset or undo.")
    if data == active(before) and not request.get("apply_to"):
        raise ValueError("No change to review.")
    if action != "undo":
        data["previous"] = active(before)
    return validated(data)


def merge(stores, rule):
    domain = next((k for k, ids in catalog()["domains"].items() if rule in ids), None)
    out = {}
    for group, name, suffix in (
        ("defaults", None, ""),
        ("domains", domain, f".domain.{domain}"),
        ("rules", rule, f".rule_id.{rule}"),
    ):
        for level, store in stores.items():
            entries = store[group] if group == "defaults" else store[group].get(name, {})
            out.update({k: (v, level + suffix) for k, v in entries.items()})
    return out


def explicit(view):
    result = set(view) & set(BOUNDS)
    if view.get("container", {}).get("frame_sides"):
        result.add("frame_closed")
    if "offset_fraction" in view.get("waterfall", {}):
        result.add("offset_fraction")
    if "points" in view.get("projection", {}):
        result.add("projection.points")
    if "error_color" in view.get("projection", {}):
        result.add("errorbar.color")
    return result


def style(view, fig, key, value):
    layers = view["layers"]
    marks = [m for layer in layers for m in layer["marks"]]
    if key == "frame_closed" and "coordinate" not in view and "media" not in view:
        view.setdefault("container", {})["frame_sides"] = dict(
            bottom=True, left=True, top=value, right=value
        )
        return True
    if key == "offset_fraction":
        if "waterfall" not in view:
            if view["rule_id"] != "dsc_offset_curve" or len(layers) < 2:
                return False
            view["waterfall"] = {}
            view.pop("display_stack", None)
            view["axes"][1].update(
                ticks=[], ticks_mode="fixed", ticks_visible=False, tick_labels_visible=False
            )
        view["waterfall"]["offset_fraction"] = value
        return True
    changed = False
    if key == "projection.points":
        from sciplot_core.rendering_contract.projection import specimen_style

        for layer in layers:
            if not layer["binding_id"].endswith(":replicates"):
                continue
            points = [m for m in layer["marks"] if m["type"] == "point"]
            boxes = [m for m in layer["marks"] if m["type"] == "boxplot"]
            if boxes:
                layer["marks"] = boxes
                if value:
                    layer["marks"].extend(
                        points
                        or [
                            dict(
                                id=f"{layer['id']}:point:{len(boxes)}",
                                type="point",
                                style=specimen_style(fig["spec"]["rendering_contract"]),
                            )
                        ]
                    )
            layer["visible"] = bool(value or boxes)
            changed = True
    for mark in marks:
        kind = mark["type"]
        if key == "line_width_pt" and kind == "line":
            mark["style"]["line_width_pt"] = value
        elif key == "errorbar.color" and kind == "errorbar":
            mark.pop("auto_contrast", None)
            mark["style"]["line_color"] = value
        elif key == "bar_panel_fraction" and kind == "bar":
            mark["panel_fraction"] = value
            mark["width_data"] = min(
                catalog()["bar_style"]["max_slot_fraction"], len(view["axes"][0]["ticks"]) * value
            )
        else:
            continue
        changed = True
    return changed


def materialize(fig, stores, definition=None, *, request=None):
    spec = fig["spec"]
    origins = deepcopy(fig.get("declaration", {}).get("preference_origin", {}))
    authored = {v["id"]: v for v in (definition or {}).get("views", [])}
    old_visibility = [layer.get("visible", True) for v in spec["views"] for layer in v["layers"]]
    for view in spec["views"]:
        name = view["id"].removeprefix("view:")
        if request:
            scope = request.get("scope", {})
            if scope.get("rule_id", view["rule_id"]) != view["rule_id"] or (
                "domain" in scope and view["rule_id"] not in catalog()["domains"][scope["domain"]]
            ):
                continue
        applied = origins.setdefault(name, {})
        for key in explicit(authored.get(name, {})):
            applied[key] = "panel"
        for key, (value, owner) in merge(stores, view["rule_id"]).items():
            if request and key not in request["set"]:
                continue
            if applied.get(key) == "panel" or key in PAPER:
                continue
            if key == "legend.frame_visible":
                guides = [
                    g
                    for g in spec["guides"]
                    if g.get("type") == "legend"
                    and g.get("view_id", g.get("anchor_view", spec["views"][0]["id"])) == view["id"]
                ]
                for guide in guides:
                    guide["style"]["frame_visible"] = value
                if guides:
                    applied[key] = owner
            elif style(view, fig, key, value):
                applied[key] = owner
        if not applied:
            origins.pop(name)
    if old_visibility != [
        layer.get("visible", True) for v in spec["views"] for layer in v["layers"]
    ]:
        for g in spec["guides"]:
            if g.get("scope") != "figure":
                continue
            policy = {k: g[k] for k in ("columns", "cell", "location") if k in g}
            if "cell" not in policy:
                policy["anchor_view"] = g["anchor_view"].removeprefix("view:")
            else:
                policy.pop("location", None)
            views = {v["id"].removeprefix("view:"): v for v in spec["views"]}
            rebuilt = view_graph._guide(views, fig["sample_contract"], policy)
            for key in ("order", "members", "labels", "layer_ids"):
                g[key] = rebuilt[key]
    if origins:
        fig.setdefault("declaration", {})["preference_origin"] = origins


def creation(doc, config):
    """Only creation reads local defaults. Existing panels are never re-resolved."""
    stores = dict(personal=personal(), paper=current(doc))
    chosen = merge(stores, None)
    origins = {}
    for key in PAPER:
        if key in config:
            origins[key] = "panel"
        elif not doc["figures"] and key in chosen and key not in doc.get("paper", {}):
            value, origins[key] = chosen[key]
            config[key] = value

    def before_fit(fig, definition):
        materialize(fig, stores, definition)
        if origins:
            fig.setdefault("declaration", {}).setdefault("preference_origin", {})["panel"] = origins

    return before_fit


@domains.scoped("doc", local=True)
def proposal(doc, request):
    level = request.get("level")
    if level not in ("paper", "personal"):
        raise ValueError("Use a personal or paper preference level.")
    stores = dict(personal=personal(), paper=current(doc))
    before = stores[level]
    after = stores[level] = change(before, request)
    if level == "paper":
        doc.setdefault("paper", dict(samples={}, units={}))["preferences"] = after
    selected = request.get("apply_to", [])
    panels = {f["name"]: f for f in doc["figures"]}
    if (
        not isinstance(selected, list)
        or len(set(selected)) != len(selected)
        or set(selected) - panels.keys()
    ):
        raise ValueError("Choose existing panels in apply_to.")
    if selected and (
        request.get("action", "set") != "set" or request.get("set", {}).keys() & PAPER
    ):
        raise ValueError("Use revise for a whole-paper journal or theme change.")
    for name in selected:
        fig = panels[name]
        old = deepcopy(fig)
        materialize(fig, stores, request=request)
        if fig != old:
            figure.fit(fig)
            fig["revision"] += 1
    return dict(
        level=level,
        scope=request.get("scope", {}),
        action=request.get("action", "set"),
        apply_to=selected,
        before=active(before),
        after=active(after),
        base=project.digest(before),
    )


def replace(path, raw):
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        staged = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


@contextmanager
def publication(proposal):
    """Compare under the same lock as publication and restore the old file on failure."""
    review = proposal.get("preference")
    if not review or review["level"] != "personal":
        yield
        return
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    with project.directory_lock(file.parent):
        prior = personal()
        if project.digest(prior) != review["base"]:
            raise project.Conflict("Personal preferences changed. Review again.")
        after = validated(review["after"], history=False)
        if review["action"] != "undo":
            after["previous"] = active(prior)
        backup = file.read_bytes() if file.exists() else None
        replace(file, project.encode(after))
        try:
            yield
        except BaseException:
            if backup is None:
                file.unlink(missing_ok=True)
            else:
                replace(file, backup)
            raise
