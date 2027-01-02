"""Compare actual native output, frozen evidence and resolved layouts of local edits."""

from io import BytesIO
from PIL import Image, ImageChops

from sciplot_core.current import addresses, figure, project
from .composer import positions


def boxes(before, after, mm):
    """Union changed pixels in nearby tiles. Measure boxes in the candidate's mm."""
    with Image.open(BytesIO(before)) as a, Image.open(BytesIO(after)) as b:
        if a.size != b.size:
            return [[0, 0, *mm]]
        diff = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
    if not diff.getbbox():
        return []
    w, h = diff.size
    dx, dy = mm[0] / w, mm[1] / h
    tile = max(8, round(3 / dx))
    clusters = []
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            rect = diff.crop((x, y, min(w, x + tile), min(h, y + tile))).getbbox()
            if not rect:
                continue
            left, top, right, bottom = rect
            rect = [x + left, y + top, x + right, y + bottom]
            for group in list(clusters):
                if (
                    rect[2] + tile < group[0]
                    or group[2] + tile < rect[0]
                    or rect[3] + tile < group[1]
                    or group[3] + tile < rect[1]
                ):
                    continue
                clusters.remove(group)
                rect = [
                    min(group[0], rect[0]),
                    min(group[1], rect[1]),
                    max(group[2], rect[2]),
                    max(group[3], rect[3]),
                ]
            clusters.append(rect)
    return [
        [round(x * dx, 4), round(y * dy, 4), round((r - x) * dx, 4), round((b - y) * dy, 4)]
        for x, y, r, b in clusters
    ]


def snapshot(fig, *, resizing=False):
    ir = figure.compile_plot(fig)
    scales = {s["id"]: s for s in ir["scales"]}
    geometry = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
    domains = {}
    layers = {}
    origins = fig["declaration"].get("preference_origin", {})
    for view in ir["views"]:
        for axis in view["axes"]:
            scale = scales[axis["scale_id"]]
            domains[axis["id"]] = dict(
                domain=scale["domain"],
                transform=scale["transform"],
                direction=scale["direction"],
                ticks=axis["ticks"],
                labels=axis.get("tick_labels"),
            )
        for layer in view["layers"]:
            if layer["role"] != "guide":
                layers[layer["id"]] = project.digest(
                    [
                        layer,
                        origins.get(layer["id"]),
                        # An explicit resize reports its plot rectangle once per view.
                        None if resizing else geometry[view["id"]],
                        [domains[a["id"]] for a in view["axes"]],
                    ]
                )
    return geometry, domains, layers


def compare_data(before, after, authorized):
    initial = before["declaration"]["bindings"]
    candidate = after["declaration"]["bindings"]
    if any(candidate[k] != initial[k] for k in candidate.keys() & initial.keys()):
        raise ValueError("Frozen bindings changed. Use revise or replace.")
    for field in ("bindings", "datasets"):
        for key in before[field].keys() & after[field].keys():
            if project.digest(before[field][key]) != project.digest(after[field][key]):
                raise ValueError("Frozen data changed. Use revise or replace.")

    def evidence(fig, view):
        return {
            entry["id"]: project.digest(fig["datasets"][entry["dataset_id"]])
            for entry in view["layers"]
        }

    current = {v["id"]: v for v in after["spec"]["views"]}
    data = {}
    for view in before["spec"]["views"]:
        key = view["id"]
        left = evidence(before, view)
        right = evidence(after, current[key]) if key in current else {}
        if key not in authorized and any(
            left[k] != right.get(k) for k in left if k not in authorized
        ):
            raise ValueError("Unauthorised view data changed. Use revise or replace.")
        data[key] = dict(before=project.digest(left), after=project.digest(right))
    return data


def changes(old, new, path=""):
    if old == new:
        return
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            yield from changes(old.get(key), new.get(key), f"{path}.{key}".strip("."))
    elif (
        path.endswith("marks")
        and isinstance(old, list)
        and isinstance(new, list)
        and len(old) == len(new)
    ):
        for a, b in zip(old, new, strict=True):
            yield from changes(a, b, f"{path}.{b['type']}")
    else:
        yield dict(property=path or "object", before=old, after=new)


def _ownership(before, after, target, edits):
    """Report a new local pen even when its stored width was already identical."""
    old = before["declaration"].get("preference_origin", {})
    new = after["declaration"].get("preference_origin", {})
    view = target.split(":")[1]
    for key in sorted(old.get(target, {}).keys() | new.get(target, {}).keys()):
        left, right = old.get(target, {}).get(key), new.get(target, {}).get(key)
        if left == right:
            continue
        field = {
            "line_width_pt": "line_width_pt",
            "marker.size_pt": "marker_size_pt",
            "marker_diameter_pt": "marker_size_pt",
            "marker_line_width_pt": "marker_line_width_pt",
        }.get(key)
        if field and not any(d["property"].endswith(".style." + field) for d in edits):
            yield dict(
                target=target,
                property="preference_origin." + key,
                before=left or old.get(view, {}).get(key),
                after=right or new.get(view, {}).get(key),
            )


def proof(before, after, authorized, grid, new_grid, old_png, new_png):
    data = compare_data(before, after, authorized)
    main = data.get("view:main", next(iter(data.values())))
    resizing = "panel" in authorized and before["spec"]["layout"] != after["spec"]["layout"]
    g0, a0, l0 = snapshot(before, resizing=resizing)
    g1, a1, l1 = snapshot(after, resizing=resizing)
    old = addresses.catalog(before["declaration"])
    new = addresses.catalog(after["declaration"])
    modified = []
    drift = []
    for target in sorted(old.keys() | new.keys()):
        left, right = old.get(target), new.get(target)
        if target.startswith("view:") and left and right:
            left, right = (
                {
                    k: v
                    for k, v in obj.items()
                    if k not in {"axes", "layers", "decorations", "bindings"}
                }
                for obj in (left, right)
            )
        if (
            target.startswith("axis:")
            and target in a0
            and target in a1
            and a0[target] != a1[target]
        ):
            modified.append(
                dict(target=target, property="resolved_axis", before=a0[target], after=a1[target])
            )
        edits = [dict(target=target, **delta) for delta in changes(left, right)]
        modified.extend(edits)
        if target.startswith("layer:") and left and right:
            modified.extend(_ownership(before, after, target, edits))
        if target in g0 and target in g1 and g0[target] != g1[target]:
            modified.append(
                dict(
                    target=target,
                    property="plot_mm",
                    before=g0[target],
                    after=g1[target],
                    delta_mm=[round(v - u, 6) for u, v in zip(g0[target], g1[target], strict=True)],
                )
            )
    checks = {}

    def check(name, left, right, excluded):
        checked = [key for key in left if not excluded(key)]
        unequal = [key for key in checked if left[key] != right.get(key)]
        for key in unequal:
            drift.append(dict(target=key, check=name, before=left[key], after=right.get(key)))
        checks[name] = dict(matched=len(checked) - len(unequal), total=len(checked))
        return not unequal

    def excluded(key):
        return key in authorized or "view:" + key.split(":")[1] in authorized

    changed_views = {
        key.split(":")[1]
        for key in authorized
        if key.startswith(("layer:", "axis:", "view:", "decoration:"))
    }
    prior = positions(grid)[before["name"]]
    current = positions(new_grid)[after["name"]]
    preserved = dict(
        main_view_data=main["before"] == main["after"],
        untouched_axes_domains=check(
            "domains", a0, a1, lambda k: k in authorized or "view:" + k.split(":")[1] not in g1
        ),
        untouched_layers=check(
            "layers",
            l0,
            l1,
            lambda k: (
                excluded(k)
                or any(a.startswith("axis:" + k.split(":")[1] + ":") for a in authorized)
            ),
        ),
        untouched_views=check("views", g0, g1, lambda k: k in authorized or k[5:] in changed_views),
        plate_position=prior == current,
    )
    if prior != current:
        # Only an explicit physical resize may release this panel's slot.
        resized = resizing and any(
            before["spec"]["layout"][k] != after["spec"]["layout"][k]
            for k in ("width_mm", "height_mm")
        )
        if not resized or not prior[3] or current != (*prior[:3], None, prior[4]):
            raise ValueError("An adjust cannot change a plate position.")
    mm = [after["spec"]["layout"][k] for k in ("width_mm", "height_mm")]
    return dict(
        authorized_targets=sorted(authorized),
        modified=modified,
        preserved=preserved,
        checks=checks,
        data_sha256=data,
        unexpected_drift=drift,
        highlight_boxes_mm=boxes(old_png, new_png, mm),
        panel_mm=mm,
    )


def compact(report):
    """Project the sealed proof for MCP. The workbench reads the original report."""
    modified = []
    declared = {(d["target"], d["property"]) for d in report["modified"]}
    for delta in report["modified"]:
        target, prop = delta["target"], delta["property"]
        if prop == "object":
            # Structural edits already name every affected object in the catalog.
            modified.append(
                dict(target=target, property="added" if delta["before"] is None else "removed")
            )
        elif prop == "resolved_axis":
            # Limits live on scales, not axes. Preserve real changes even for auto ticks.
            for field in ("domain", "ticks", "labels", "direction", "transform"):
                key = {"domain": "limits", "labels": "tick_labels"}.get(field, field)
                left, right = delta["before"][field], delta["after"][field]
                if left != right and (target, key) not in declared:
                    modified.append(dict(target=target, property=key, before=left, after=right))
        elif prop == "marks.bar.width_data" and (target, "marks.bar.panel_fraction") in declared:
            continue
        else:
            modified.append(delta)
    checks = report["checks"]
    preserved = dict(
        data_unchanged=all(v["before"] == v["after"] for v in report["data_sha256"].values())
        and not any(
            d["property"] in ("added", "removed") and d["target"].startswith("layer:")
            for d in modified
        ),
        plate="identical" if report["preserved"]["plate_position"] else "changed",
    )
    for key, counts in checks.items():
        preserved["axes" if key == "domains" else key] = f"{counts['matched']}/{counts['total']}"
    result = dict(modified=modified, preserved=preserved)
    if report["unexpected_drift"]:
        result["unexpected_drift"] = report["unexpected_drift"]
    return result
