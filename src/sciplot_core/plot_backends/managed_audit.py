"""Exact native numerical audit and closed-state comparison against resolved IR."""

from decimal import Decimal
import re
import math
from typing import Any


def _value(value: Any) -> Any:
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, (tuple, list)):
        return [_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _value(item) for key, item in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        return {"nonfinite": str(value)}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def native_state(loaded: Any) -> dict[str, Any]:
    nodes: dict[str, Any] = {}
    bindings: dict[str, Any] = {}

    def normalized(item: Any, value: Any) -> Any:
        if str(getattr(item, "typename", "")).startswith("distance") and isinstance(value, str):
            match = re.fullmatch(r"([+\-]?[\d.]+(?:[eE][+\-]?\d+)?)(pt|mm|cm|in)", value)
            if match:
                return f"{Decimal(match.group(1)).normalize():f}{match.group(2)}"
        return _value(value)

    def settings(group: Any, prefix: str = "") -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name, item in group.setdict.items():
            path = f"{prefix}/{name}" if prefix else name
            if hasattr(item, "setdict"):
                result.update(settings(item, path))
            else:
                try:
                    result[path] = normalized(item, item.get())
                except ValueError:
                    # Some unused upstream stylesheet aliases point at settings
                    # absent from that widget type. Preserve the alias itself.
                    result[path] = {
                        "unresolved_alias": str(getattr(item, "relpath", "")),
                        "value": _value(getattr(item, "_val", None)),
                    }
                if item.isReference():
                    ref = item.getReference()
                    bindings[f"{group_path}/{path}"] = {
                        "kind": type(ref).__name__,
                        "paths": ref.getPaths(),
                    }
                elif getattr(item, "relpath", None) is not None:
                    bindings[f"{group_path}/{path}"] = {"kind": "forward", "path": item.relpath}
        return result

    group_path = ""

    def collect(path: str, widget: Any) -> None:
        nonlocal group_path
        group_path = str(path)
        nodes[str(path)] = {
            "type": str(widget.typename),
            "settings": settings(widget.settings),
            "children": [child.name for child in widget.children],
        }

    loaded.walkNodes(collect, nodetypes=("widget",))
    datasets = {
        name: {
            "class": f"{type(data).__module__}.{type(data).__name__}",
            "linked": getattr(data, "linked", None) is not None,
            "tags": sorted(getattr(data, "tags", set())),
            "dimensions": int(data.dimensions),
            "data": _value(data.data),
            "serr": _value(getattr(data, "serr", None)),
            "perr": _value(getattr(data, "perr", None)),
            "nerr": _value(getattr(data, "nerr", None)),
            **({"centres": _value(data.getPixelCentres())} if int(data.dimensions) == 2 else {}),
        }
        for name, data in loaded.data.items()
    }
    return {
        "widgets": nodes,
        "setting_bindings": bindings,
        "datasets": datasets,
        "customs": {
            name: _value(getattr(loaded.evaluate, name))
            for name in ("def_imports", "def_definitions", "def_colors", "def_colormaps")
        },
    }
