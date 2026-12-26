"""Serve audited PDF rasters and a shared content-addressed semantic SVG."""

from hashlib import sha256
import fcntl
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from xml.etree.ElementTree import ParseError

from sciplot_core.current import figure, project
from sciplot_core.current.contracts import validate_saved_units
import re
from sciplot_core.current.panel import panel_size
from sciplot_core.studio_core.svg_markers import current, upgrade
from sciplot_core.studio_core.svg_interop_audit import audit as audit_svg
from .state import install, read
from sciplot_core.plot_backends.managed import RendererPool

_receipt_lock = RLock()
SEAL_PREFIX = b"\n<!--sciplot:"


def check_receipt(fig, receipt):
    """Verify the current binding against the accepted snapshot and PDF."""
    validate_saved_units(fig)
    identity = project.digest(fig)
    key = identity, receipt["ir_hash"]
    if "binding" in receipt:
        valid = receipt["binding"] == project.digest([*key, receipt["pdf_sha256"]])
    elif key in _verified:
        return
    else:
        valid = figure.compile_plot(fig)["ir_hash"] == key[1]
        if valid:
            with _receipt_lock:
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


def svg_path(study, doc, fig) -> Path:
    return study.path("figures/" + _panel_slug(fig, doc) + ".svg", "figures", exists=False)


def link_bytes(path, receipt):
    """A missing link can be recreated. Never adopt unreviewed artwork as the original."""
    if not path.exists():
        return None
    raw = path.read_bytes()
    fmt = path.suffix[1:]
    if fmt == "svg" and SEAL_PREFIX in raw:
        # v4 project archives exported the sealed cache entry.
        content, _, _ = raw.rpartition(SEAL_PREFIX)
        if receipt and raw == content + vector_seal(receipt, sha(content)):
            raw = content
    if sha(raw) != receipt.get(fmt + "_sha256"):
        raise project.Conflict(
            f"{path.stem} 的 {fmt.upper()} 已变化，请先另存外部手改稿，或在工作台恢复标准输出。 ({path.name})"
        )
    return raw


def png(renderer, raw, fig):
    width, height = map(float, panel_size(fig).split("x"))
    return renderer.panel_png(raw, width, height)


def cached(study, renderer, doc, fig, entry):
    raw = link_bytes(pdf_path(study, doc, fig), entry)
    if raw is None:
        return None
    cache = study.meta / "cache" / (entry["pdf_sha256"] + ".png")
    image = cache.read_bytes() if cache.is_file() and not cache.is_symlink() else b""
    if sha(image) != entry["png_sha256"]:
        image = png(renderer, raw, fig)
        if sha(image) != entry["png_sha256"]:
            raise ValueError("Check the PDF before regenerating its preview.")
    return raw, image, entry


def render(study, doc, fig, renderer, entry=None, *, vector=None, tiff=None):
    if entry and not (vector or tiff):
        if entry.get("binding") == project.digest(
            [project.digest(fig), entry["ir_hash"], entry["pdf_sha256"]]
        ):
            check_receipt(fig, entry)
            if hit := cached(study, renderer, doc, fig, entry):
                return hit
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
        image = png(renderer, raw, fig)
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


def sync(study, renderer, *, restore=False, expected=None):
    from . import gc

    result = ensure(study, renderer, restore=restore, expected=expected)
    with study.locked():
        files = dict.fromkeys(gc.orphans(study, read(study.state), study.document()[0]))
        if files:
            install(study.meta, files)
    return result


def batch(renderer, names, task):
    with renderer.batch_lock:
        return RendererPool(renderer.workers).map(names, task, parent=renderer)


def ensure(study, renderer, name=None, *, restore=False, expected=None):
    """Repair missing output without publishing pixels from an obsolete generation."""
    state, _, doc, gen = study.snapshot()
    if expected is not None and expected != gen:
        raise project.Conflict("分图已更新，请刷新后重试。")
    figures = panels(doc)
    names = [name] if name else list(figures)

    watched = {}
    receipts = state.get("renders", {})

    def one(worker, key):
        fig = figures[key]
        entry = receipts.get(key, {})
        pdf, svg = pdf_path(study, doc, fig), svg_path(study, doc, fig)
        for link in (pdf, svg):
            watched[link] = sha(link.read_bytes()) if link.exists() else None
            if not restore or not entry.get(link.suffix[1:] + "_sha256"):
                link_bytes(link, entry)
        if entry and entry.get("binding") == project.digest(
            [project.digest(fig), entry["ir_hash"], entry["pdf_sha256"]]
        ):
            check_receipt(fig, entry)
            hit = (
                cached(study, worker, doc, fig, entry)
                if watched[pdf] == entry["pdf_sha256"]
                else None
            )
            if hit:
                sealed = read_vector(study, vector_path(study, entry), entry, persist=False)
                if sealed:
                    raw = sealed.rpartition(SEAL_PREFIX)[0]
                    if sha(raw) == entry.get("svg_sha256"):
                        return *hit, raw
        with TemporaryDirectory(dir=study.meta) as folder:
            target = Path(folder) / "figure.svg"
            raw, image, evidence = render(study, doc, fig, worker, vector=target)
            return raw, image, evidence, target.read_bytes()

    outputs = batch(renderer, names, one)
    result, updates, files = {}, {}, {}
    for key, (raw, image, evidence, svg) in zip(names, outputs, strict=True):
        fig = figures[key]
        if sha(svg) != evidence["svg_sha256"]:
            raise project.Conflict("Unverified SVG.")
        audit_svg(svg)
        if evidence != receipts.get(key):
            updates[key] = evidence
        pair = {pdf_path(study, doc, fig): raw, svg_path(study, doc, fig): svg}
        for path, data in pair.items():
            if watched[path] != sha(data):
                files[path] = data
        cache = study.path(f".sciplot/cache/{evidence['pdf_sha256']}.png", ".sciplot", exists=False)
        for path, data in (
            (cache, image),
            (vector_path(study, evidence), svg + vector_seal(evidence, sha(svg))),
        ):
            if not path.exists() or path.read_bytes() != data:
                files[path] = data
        result[key] = (raw, image)
    if updates or files:
        with study.locked(), study.publish():
            latest = read(study.state)
            if study.document()[1] != gen or latest.get("renders", {}) != receipts:
                raise project.Conflict("Project changed. Request the current preview.")
            for link, digest in watched.items():
                study.path(link, "figures", exists=False)
                if (sha(link.read_bytes()) if link.exists() else None) != digest:
                    raise project.Conflict(f"{link.name} changed during sync.")
            if updates:
                latest.setdefault("renders", {}).update(updates)
                files[study.state] = latest
            install(study.meta, files)
    return result


def preview(study, renderer, name, expected=None):
    """Thumbnails use the verified, immutable raster; only repair a missing or damaged file."""
    with study.locked():
        doc, gen = study.view_document(expected)
        receipt = read(study.state)["renders"].get(name)
        fig = panels(doc)[name]
        if receipt:
            check_receipt(fig, receipt)
        if study.view:
            if receipt and (hit := cached(study, renderer, doc, fig, receipt)):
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


def read_vector(study, path, receipt, *, persist=True, legacy=False):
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
    if not legacy and not current(vector):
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
        if vector and (cached_svg := read_vector(study, path, receipt, persist=not study.view)):
            outputs["svg"] = cached_svg
        create = vector and "svg" not in outputs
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
                        # A v4 rename still checks the original reviewed vector digest.
                        # Never replace its proof with a different generation on export.
                        if (
                            not study.view
                            and receipt.get("svg_sha256", audit["svg_sha256"])
                            == audit["svg_sha256"]
                        ):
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
            study, path, receipt, persist=not (viewer or study.view), legacy=viewer
        )
        # Looking at any panel is read-only. Only an explicit export can create artwork.
        if result or viewer:
            return result
    return artwork(study, renderer, doc, fig, receipt, vector=True)["svg"]


def _panel_slug(fig, doc):
    def slug(item):
        return re.sub(r"[^\w-]+", "_", item["name"]).strip("_")[:48] or "panel"

    name = slug(fig)
    if sum(slug(f).casefold() == name.casefold() for f in doc["figures"]) > 1:
        name += "-" + fig["plot_id"].split(":")[-1]
    return name
