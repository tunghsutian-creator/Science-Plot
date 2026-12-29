"""Project context guides only after the physical domains are fixed."""

from sciplot_core.rendering_contract.registry import ink, unified
from copy import deepcopy


def context(views, binding=None):
    width = ink(binding, "guide.line_width_pt", 0.55)
    sources = [
        layer
        for v in views
        if "facet_strip" in v
        for layer in v["layers"]
        if layer.get("visible", True)
    ]
    for view in views:
        if not view.get("facet_strip", {}).get("context_traces"):
            continue
        foreground = view["layers"][0]
        for i, source in enumerate(sources):
            if any(source[d + "_scale"] != foreground[d + "_scale"] for d in "xy"):
                raise ValueError("Facet context traces require both shared scales.")
            guide = deepcopy(source)
            key = "context:" + view["id"].split(":")[-1] + ":" + str(i)
            guide.update(id=key, role="guide", z_order=-i - 1, legend=dict(visible=False, label=""))
            for j, mark in enumerate(guide["marks"]):
                mark["id"] = f"{key}:{j}"
                if mark["type"] == "line":
                    mark["style"].update(line_color="#D5D8DE", line_width_pt=width)
                elif mark["type"] == "point":
                    mark["style"].update(
                        marker_color="#D5D8DE",
                        marker_fill_color="#D5D8DE",
                        marker_line_width_pt=width,
                    )
                    if unified(binding):
                        mark["style"]["marker_size_pt"] = (
                            ink(binding, "marker.diameter_pt", 0) - width
                        ) / 2
                else:
                    raise ValueError("Only line and point facets support context traces.")
            view["layers"].append(guide)
