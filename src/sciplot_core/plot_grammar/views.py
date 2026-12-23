"""Identity-based traversal of logical views and immutable observation bindings."""


def ownership(spec, target):
    for view in spec["views"]:
        if target == view["id"] or any(
            target == obj["id"] for obj in (*view["axes"], *view["layers"])
        ):
            return view
    raise ValueError(f"No view owns {target!r}.")


def sole_view(spec):
    """Reject ambiguous shortcuts. Callers with a target must resolve its owner."""
    if len(spec["views"]) != 1:
        raise ValueError("Select a view explicitly for this operation.")
    (view,) = spec["views"]
    return view


def layers(spec):
    for view in spec["views"]:
        for layer in view["layers"]:
            if layer["role"] != "guide":
                yield layer


def sources_by_id(fig):
    result = {s["dataset_id"]: s for s in fig["sources"]}
    if len(result) != len(fig["sources"]) or result.keys() != fig["datasets"].keys():
        raise ValueError("Source identities must match stored datasets exactly.")
    return result


def bound_layers(fig):
    sources = sources_by_id(fig)
    for layer in layers(fig["spec"]):
        source = sources.get(layer["dataset_id"])
        if source is None or layer["binding_id"] != source["binding_id"]:
            raise ValueError("Layer binding does not match its prepared source.")
        yield layer, source


def unique_bindings(fig):
    seen = set()
    for layer, source in bound_layers(fig):
        key = layer["dataset_id"]
        if key not in seen:
            seen.add(key)
            yield layer, source
