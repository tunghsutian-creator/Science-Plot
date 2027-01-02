"""Agent-Bench v7. Reconstruct the only legal panel edit from the accepted snapshot."""

from copy import deepcopy

from sciplot_core.current import project


def check_width(before, after, panel, target, width, *, added=()):
    """Compare every pre-existing panel, including all provenance and frozen data.

    The task specifies the address, width and any separately checked new panels.
    The submitted patch never decides what to ignore.
    """
    names = [f["name"] for f in before]
    if names.count(panel) != 1 or [f["name"] for f in after] != names + list(added):
        raise ValueError("Wrong panel set or order.")
    expected = deepcopy(before[names.index(panel)])
    expected["revision"] += 1
    for field in ("declaration", "spec"):
        [layer] = [
            layer
            for view in expected[field]["views"]
            for layer in view["layers"]
            if layer["id"] == target
        ]
        [line] = [mark for mark in layer["marks"] if mark["type"] == "line"]
        line["style"]["line_width_pt"] = width
    origins = expected["declaration"].setdefault("preference_origin", {})
    origins.setdefault(target, {})["line_width_pt"] = "panel"
    for old, candidate in zip(before, after[: len(before)], strict=True):
        wanted = expected if old["name"] == panel else old
        if project.encode(candidate) != project.encode(wanted):
            raise ValueError(f"Unrequested change or missing local width in {old['name']}.")
