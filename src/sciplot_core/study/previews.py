"""Only render managed figures. Every preview is a raster of its audited PDF."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock

from sciplot_core.current import figure, project
from sciplot_core.current.dialogue import _panel_slug
from sciplot_core.current.panel import panel_size
from .state import install, read

paint_lock = RLock()


def sha(data):
    return sha256(data).hexdigest()


def panels(doc):
    result = {f["name"]: f for f in doc["figures"]}
    if len({n.casefold() for n in result}) != len(doc["figures"]):
        raise ValueError("Each panel needs a unique name.")
    return result


def pdf_path(study, doc, fig):
    return study.path("figures/" + _panel_slug(fig, doc) + ".pdf", "figures", exists=False)


def png(root, slug, fig, density=10):
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtWidgets import QApplication
    from sciplot_core.current.proof import panel_image

    _app = QApplication.instance() or QApplication([])
    width, height = map(int, panel_size(fig).split("x"))
    image = panel_image(root, slug, width * density, height * density, exact=True)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("Cannot encode panel preview.")
    return bytes(buffer.data())


def cached(study, doc, fig, entry, ir):
    if not entry or entry["ir_hash"] != ir["ir_hash"]:
        return None
    path = pdf_path(study, doc, fig)
    if not path.is_file():
        return None
    raw = path.read_bytes()
    if sha(raw) != entry["pdf_sha256"]:
        return None
    cache = study.meta / "cache" / (sha(raw) + ".png")
    image = cache.read_bytes() if cache.is_file() and not cache.is_symlink() else b""
    if sha(image) != entry["png_sha256"]:
        with paint_lock:
            image = png(study.root, path.stem, fig)
        if sha(image) != entry["png_sha256"]:
            raise ValueError("Check the PDF before regenerating its preview.")
        with study.locked():
            install(study.meta, {cache: image})
    return raw, image, entry


def render(study, doc, fig, renderer, entry=None):
    ir = figure.compile_plot(fig)
    if hit := cached(study, doc, fig, entry, ir):
        return hit
    with TemporaryDirectory(dir=study.meta) as tmp, paint_lock:
        root = Path(tmp)
        target = root / "figures"
        target.mkdir()
        receipt = renderer.paint(ir, target, False)
        raw = (target / "figure.pdf").read_bytes()
        if (
            receipt["scientific_audit"]["status"] != "passed"
            or receipt["publication_qa"]["status"] != "passed"
            or receipt["scientific_hash"] != ir["scientific_hash"]
            or receipt["ir_hash"] != ir["ir_hash"]
            or receipt["pdf_sha256"] != sha(raw)
        ):
            raise ValueError("Unverified native rendering.")
        image = png(root, "figure", fig)
    from sciplot_core.plot_grammar.current_view import crossing_warnings

    evidence = dict(
        ir_hash=ir["ir_hash"],
        pdf_sha256=sha(raw),
        png_sha256=sha(image),
        scientific_audit="passed",
        publication_qa="passed",
        warnings=ir["layout_qa"]["soft"]
        + receipt["publication_qa"].get("soft", [])
        + list(crossing_warnings(ir)),
    )
    return raw, image, evidence


def sync(study, renderer, name=None, *, hd=False):
    from . import gc

    result = ensure(study, renderer, name, hd=hd)
    if name is None:
        with study.locked():
            files = dict.fromkeys(gc.orphans(study, read(study.state), study.document()[0]))
            if files:
                install(study.meta, files)
    return result


def ensure(study, renderer, name=None, *, hd=False):
    """Repair missing output without publishing pixels from an obsolete generation."""
    state, _, doc, gen = study.snapshot()
    figures = panels(doc)
    result = {}
    for key in [name] if name else figures:
        f = figures[key]
        old = state.get("renders", {}).get(key)
        raw, image, evidence = render(study, doc, f, renderer, old)
        if evidence is not old:
            with study.locked():
                if study.document()[1] != gen:
                    raise project.Conflict("Project changed. Request the current preview.")
                latest = read(study.state)
                latest.setdefault("renders", {})[key] = evidence
                install(
                    study.meta,
                    {
                        pdf_path(study, doc, f): raw,
                        study.meta / "cache" / (sha(raw) + ".png"): image,
                        study.state: latest,
                    },
                )
        if hd:
            # Use exactly the verified bytes, even if a new generation is accepted mid-request.
            with TemporaryDirectory(dir=study.meta) as tmp, paint_lock:
                root = Path(tmp)
                (root / "figures").mkdir()
                (root / "figures/detail.pdf").write_bytes(raw)
                image = png(root, "detail", f, density=30)
        result[key] = (raw, image)
    return result


def svg(study, renderer, name):
    from sciplot_core.current.publication import render

    _, _, doc, generation = study.snapshot()
    fig = panels(doc)[name]
    with TemporaryDirectory(dir=study.meta) as temp, paint_lock:
        render(fig, Path(temp), False, renderer, svg=True)
        data = Path(temp, "figure.svg").read_bytes()
    if study.document()[1] != generation:
        raise project.Conflict("The paper changed while exporting SVG.")
    return data
