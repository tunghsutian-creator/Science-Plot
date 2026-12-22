"""Create one publication at a time from a single pinned study revision."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from tempfile import TemporaryDirectory
import os

from sciplot_core.current import publication, project
from . import ensure_current, plate_labels, plates, previews, source_data
from .state import install, read


def raster(data, target, height, width=180):
    from PyQt6.QtCore import QBuffer, QIODevice, QSize
    from PyQt6.QtPdf import QPdfDocument
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QImage
    from PIL import Image

    _app = QApplication.instance() or QApplication([])
    doc = QPdfDocument(None)
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    doc.load(buffer)
    if doc.status() != QPdfDocument.Status.Ready:
        raise ValueError("整页 PDF 无法打开。")
    size = QSize(round(width * 300 / 25.4), round(height * 300 / 25.4))
    image = doc.render(0, size).convertToFormat(QImage.Format.Format_RGBA8888)
    doc.close()
    raw = image.constBits().asstring(image.sizeInBytes())
    overlay = Image.frombytes("RGBA", (size.width(), size.height()), raw)
    canvas = Image.new("RGB", overlay.size, "white")
    canvas.paste(overlay, mask=overlay.getchannel("A"))
    canvas.save(target, dpi=(300, 300), compression="tiff_lzw")


def vectors(study, stage, doc, state, formats, worker):
    grid = state["grid"]
    plan = plates.planned(grid)
    spec = plate_labels.style(doc)
    placed = {c["panel"] for items in plan.values() for _, c in items if c["kind"] == "panel"}
    mapping = source_data.numbers(grid, plan)
    source_data.write(stage / "Source Data.xlsx", doc, mapping)
    figures = stage / "figures"
    figures.mkdir()
    sources = {"pdf": {}, "svg": {}}
    for fig in doc["figures"]:
        stem = mapping[fig["name"]].replace(" ", "")
        receipt = state["renders"][fig["name"]]
        if receipt["publication_qa"] != "passed" or receipt["scientific_audit"] != "passed":
            raise ValueError(f"{stem} 未通过绘图核验。")
        pdf = previews.pdf_path(study, doc, fig).read_bytes()
        if previews.sha(pdf) != receipt["pdf_sha256"]:
            raise project.Conflict(f"{stem} 的 PDF 已变化，请同步分图。")
        if fig["name"] in placed and formats & {"pdf", "tiff"}:
            sources["pdf"][fig["name"]] = pdf
        if "pdf" in formats:
            (figures / (stem + ".pdf")).write_bytes(pdf)
        if formats & {"svg", "tiff"}:
            svg = previews.artwork(
                study,
                worker,
                fig,
                receipt,
                vector="svg" in formats,
                tiff=figures / (stem + ".tiff") if "tiff" in formats else None,
            )
            if svg is not None:
                (figures / (stem + ".svg")).write_bytes(svg)
                if fig["name"] in placed:
                    sources["svg"][fig["name"]] = svg
    if plan:
        (stage / "plates").mkdir()
    for code, items in plan.items():
        stem = stage / "plates" / f"Figure{code}"
        if "svg" in formats:
            stem.with_suffix(".svg").write_bytes(plates.svg(items, sources["svg"], spec))
        if formats & {"pdf", "tiff"}:
            page = plates.pdf(items, sources["pdf"], spec)
            if "pdf" in formats:
                stem.with_suffix(".pdf").write_bytes(page)
            if "tiff" in formats:
                raster(page, stem.with_suffix(".tiff"), plates.height(items))
    return plan


def hashes(folder):
    files = {}
    for p in folder.rglob("*"):
        if p.is_symlink():
            raise ValueError("投稿目录包含链接。")
        if p.is_file() and p.name != ".DS_Store":
            files[str(p.relative_to(folder))] = publication.file_sha256(p)
    return files


def fingerprint(folder):
    return project.digest(hashes(folder))


def archive(study, stage, state, gen):
    target = study.root / "完整工程.zip"
    path = stage.parent / target.name
    if (
        target.is_symlink()
        or target.exists()
        and publication.file_sha256(target) != state.get("archive_hash")
    ):
        raise ValueError("已有同名外部文件，请先移走完整工程.zip。")
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as bundle:
        bundle.write(study.file, study.file.name)
        bundle.writestr(
            "composition.json", project.encode(dict(grid=state["grid"], generation=gen))
        )
        for table in sorted({t["path"] for t in state["tables"].values()}):
            bundle.write(study.path(table, "prepared"), table)
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                bundle.write(p, p.relative_to(stage))
    digest = publication.file_sha256(path)
    install(study.meta, {target: path.read_bytes(), study.state: dict(state, archive_hash=digest)})
    return target


def export(study, req, renderer):
    formats = set(req.get("formats", ["svg", "pdf"]))
    bundle = req.get("archive", False)
    if bundle:
        formats = {"pdf", "svg"}
    if formats - {"svg", "pdf", "tiff"} or not formats & {"svg", "pdf"}:
        raise ValueError("请选择 SVG 或 PDF。")
    state, _, doc, gen = study.snapshot()
    ensure_current(study, state, doc)
    target = study.root / "投稿文件"
    with TemporaryDirectory(dir=study.meta) as tmp:
        stage = Path(tmp) / "export"
        stage.mkdir()
        with publication.worker(renderer) as worker:
            plan = vectors(study, stage, doc, state, formats, worker)
        digest = fingerprint(stage)
        with study.locked():
            latest = read(study.state)
            if study.document()[1] != gen or latest["grid"] != state["grid"]:
                raise project.Conflict("论文已更新，请重新导出。")
            ensure_current(study, latest, doc)
            if bundle:
                path = archive(study, stage, latest, gen)
                return dict(path=str(path), panels=len(doc["figures"]), plates=len(plan))
            backup = Path(tmp) / "previous"
            if target.is_symlink():
                raise ValueError("输出目录不能是链接。")
            if target.exists():
                if (
                    not target.is_dir()
                    or any(target.iterdir())
                    and fingerprint(target) != latest.get("submission_hash")
                ):
                    raise ValueError("投稿文件已在外部修改，请先移走该目录。")
                os.replace(target, backup)
            try:
                os.replace(stage, target)
                install(
                    study.meta,
                    {
                        study.state: dict(
                            latest,
                            submission_hash=digest,
                            submission_formats=sorted(formats),
                            submission_generation=gen,
                            submission_grid=project.digest(state["grid"]),
                        )
                    },
                )
            except BaseException:
                if not stage.exists():
                    os.replace(target, stage)
                if backup.exists():
                    os.replace(backup, target)
                raise
        return dict(
            path=str(target), panels=len(doc["figures"]), plates=len(plan), formats=sorted(formats)
        )


def cascade(study, state, doc, obj, folder, files):
    """Include only affected outputs in the proposal's rollback-capable commit."""
    root = study.root / "投稿文件"
    if root.is_symlink() or not root.is_dir():
        raise project.Conflict("Submission directory changed.")
    checks = hashes(root)
    if (
        project.digest(checks) != obj["submission_hash"]
        or state.get("submission_hash") != obj["submission_hash"]
    ):
        raise project.Conflict("Submission files changed; move external edits before refreshing.")
    plan = plates.planned(state["grid"])
    spec = plate_labels.style(doc)
    mapping = source_data.numbers(state["grid"], plan)
    figures = previews.panels(doc)
    formats = set(state["submission_formats"])

    def save(path, raw):
        relative = path.relative_to(root).as_posix()
        checksum = previews.sha(raw)
        if checks[relative] != checksum:
            files[path] = raw
            checks[relative] = checksum

    def output(name, fmt):
        return root / "figures" / (mapping[name].replace(" ", "") + "." + fmt)

    def current(name, fmt):
        path = output(name, fmt)
        if path in files:
            return files[path]
        if fmt == "pdf":
            path = previews.pdf_path(study, doc, figures[name])
            if path in files:
                return files[path]
        raw = path.read_bytes()
        if fmt == "pdf" and previews.sha(raw) != state["renders"][name]["pdf_sha256"]:
            raise project.Conflict("An approved panel changed.")
        return raw

    from io import BytesIO
    from sciplot_core.current.panel import panel_size

    book = BytesIO()
    source_data.write(book, doc, mapping)
    save(root / "Source Data.xlsx", book.getvalue())
    for name, info in obj["panels"].items():
        pdf = files[previews.pdf_path(study, doc, figures[name])]
        if "pdf" in formats:
            save(output(name, "pdf"), pdf)
        if "svg" in formats:
            path = folder / "figures" / (Path(info["after_png"]).stem + ".svg")
            raw = study.path(path, ".sciplot").read_bytes()
            if previews.sha(raw) != info["receipt"]["svg_sha256"]:
                raise project.Conflict("Reviewed SVG changed.")
            files[previews.vector_path(study, info["receipt"])] = raw
            save(output(name, "svg"), raw)
        if "tiff" in formats:
            width, height = map(int, panel_size(figures[name]).split("x"))
            img = BytesIO()
            raster(pdf, img, height, width)
            save(output(name, "tiff"), img.getvalue())
    for code, items in plan.items():
        names = {row["panel"] for _, row in items if row["kind"] == "panel"}
        if not names & obj["panels"].keys():
            continue
        stem = root / "plates" / f"Figure{code}"
        if "svg" in formats:
            save(
                stem.with_suffix(".svg"),
                plates.svg(items, {n: current(n, "svg") for n in names}, spec),
            )
        if formats & {"pdf", "tiff"}:
            page = plates.pdf(items, {n: current(n, "pdf") for n in names}, spec)
            if "pdf" in formats:
                save(stem.with_suffix(".pdf"), page)
            if "tiff" in formats:
                img = BytesIO()
                raster(page, img, plates.height(items))
                save(stem.with_suffix(".tiff"), img.getvalue())
    state.update(submission_hash=project.digest(checks), submission_generation=obj["generation"])
