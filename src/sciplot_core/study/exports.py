"""Create one publication at a time from a single pinned study revision."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from tempfile import TemporaryDirectory
import os

from sciplot_core.current import publication, project
from . import ensure_current, plate_labels, plates, previews, source_data
from .state import install, read


def raster(source, height):
    from PyQt6.QtCore import QSize
    from PyQt6.QtPdf import QPdfDocument
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QImage
    from PIL import Image

    _app = QApplication.instance() or QApplication([])
    doc = QPdfDocument(None)
    if doc.load(str(source)) != QPdfDocument.Error.None_:
        raise ValueError("整页 PDF 无法打开。")
    size = QSize(round(180 * 300 / 25.4), round(height * 300 / 25.4))
    image = doc.render(0, size).convertToFormat(QImage.Format.Format_RGBA8888)
    doc.close()
    raw = image.constBits().asstring(image.sizeInBytes())
    overlay = Image.frombytes("RGBA", (size.width(), size.height()), raw)
    canvas = Image.new("RGB", overlay.size, "white")
    canvas.paste(overlay, mask=overlay.getchannel("A"))
    canvas.save(source.with_suffix(".tiff"), dpi=(300, 300), compression="tiff_lzw")


def vectors(stage, doc, grid, formats, worker):
    plan = plates.planned(grid)
    spec = plate_labels.style(doc)
    placed = {c["panel"] for items in plan.values() for _, c in items if c["kind"] == "panel"}
    mapping = source_data.numbers(grid, plan)
    source_data.write(stage / "Source Data.xlsx", doc, mapping)
    figures = stage / "figures"
    figures.mkdir()
    gallery = {}
    internal = formats | ({"pdf"} if plan else set())
    for fig in doc["figures"]:
        stem = mapping[fig["name"]].replace(" ", "")
        with TemporaryDirectory(dir=stage) as temp:
            path = Path(temp)
            audit = publication.render(fig, path, "tiff" in formats, worker, svg="svg" in formats)
            if audit["scientific_audit"] != "passed" or audit["publication_qa"] != "passed":
                raise ValueError(f"{stem} 未通过绘图核验。")
            for ext in internal:
                (path / ("figure." + ext)).rename(figures / (stem + "." + ext))
        if fig["name"] in placed:
            image = previews.png(stage, stem, fig)
            spec["offsets"][fig["name"]] = plate_labels.safe_left(image, spec["size"])
        gallery[fig["name"]] = stem
    if plan:
        (stage / "plates").mkdir()
    for code, items in plan.items():
        for ext, assemble in (("svg", plates.svg), ("pdf", plates.pdf)):
            if ext not in formats and not (ext == "pdf" and "tiff" in formats):
                continue
            sources = {
                c["panel"]: (figures / (gallery[c["panel"]] + "." + ext)).read_bytes()
                for _, c in items
                if c["kind"] == "panel"
            }
            (stage / "plates" / f"Figure{code}.{ext}").write_bytes(assemble(items, sources, spec))
        if "tiff" in formats:
            raster(stage / "plates" / f"Figure{code}.pdf", plates.height(items))
    if "pdf" not in formats:
        for temp_pdf in stage.rglob("*.pdf"):
            temp_pdf.unlink()
    return plan


def fingerprint(folder):
    files = {}
    for p in folder.rglob("*"):
        if p.is_symlink():
            raise ValueError("投稿目录包含链接。")
        if p.is_file() and p.name != ".DS_Store":
            files[str(p.relative_to(folder))] = publication.file_sha256(p)
    return project.digest(files)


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
            plan = vectors(stage, doc, state["grid"], formats, worker)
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
                install(study.meta, {study.state: dict(latest, submission_hash=digest)})
            except BaseException:
                if not stage.exists():
                    os.replace(target, stage)
                if backup.exists():
                    os.replace(backup, target)
                raise
        return dict(
            path=str(target), panels=len(doc["figures"]), plates=len(plan), formats=sorted(formats)
        )
