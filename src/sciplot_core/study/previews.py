"""Serve audited PDF rasters and a shared content-addressed semantic SVG."""

from hashlib import sha256
import fcntl
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from xml.etree.ElementTree import ParseError

from sciplot_core.current import figure, project
from sciplot_core.current.migration import archived
from sciplot_core.current.contracts import validate_saved_units
from sciplot_core.current.dialogue import _panel_slug
from sciplot_core.current.panel import panel_size
from sciplot_core.studio_core.svg_markers import upgrade
from .state import install, read
from sciplot_core.plot_backends.managed import RendererPool

paint_lock = RLock()
SEAL_PREFIX = b"\n<!--sciplot:"


def check_receipt(fig, receipt):
    """Legacy receipts predate figure bindings. Verify their compiled IR on first use."""
    validate_saved_units(fig)
    original = archived(fig)
    if original and "binding" not in receipt:
        # Pre-binding receipts attest only to the on-disk files, never new artwork.
        if receipt.get("publication_qa") == receipt.get("scientific_audit") == "passed":
            return
        raise project.Conflict(f"{fig['name']} 缺少已核验的历史图。")
    identity = original or project.digest(fig)
    key = identity, receipt["ir_hash"]
    if "binding" in receipt:
        valid = receipt["binding"] == project.digest([*key, receipt["pdf_sha256"]])
    elif key in _verified:
        return
    else:
        valid = figure.compile_plot(fig)["ir_hash"] == key[1]
        if valid:
            with paint_lock:
                if len(_verified) >= 512:
                    _verified.clear()
                _verified.add(key)
    if not valid:
        raise project.Conflict(f"{fig['name']} 的渲染记录与工程不一致，请同步分图。")


_verified = set()


def sha(data):
    return sha256(data).hexdigest()


def panels(doc):
    result = {f["name"]: f for f in doc["figures"]}
    if len({n.casefold() for n in result}) != len(doc["figures"]):
        raise ValueError("Each panel needs a unique name.")
    return result


def pdf_path(study, doc, fig):
    return study.path("figures/" + _panel_slug(fig, doc) + ".pdf", "figures", exists=False)


def png(root, slug, fig):
    from PyQt6.QtWidgets import QApplication
    from sciplot_core.current.proof import panel_image

    _app = QApplication.instance() or QApplication([])
    width, height = map(float, panel_size(fig).split("x"))
    image = panel_image(root, slug, round(width * 10), round(height * 10), exact=True)
    return encode_png(image)


def encode_png(image):
    from PyQt6.QtCore import QBuffer, QIODevice

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("Cannot encode panel preview.")
    return bytes(buffer.data())


def cached(study, doc, fig, entry, repair):
    path = pdf_path(study, doc, fig)
    if not path.is_file():
        return None
    raw = path.read_bytes()
    if sha(raw) != entry["pdf_sha256"]:
        if not repair or archived(fig):
            raise project.Conflict(f"{fig['name']} 的 PDF 已变化，请备份改稿后再同步。")
        return None
    cache = study.meta / "cache" / (entry["pdf_sha256"] + ".png")
    image = cache.read_bytes() if cache.is_file() and not cache.is_symlink() else b""
    if sha(image) != entry["png_sha256"]:
        with paint_lock:
            image = png(study.root, path.stem, fig)
        if sha(image) != entry["png_sha256"]:
            raise ValueError("Check the PDF before regenerating its preview.")
        if repair:
            with study.locked():
                install(study.meta, {cache: image})
    return raw, image, entry


def render(study, doc, fig, renderer, entry=None, *, vector=None, tiff=None, repair=False):
    if entry and not (vector or tiff):
        try:
            check_receipt(fig, entry)
        except project.Conflict:
            # Explicit rebinds can change the source identity before the preview is rebuilt.
            if archived(fig):
                raise
        else:
            if hit := cached(study, doc, fig, entry, repair):
                return hit
    if archived(fig):
        raise project.Conflict(f"{fig['name']} 的原图缺失，请恢复历史 PDF 或通过提案比较新图。")
    ir = figure.compile_plot(fig)
    from sciplot_core.current import color_review, media, print_review

    advice = color_review.review(fig, doc)["soft_warnings"] + print_review.dpi_warnings(
        media.manifest(ir)
    )
    with TemporaryDirectory(dir=study.meta) as tmp:
        root = Path(tmp)
        target = root / "figures"
        target.mkdir()
        from sciplot_core.current.publication import layout_warnings, sample_names

        receipt = renderer.paint(
            ir, target, tiff is not None, **({"svg": sample_names(fig)} if vector else {})
        )
        raw = (target / "figure.pdf").read_bytes()
        digest = sha(raw)
        if (
            receipt["scientific_audit"]["status"] != "passed"
            or receipt["publication_qa"]["status"] != "passed"
            or receipt["scientific_hash"] != ir["scientific_hash"]
            or receipt["ir_hash"] != ir["ir_hash"]
            or receipt["pdf_sha256"] != digest
        ):
            raise ValueError("Unverified native rendering.")
        if tiff:
            (target / "figure.tiff").replace(tiff)
        if vector:
            (target / "figure.svg").replace(vector)
        with paint_lock:
            image = png(root, "figure", fig)
    from sciplot_core.plot_grammar.current_view import crossing_warnings

    evidence = dict(
        soft_warnings=advice,
        ir_hash=ir["ir_hash"],
        binding=project.digest([project.digest(fig), ir["ir_hash"], digest]),
        pdf_sha256=digest,
        png_sha256=sha(image),
        scientific_audit="passed",
        publication_qa="passed",
        warnings=layout_warnings(ir, receipt["publication_qa"]) + list(crossing_warnings(ir)),
    )
    if tiff:
        evidence["tiff_300_sha256"] = receipt["tiff_300_sha256"]
    if vector:
        evidence["svg_sha256"] = receipt["svg_sha256"]
    return raw, image, evidence


def sync(study, renderer):
    from . import gc

    result = ensure(study, renderer, repair=True)
    with study.locked():
        files = dict.fromkeys(gc.orphans(study, read(study.state), study.document()[0]))
        if files:
            install(study.meta, files)
    return result


def batch(renderer, names, task):
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    pool = RendererPool(renderer.workers)
    try:
        with renderer.batch_lock:
            return pool.map(names, task, parent=renderer)
    finally:
        # Keep the application alive until all per-thread PDF readers are gone.
        del app


def ensure(study, renderer, name=None, *, repair=False, expected=None):
    """Repair missing output without publishing pixels from an obsolete generation."""
    state, _, doc, gen = study.snapshot()
    if expected is not None and expected != gen:
        raise project.Conflict("分图已更新，请刷新后重试。")
    figures = panels(doc)
    names = [name] if name else list(figures)

    def one(worker, key):
        return render(
            study, doc, figures[key], worker, state.get("renders", {}).get(key), repair=repair
        )

    outputs = batch(renderer, names, one)
    result = {}
    updates = {}
    files = {}
    for key, (raw, image, evidence) in zip(names, outputs, strict=True):
        if evidence is not state.get("renders", {}).get(key):
            updates[key] = evidence
            files[pdf_path(study, doc, figures[key])] = raw
            files[study.meta / "cache" / (evidence["pdf_sha256"] + ".png")] = image
        result[key] = (raw, image)
    if updates:
        with study.locked():
            if study.document()[1] != gen:
                raise project.Conflict("Project changed. Request the current preview.")
            latest = read(study.state)
            if not repair:
                for key in updates:
                    path = pdf_path(study, doc, figures[key])
                    if path.exists() and path.read_bytes() != files[path]:
                        raise project.Conflict(f"{key} 的 PDF 已变化，请备份改稿后再同步。")
            latest.setdefault("renders", {}).update(updates)
            install(study.meta, {**files, study.state: latest})
    return result


def preview(study, renderer, name, expected=None):
    """Thumbnails use the verified, immutable raster; only repair a missing or damaged file."""
    with study.locked():
        doc, gen = study.view_document(expected)
        receipt = read(study.state)["renders"].get(name)
        fig = panels(doc)[name]
        if receipt:
            check_receipt(fig, receipt)
        if archived(fig) or study.view:
            if receipt and (hit := cached(study, doc, fig, receipt, False)):
                return hit[1]
            raise project.Conflict(f"{name} 缺少已核验的历史预览，请恢复原始 PDF。")
        if receipt:
            path = study.path(
                f".sciplot/cache/{receipt['pdf_sha256']}.png", ".sciplot", exists=False
            )
            if path.exists():
                raw = path.read_bytes()
                if sha(raw) == receipt["png_sha256"]:
                    return raw
    return ensure(study, renderer, name, expected=gen)[name][1]


def vector_path(study, receipt):
    return study.path(f".sciplot/cache/{receipt['pdf_sha256']}.svg", ".sciplot", exists=False)


def vector_seal(receipt, digest):
    # One atomic cache entry. The trailer binds the SVG bytes to this exact rendering.
    binding = project.digest([receipt["pdf_sha256"], receipt["ir_hash"], digest])
    return SEAL_PREFIX + binding.encode("ascii") + b"-->"


def read_vector(study, path, receipt, *, persist=True):
    if not path.exists():
        return None
    raw = path.read_bytes()
    content, marker, proof = raw.rpartition(SEAL_PREFIX)
    if not marker:
        return None
    try:
        vector = upgrade(content)
    except ParseError:
        # A damaged cache is never an authority. Regenerate from the approved panel.
        return None
    if vector_seal(receipt, sha(vector)) != marker + proof:
        return None
    if vector != content:
        raw = vector + marker + proof
        if persist:
            install(study.meta, {path: raw})
    return raw


def artwork(study, renderer, doc, fig, receipt, *, vector, tiff=False):
    """Only requests for the same approved PDF wait on its file lease."""
    from sciplot_core.current.publication import render

    path = vector_path(study, receipt)
    outputs = {}
    with pdf_path(study, doc, fig).open("rb") as pdf:
        fcntl.flock(pdf, fcntl.LOCK_EX)
        if vector and (
            cached_svg := read_vector(
                study, path, receipt, persist=not study.view and not archived(fig)
            )
        ):
            outputs["svg"] = cached_svg
        create = vector and "svg" not in outputs
        if (create or tiff) and archived(fig):
            raise project.Conflict(
                f"{fig['name']} 没有已核验的该格式原图，请使用原 PDF 或通过提案审阅新版绘图。"
            )
        if create or tiff:
            with TemporaryDirectory(dir=None if study.view else study.meta) as temp:
                stage = Path(temp)
                audit = render(fig, stage, tiff, renderer, svg=create)
                if (
                    audit["ir_hash"] != receipt["ir_hash"]
                    or audit["scientific_audit"] != "passed"
                    or audit["publication_qa"] != "passed"
                ):
                    raise ValueError(f"{fig['name']} 未通过绘图核验。")
                if tiff:
                    outputs["tiff"] = (stage / "figure.tiff").read_bytes()
                    if sha(outputs["tiff"]) != audit["tiff_300_sha256"]:
                        raise ValueError("Unverified TIFF.")
                if create:
                    svg_path = stage / "figure.svg"
                    raw = svg_path.read_bytes()
                    if sha(raw) != audit["svg_sha256"]:
                        raise ValueError("Unverified SVG.")
                    seal = vector_seal(receipt, audit["svg_sha256"])
                    with svg_path.open("ab") as stream:
                        stream.write(seal)
                    outputs["svg"] = raw + seal
                    with study.locked():
                        if read(study.state)["renders"].get(fig["name"]) != receipt:
                            raise project.Conflict("分图已变化，请重新打开。")
                        if not study.view:
                            with study.publish():
                                svg_path.replace(path)
    return outputs


def svg(study, renderer, name, expected=None, *, viewer=False):
    with study.locked():
        doc, _ = study.view_document(expected)
        receipt = read(study.state)["renders"][name]
        fig = panels(doc)[name]
        check_receipt(fig, receipt)
        path = vector_path(study, receipt)
        result = read_vector(
            study, path, receipt, persist=not (viewer or study.view or archived(fig))
        )
        # Looking at any panel is read-only. Only an explicit export can create artwork.
        if result or viewer:
            return result
    return artwork(study, renderer, doc, fig, receipt, vector=True)["svg"]
