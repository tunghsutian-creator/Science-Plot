"""Closed preference vocabulary, human review and one-time materialization."""

from sciplot_core.rendering_contract.projection import marker_radius
from contextlib import contextmanager
from copy import deepcopy
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from sciplot_core.current import project, figure, view_graph, strokes
from sciplot_core.current.paper_style import mark_style
from sciplot_core.current.prepare import only_keys
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.rendering_contract import domains, journals, palettes
from sciplot_core.rendering_contract.quantities import catalog
from sciplot_core.rendering_contract.profiles import BUILTINS

BOUNDS = {
    "line_width_pt": 8,
    "line.opacity": 1,
    "marker.size_pt": 12,
    "marker_diameter_pt": 24,
    "bar_panel_fraction": 0.4,
    "bar.fill_opacity": 0.45,
    "box.cap_fraction": 1,
    "errorbar.width_pt": 4,
    "offset_fraction": 10,
}
SWITCHES = {
    "frame_closed",
    "projection.points",
    "legend.frame_visible",
    "y_axis.ticks_visible",
    "y_axis.label_visible",
    "axis.minor_ticks_visible",
    "inset.frame_closed",
}
CHOICES = {
    "journal": journals.PROFILES,
    "theme": BUILTINS,
    "palette": palettes.CATEGORICAL.keys() | palettes.ORDERED.keys(),
    "marks": {"line", "point_line", "point"},
    "legend.location": {"inside-best", "top-left", "top-right", "bottom-left", "bottom-right"},
    "inset.background": {"transparent", "white"},
}
PAPER = {"journal", "theme", "palette"}
# Create marks and projections before styling them, regardless of JSON key order.
ORDER = ("marks", "projection.points", "offset_fraction", "frame_closed", "inset.frame_closed")
MARK_STYLE = {
    "line_width_pt": ({"line", "stick"}, "line_width_pt"),
    "line.opacity": ({"line"}, "line_opacity"),
    "marker.size_pt": ({"point"}, "marker_size_pt"),
    "marker_diameter_pt": ({"point"}, "marker_size_pt"),
    "bar.fill_opacity": ({"bar", "polygon"}, "fill_opacity"),
    "box.cap_fraction": ({"boxplot"}, "cap_fraction"),
    "errorbar.width_pt": ({"errorbar"}, "line_width_pt"),
    "errorbar.color": ({"errorbar"}, "line_color"),
}


def empty():
    return dict(defaults={}, domains={}, rules={})


def validate(settings, *, scoped=False):
    if not isinstance(settings, dict):
        raise ValueError("Supply named preferences.")
    for key, value in settings.items():
        if key in PAPER and scoped:
            raise ValueError("Journal, theme and palette are paper defaults.")
        if key in BOUNDS:
            valid = (
                type(value) in (float, int)
                and 0 <= value <= BOUNDS[key]
                and (value > 0 or key == "bar.fill_opacity")
                and math.isfinite(value)
            )
        elif key in SWITCHES:
            valid = type(value) is bool
        elif key == "errorbar.color":
            valid = isinstance(value, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", value)
        elif key == "marker.thin_factor":
            valid = value == "auto" or type(value) is int and value >= 1
        elif key == "palette" and isinstance(value, list):
            palettes.swatches(value)
            continue
        elif key in CHOICES:
            valid = isinstance(value, str) and value in CHOICES[key]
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
            # Legacy radius and current outer diameter govern the same channel.
            if "marker.size_pt" in entries:
                out.pop("marker_diameter_pt", None)
            out.update({k: (v, level + suffix) for k, v in entries.items()})
            if "marker_diameter_pt" in entries:
                out.pop("marker.size_pt", None)
    return out


def explicit(view):
    result = set(view) & (set(BOUNDS) | {"marks"})
    if "line_only" in view:
        result.add("marks")
    if "marker_size_pt" in view:
        result.add("marker.size_pt")
    if "marker_every" in view:
        result.add("marker.thin_factor")
    if view.get("container", {}).get("frame_sides"):
        result.update({"frame_closed", "inset.frame_closed"})
    if "background" in view.get("container", {}):
        result.add("inset.background")
    if "offset_fraction" in view.get("waterfall", {}):
        result.add("offset_fraction")
    if "points" in view.get("projection", {}):
        result.add("projection.points")
    if "error_color" in view.get("projection", {}):
        result.add("errorbar.color")
    for side, axis in view.get("axes", {}).items():
        if side in ("tick_direction", "grid_lines"):
            continue
        if "minor_ticks_visible" in axis:
            result.add("axis.minor_ticks_visible")
        if side in {"y", "left"}:
            if axis.keys() & {"ticks_visible", "tick_labels_visible"}:
                result.add("y_axis.ticks_visible")
            if "label_visible" in axis:
                result.add("y_axis.label_visible")
    return result


def explicit_layers(view, definition, origins):
    """Tie authored mark properties to the resolved layer, including custom IDs."""
    by_binding = {entry["binding_id"]: entry for entry in definition.get("layers", [])}
    for layer in view["layers"]:
        entry = by_binding.get(layer["binding_id"], {})
        marks = entry.get("marks")
        if not marks:
            continue
        fields = set()
        if entry.get("role") != "data" and view["rule_id"] != "geometry":
            fields.add("marks")
        for mark in marks if isinstance(marks, list) else [marks]:
            if not isinstance(mark, dict):
                continue
            style = mark.get("style", {})
            if "marker_thin_factor" in style:
                fields.add("marker.thin_factor")
            for key, (types, field) in MARK_STYLE.items():
                if mark["type"] in types and field in style:
                    fields.add(key)
        if fields:
            origins.setdefault(layer["id"], {}).update(dict.fromkeys(sorted(fields), "panel"))


def curve_style(view, fig, value, origins):
    """Only quantitative XY measurements may change form. Keep intervals and identities."""
    rule = catalog()["rules"].get(view["rule_id"])
    if (
        not rule
        or rule.get("x") == "category"
        or rule.get("y") == "category"
        or rule.get("marks", "line") not in {"line", "point", "point_line"}
        or {"coordinate", "waterfall", "display_stack", "trajectory", "media"} & view.keys()
    ):
        return False
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    changed = False
    kinds = ["line", "point"] if value == "point_line" else [value]
    for layer in view["layers"]:
        local = origins.get(layer["id"], {})
        if local.get("marks") == "panel" or any(
            strokes.owns(local, key) and kind not in kinds
            for key, kind in (
                ("line_width_pt", "line"),
                ("marker_diameter_pt", "point"),
                ("marker_line_width_pt", "point"),
            )
        ):
            continue
        if layer["role"] != "measurement" or sources[layer["dataset_id"]].get("series_role") in {
            "masked",
            "flagged",
            "baseline",
            "reference",
        }:
            continue
        marks = layer["marks"]
        old = {m["type"]: m for m in marks if m["type"] in {"line", "point"}}
        if not old:
            continue
        pair = []
        for index, kind in enumerate(kinds):
            mark = old.get(kind)
            if mark is None:
                style = (
                    mark_style(
                        kind,
                        fig["sample_contract"][layer["sample_id"]],
                        fig["spec"]["rendering_contract"],
                        layer,
                    )
                    if layer.get("sample_id") in fig["sample_contract"]
                    else {}
                )
                mark = dict(type=kind, id=f"{layer['id']}:{kind}:{index}", style=style)
            if kind == "point":
                if value == "point":
                    mark["style"].pop("marker_density", None)
                    mark["style"]["marker_thin_factor"] = 1
                elif "line" not in old or "point" not in old:
                    mark["style"].update(marker_density="physical", marker_thin_factor=1)
            pair.append(mark)
        layer["marks"] = (
            [m for m in marks if m["type"] == "band"]
            + pair
            + [m for m in marks if m["type"] not in {"line", "point", "band"}]
        )
        changed = True
    return changed


def style(view, fig, key, value, origins=None):
    if origins is None:
        origins = fig.get("declaration", {}).get("preference_origin", {})
    layers = [
        layer for layer in view["layers"] if not strokes.owns(origins.get(layer["id"], {}), key)
    ]
    inset = "parent_view" in view.get("placement", {})
    if key == "marks":
        return curve_style(view, fig, value, origins)
    if key == "inset.background" and inset:
        view.setdefault("container", {})["background"] = "canvas" if value == "white" else value
        return True
    if (
        key in {"frame_closed", "inset.frame_closed"}
        and (key == "frame_closed" or inset)
        and "coordinate" not in view
        and "media" not in view
    ):
        view.setdefault("container", {})["frame_sides"] = dict(
            bottom=True, left=True, top=value, right=value
        )
        return True
    if key.startswith(("axis.", "y_axis.")) and not {"coordinate", "media"} & view.keys():
        changed = False
        for axis in view["axes"]:
            if key == "axis.minor_ticks_visible":
                axis["style"]["minor_ticks_visible"] = value
            elif axis["side"] != "left":
                continue
            elif key == "y_axis.label_visible":
                axis["label_visible"] = value
            elif "waterfall" not in view:
                axis.update(ticks_visible=value, tick_labels_visible=value)
                if value and not axis["ticks"]:
                    axis["ticks_mode"] = "automatic"
            else:
                continue
            changed = True
        return changed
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
        from sciplot_core.current.authoring import box_points
        from sciplot_core.rendering_contract.projection import specimen_style

        for layer in layers:
            points = [m for m in layer["marks"] if m["type"] == "point"]
            boxes = [m for m in layer["marks"] if m["type"] == "boxplot"]
            if not boxes and not layer["binding_id"].endswith(":replicates"):
                continue
            if boxes:
                if value and not points:
                    binding = fig["spec"]["rendering_contract"]
                    ink = specimen_style(binding)
                    if layer.get("sample_id") in fig["sample_contract"]:
                        ink.update(
                            mark_style(
                                "point", fig["sample_contract"][layer["sample_id"]], binding, layer
                            )
                        )
                    layer["marks"].append(
                        dict(id=f"{layer['id']}:point:{len(boxes)}", type="point", style=ink)
                    )
                    box_points(layer, fig["datasets"], binding)
                elif not value:
                    layer["marks"] = [m for m in layer["marks"] if m["type"] != "point"]
            layer["visible"] = bool(value or boxes)
            changed = True
    for layer in layers:
        types = {m["type"] for m in layer["marks"]}
        for mark in layer["marks"]:
            kind = mark["type"]
            if key in MARK_STYLE and kind in MARK_STYLE[key][0]:
                if key == "errorbar.color":
                    mark.pop("auto_contrast", None)
                mark["style"][MARK_STYLE[key][1]] = (
                    marker_radius(value, mark["style"], fig["spec"]["rendering_contract"])
                    if key == "marker_diameter_pt"
                    else value
                )
            elif key == "marker.thin_factor" and kind == "point" and "line" in types:
                mark["style"].pop("marker_density", None)
                if value == "auto":
                    mark["style"].update(marker_density="physical", marker_thin_factor=1)
                else:
                    mark["style"]["marker_thin_factor"] = value
            elif key == "bar_panel_fraction" and kind == "bar":
                mark.pop("width_policy", None)
                mark["panel_fraction"] = value
                mark["width_data"] = min(
                    catalog()["bar_style"]["max_slot_fraction"],
                    len(view["axes"][0]["ticks"]) * value,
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
        layer_request = authored.get(name, {})
        # A zoom has no independent layer definitions at creation.
        while "zoom" in layer_request:
            layer_request = authored[layer_request["zoom"]["view"]]
        explicit_layers(view, layer_request, origins)
        for key in explicit(authored.get(name, {})):
            applied[key] = "panel"
        choices = merge(stores, view["rule_id"])
        for key in dict.fromkeys((*ORDER, *choices)):
            if key not in choices:
                continue
            value, owner = choices[key]
            if request and key not in request["set"]:
                continue
            if strokes.owns(applied, key) or key in PAPER:
                continue
            if (
                key == "frame_closed"
                and "parent_view" in view.get("placement", {})
                and "inset.frame_closed" in choices
            ):
                continue
            if key.startswith("legend."):
                guides = [
                    g
                    for g in spec["guides"]
                    if g.get("type") == "legend"
                    and g.get("view_id", g.get("anchor_view", spec["views"][0]["id"])) == view["id"]
                ]
                for guide in guides:
                    if key == "legend.location":
                        if guide.get("scope") == "figure" or "parent_view" in view.get(
                            "placement", {}
                        ):
                            continue
                        guide["location"] = value
                    else:
                        guide["style"]["frame_visible"] = value
                    applied[key] = owner
            elif style(view, fig, key, value, origins):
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
        raise ValueError("Use a whole-paper proposal to change journal, theme or palette.")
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
