"""A small, read-only XY preview of the newest archived drawing."""

from hashlib import sha256
import math
from pathlib import Path
import zlib

from sciplot_core.current import project
from sciplot_core.rendering_contract.quantities import canonical_unit, header
from . import archive

_MAX_BYTES = 2 * 1024 * 1024
_MAX_POINTS = 20_000


def _verified(folder, item):
    # As in the local document viewer, pin every directory and reject links.
    from .local import _open

    with _open(folder / item["path"]) as (stream, info):
        if info.st_size > _MAX_BYTES:
            raise ValueError("Large attachment")
        blob = stream.read(info.st_size + 1)
    if len(blob) != info.st_size or sha256(blob).hexdigest() != item["sha256"]:
        raise ValueError("Changed attachment")
    return blob


def _figure(blob):
    # The editor allows 256 MiB. Bound inflation *before* the normal reader
    # verifies the project checksum, strict JSON and embedded script hashes.
    if not blob.startswith(project.MAGIC):
        raise ValueError("Unknown project format")
    compressed = blob[len(project.MAGIC) + sha256().digest_size :]
    reader = zlib.decompressobj()
    if (
        len(reader.decompress(compressed, _MAX_BYTES + 1)) > _MAX_BYTES
        or not reader.eof
    ):
        raise ValueError("Large or incomplete project")
    doc, _ = project.unpack(blob)
    (figure,) = doc["figures"]
    return figure


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError("Invalid chart label")
    value.encode("utf-8")
    return value


def _number(value):
    # JSON values are consumed as binary64 in the browser.
    if type(value) is int:
        return abs(value) < 2**53
    return type(value) is float and math.isfinite(value)


def _column(role, layer, column, scales, axes):
    key = layer[role + "_scale"]
    scale = scales[key]
    unit = column["unit"]
    if (
        scale["dimension"] != role
        or scale["transform"] != "linear"
        or scale["direction"] != "ascending"
        or scale["quantity"] == "category"
        or scale["quantity"] != layer["mapping_semantics"][role]
        or not isinstance(unit, str)
        or scale["unit"] != unit
        or axes[key]["side"] != ("bottom" if role == "x" else "left")
        or axes[key]["visible"] is not True
        or "tick_labels" in axes[key]
    ):
        raise ValueError("Unsupported scale")
    values = column["values"]
    if not isinstance(values, list) or not 2 <= len(values) <= _MAX_POINTS:
        raise ValueError("Invalid series size")
    low, high = scale["domain"]
    if not (
        _number(low) and _number(high) and low < high and all(map(_number, values))
    ):
        raise ValueError("Invalid measurement")
    first, last = min(values), max(values)
    if not low <= first <= last <= high or not math.isfinite(last - first):
        raise ValueError("Clipped or invalid range")
    label = _text(column["label"])
    if unit and canonical_unit(header(label)[1] or "") != canonical_unit(unit):
        label += f" ({_text(unit)})"
    return label, values


def _panel(spec):
    (view,) = spec["views"]
    grid = spec["composition"]
    (cell,) = grid["cells"]
    if (
        spec["kind"] != "sciplot_figure_spec"
        or spec["schema_version"] != 2
        or grid["kind"] != "single"
        or grid["rows"] != 1
        or grid["columns"] != 1
        or cell["view_id"] != view["id"]
        or spec["annotations"]
        or "display_stack" in view
        or len(spec["scales"]) != 2
        or len(view["axes"]) != 2
    ):
        raise ValueError("Expected one XY panel")
    return view


def _curve(figure):
    spec = figure["spec"]
    view = _panel(spec)
    (layer,) = view["layers"]
    (source,) = figure["sources"]
    dataset = figure["datasets"][layer["dataset_id"]]
    columns = dataset["columns"]
    if (
        layer.get("visible", True) is not True
        or layer["role"] != "measurement"
        or [m["type"] for m in layer["marks"]] not in (["line"], ["line", "point"])
        or layer["mappings"] != {"x": "x", "y": "y"}
        or len(figure["datasets"]) != 1
        or source["dataset_id"] != layer["dataset_id"]
        or dataset["id"] != layer["dataset_id"]
        or source["y_quantity"] != layer["mapping_semantics"]["y"]
        or dataset["provenance"]["transforms"]
        or set(columns) != {"x", "y"}
    ):
        raise ValueError("Expected one measured XY line")
    scales = {s["id"]: s for s in spec["scales"]}
    axes = {a["scale_id"]: a for a in view["axes"]}
    x, xs = _column("x", layer, columns["x"], scales, axes)
    y, ys = _column("y", layer, columns["y"], scales, axes)
    return dict(
        name=_text(figure["name"]),
        label=_text(layer["label"]),
        x=x,
        y=y,
        points=[[a, b] for a, b in zip(xs, ys, strict=True)],
    )


def _pdf(folder, files, path, entry):
    # planning._draw writes Paper.sciplot and sequentially numbered PDFs.
    pdfs = [f for f in files if Path(f["path"]).suffix.lower() == ".pdf"]
    if len(pdfs) != 1:
        return ""
    pdf = pdfs[0]
    if path.name == "Paper.sciplot":
        target = path.with_name("01.pdf")
    elif path.stem == archive.plot_stem(entry):
        target = path.with_suffix(".pdf")
    else:
        return ""
    if pdf["path"] == str(target):
        try:
            if _verified(folder, pdf).startswith(b"%PDF-"):
                return pdf["path"]
        except (OSError, KeyError, ValueError):
            pass
    return ""


def _result(folder, entry, item):
    receipt = Path(entry["path"])
    path = Path(item["path"])
    topic = archive._directory(entry["topic"])
    snapshot = receipt.parent.name
    if (
        not archive._ENTRY.fullmatch(snapshot)
        or entry["path"] != str(Path("成果") / topic / snapshot / "回执.md")
        or item["path"] != str(receipt.parent / archive._relative(path.name))
    ):
        return None
    archive._check_links(folder / receipt)
    if not (folder / receipt).is_file():
        return None
    root = folder.resolve(strict=True)
    curve = _curve(_figure(_verified(root, item)))
    return dict(
        **curve,
        topic=entry["topic"],
        receipt=entry["path"],
        project=item["path"],
        pdf=_pdf(root, entry["files"], path, entry),
    )


def preview(folder: Path, history: list[dict]) -> dict | None:
    """Use archive.history order. Never substitute an older curve on failure."""
    try:
        for entry in history:
            if entry.get("relay", {}).get("status") == "abandoned":
                continue
            projects = [
                f
                for f in entry["files"]
                if Path(f["path"]).suffix.lower() == ".sciplot"
            ]
            if projects:
                (item,) = projects
                return _result(folder, entry, item)
    except (
        OSError,
        ValueError,
        TypeError,
        LookupError,
        AttributeError,
        OverflowError,
        RecursionError,
        zlib.error,
    ):
        return None
    return None
