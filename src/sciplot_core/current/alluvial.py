"""Bind directed, measured flows without inferring or balancing missing mass."""

from .tables import index_for
from sciplot_core.plot_grammar.continuous import numeric

FIELDS = dict(
    source_node="x",
    target_node="target",
    value="y",
    stage_from="stage_from",
    stage_to="stage_to",
    group="group",
)


def settings(view):
    balanced = view.pop("allow_unbalanced_nodes", False)
    opacity = view.pop("fill_opacity", 0.38)
    labels = view.pop("node_labels", "value")
    if type(balanced) is not bool:
        raise ValueError("Use boolean allow_unbalanced_nodes.")
    if not numeric(opacity) or not 0 < opacity <= 0.42:
        raise ValueError("Choose fill_opacity in (0, 0.42].")
    if labels not in ("value", "percent"):
        raise ValueError("Choose value or percent for node_labels.")
    mapping = {key: view.pop(name) for name, key in FIELDS.items() if name in view}
    return mapping, dict(
        kind="alluvial_flow",
        allow_unbalanced_nodes=balanced,
        fill_opacity=opacity,
        node_labels=labels,
    )


def columns(headers, mapping, options):
    names = dict(mapping)
    for name, key in FIELDS.items():
        if key in ("x", "y", "target") or name in headers:
            names.setdefault(key, name)
    if ("stage_from" in names) != ("stage_to" in names):
        raise ValueError("Declare both stage_from and stage_to.")
    ids = {key: index_for(headers, name) for key, name in names.items()}
    return ids, set(ids) - {"y"}, dict(options)
