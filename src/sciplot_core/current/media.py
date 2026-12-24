"""Freeze asset bytes once. Positions refer to the oriented image, origin at top left."""

from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from sciplot_core.foundation.media import inspect, MAX_FILE
from sciplot_core.plot_grammar.authoring import single_view_figure
from .prepare import only_keys
from .tables import ScopedSource


def freeze(key, raw, cache, resources):
    only_keys(raw, {"source", "sha256", "calibration", "provenance"})
    path = Path(raw["source"]).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError("Supply a regular image.")
    handle = ("asset", path)
    if handle not in cache:
        with path.open("rb") as stream:
            data = stream.read(MAX_FILE + 1)
        info = inspect(data)
        cache[handle] = sha256(data).hexdigest(), info, b64encode(data).decode("ascii")
    checksum, info, encoded = cache[handle]
    if raw.get("sha256", checksum) != checksum:
        raise ValueError("Source media SHA-256 mismatch.")
    resources[checksum] = encoded
    metadata = dict(
        asset_id=key,
        sha256=checksum,
        intrinsic=info,
        file=path.name,
        **{k: raw[k] for k in ("provenance", "calibration") if k in raw},
    )
    source = raw["source"]
    if isinstance(source, ScopedSource):
        metadata["relative_path"] = source.path.relative_to(source.root).as_posix()
    return metadata


def component(options, asset, contract):
    from .figure import axis_pair

    only_keys(
        options,
        {
            "id",
            "kind",
            "asset_id",
            "bindings",
            "placement",
            "panel_label",
            "width_mm",
            "height_mm",
            "annotations",
            "scale_bar",
            "container",
        },
    )
    if options.get("kind") != "media_view" or options.get("asset_id") != asset["asset_id"]:
        raise ValueError("A media view must name its asset.")
    key = asset["asset_id"]
    asset = dict(asset)
    relative = asset.pop("relative_path", None)
    media = dict(
        asset,
        **{
            k: options[k]
            for k in ("width_mm", "height_mm", "scale_bar", "annotations")
            if k in options
        },
    )
    if "scale_bar" in media:
        calibration = asset.get("calibration")
        if (
            not calibration
            or not calibration["evidence"].strip()
            or calibration["unit"] != media["scale_bar"]["unit"]
        ):
            raise ValueError("A scale bar requires matching, documented sample calibration.")
    layer = dict(
        id="layer:" + key,
        dataset_id=key,
        binding_id=key,
        role="media",
        marks=[],
        visible=True,
        style={},
        z_order=0,
        x_scale="scale:x",
        y_scale="scale:y",
        mappings=dict(x="x", y="y"),
        mapping_semantics=dict(x="image_width", y="image_height"),
        label=key,
        legend=dict(visible=False, label=key),
    )
    columns = {
        k: dict(unit="", label=layer["mapping_semantics"][k], values=[0, n])
        for k, n in zip("xy", asset["intrinsic"]["size"], strict=True)
    }
    # Intrinsic bounds are metadata, never sample observations.
    ref = dict(
        source_id=key,
        sha256=asset["sha256"],
        column_indices={},
        rows=[],
        table_selection=dict(sheet=None, header_rows=[0], data_start_row=0, data_end_row=0),
    )
    ds = dict(id=key, columns=columns, provenance=dict(sources=[ref], transforms=[]))
    src = dict(
        dataset_id=key,
        binding_id=key,
        file=asset["file"],
        sample=key,
        y_quantity="image_height",
        media=asset,
    )
    if relative is not None:
        src["relative_path"] = relative
    scales, axes = [], []
    for k, col in columns.items():
        axis_options = dict(
            scale="linear",
            unit="",
            quantity=col["label"],
            label=col["label"],
            direction="ascending",
        )
        s, a = axis_pair(k, axis_options, [columns], {}, [], {})
        lo, hi = col["values"]
        s.update(
            domain=[lo, hi],
            domain_rule=dict(
                minimum=dict(mode="fixed", value=lo), maximum=dict(mode="fixed", value=hi)
            ),
        )
        a.update(visible=False, label_visible=False, ticks_visible=False, tick_labels_visible=False)
        scales.append(s)
        axes.append(a)
    spec = single_view_figure(scales=scales, axes=axes, layers=[layer], guides=[], binding=contract)
    (view,) = spec["views"]
    view.update(
        media=media,
        container={
            "frame_sides": dict.fromkeys(["left", "right", "bottom", "top"], False),
            **options.get("container", {}),
        },
    )
    return dict(spec=spec, datasets={key: ds}, sources=[src], rule_id="media_view")


def restore(project):
    from sciplot_core.foundation.media import checked

    resources = project.get("paper", {}).pop("embedded_assets", {})
    used = set()
    for fig in project["figures"]:
        spec = fig["spec"]
        if "resources" in spec:
            raise ValueError("Media bytes must be stored in the shared asset pool.")
        for v in spec["views"]:
            if media := v.get("media"):
                key = media["sha256"]
                if key not in resources:
                    raise ValueError("Missing embedded media.")
                checked(resources[key], media)
                used.add(key)
                spec.setdefault("resources", {})[key] = resources[key]
    if used != resources.keys():
        raise ValueError("Unreferenced embedded media.")


def manifest(ir):
    boxes = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
    for view in ir["views"]:
        if not (m := view.get("media")):
            continue
        box = boxes[view["id"]]
        w, h = m["intrinsic"]["size"]
        item = dict(
            view_id=view["id"],
            asset_id=m["asset_id"],
            sha256=m["sha256"],
            content_mm=box,
            **m["intrinsic"],
        )
        if item["format"] != "SVG":
            item["effective_dpi"] = min(w / box[2], h / box[3]) * 25.4
        if bar := m.get("scale_bar"):
            item["scale_length_mm"] = (
                bar["length"] / m["calibration"]["units_per_pixel"] * box[2] / w
            )
        yield item
