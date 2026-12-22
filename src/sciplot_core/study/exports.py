"""Create one publication at a time from a single pinned study revision."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from tempfile import TemporaryDirectory
import os

from sciplot_core.current import publication, project
from . import composer, ensure_current, lineage, plate_labels, plates, previews, source_data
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


def approved_pdf(study, doc, fig, receipt):
    if receipt["publication_qa"] != "passed" or receipt["scientific_audit"] != "passed":
        raise ValueError(f"{fig['name']} 未通过绘图核验。")
    pdf = previews.pdf_path(study, doc, fig).read_bytes()
    if previews.sha(pdf) != receipt["pdf_sha256"]:
        raise project.Conflict(f"{fig['name']} 的 PDF 已变化，请同步分图。")
    return pdf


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
        pdf = approved_pdf(study, doc, fig, receipt)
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


PAGE_DIR = "拼版导出"


def page_export(study, req, renderer):
    """Publish one independent proof. Never touch an existing submission or its receipt."""
    state, _, doc, gen = study.snapshot()
    grid = state["grid"]
    if req["base_generation"] != gen or req["base_grid_hash"] != project.digest(grid):
        raise project.Conflict("论文或拼版已更新，请刷新后重试。")
    group = composer.find_group(grid, req["group"])
    code = plates.figure_id(group, grid.index(group) + 1)
    items = composer.labeled(group.get("plate", []))
    if not items:
        raise ValueError("请先放入分图或外部占位。")
    if any(
        g is not group and plates.figure_id(g, i) == code and composer.labeled(g.get("plate", []))
        for i, g in enumerate(grid, 1)
    ):
        raise ValueError("请选择不同的 Figure 编号。")
    names = [c["panel"] for _, c in items if c["kind"] == "panel"]
    figures = previews.panels(doc)
    spec = plate_labels.style(doc)
    receipts = {n: state["renders"][n] for n in names}
    signature = project.digest([items, spec, {n: r["pdf_sha256"] for n, r in receipts.items()}])
    stem = f"Figure{code}"
    paths = {
        k: study.path(f"{PAGE_DIR}/{stem}.{k}", PAGE_DIR, exists=False) for k in ("pdf", "svg")
    }
    previous = state.get("page_exports", {}).get(stem, {})

    def outputs():
        found = {}
        for fmt, path in paths.items():
            if path.exists():
                digest = publication.file_sha256(study.path(path, PAGE_DIR))
                if digest != previous.get(fmt):
                    raise project.Conflict(f"{path.name} 已在外部修改，请先移走该文件。")
                found[fmt] = digest
        return found

    links = lineage.graph(state, doc) if names else None

    def check_inputs(current):
        if not names:
            return
        drift = lineage.detect_drift(study, current, doc, links)
        for row in drift:
            if set(names).intersection(row["direct_panels"] + row["review_panels"]):
                raise ValueError("本页有上游数据变化，请先核对。")

    check_inputs(state)
    existing = outputs()
    missing = paths.keys() - existing.keys() if previous.get("key") == signature else paths.keys()
    if not missing:
        return dict(figure=stem, reused=True)
    pdfs = {n: approved_pdf(study, doc, figures[n], receipts[n]) for n in names}
    data = {}
    if "svg" in missing:
        art = {
            n: previews.artwork(study, renderer, figures[n], receipts[n], vector=True)
            for n in names
        }
        data["svg"] = plates.svg(items, art, spec)
    if "pdf" in missing:
        data["pdf"] = plates.pdf(items, pdfs, spec)
    with study.locked():
        latest = read(study.state)
        if (
            study.document()[1] != gen
            or latest["grid"] != grid
            or any(latest[k] != state[k] for k in ("scripts", "raw_files", "tables"))
            or any(latest["renders"].get(n) != r for n, r in receipts.items())
            or latest.get("page_exports", {}).get(stem, {}) != previous
            or outputs() != existing
        ):
            raise project.Conflict("拼版或输出已变化，请重新导出。")
        check_inputs(latest)
        (study.root / PAGE_DIR).mkdir(exist_ok=True)
        result = dict(existing, key=signature)
        files = {}
        for fmt, payload in data.items():
            result[fmt] = previews.sha(payload)
            if result[fmt] != existing.get(fmt):
                files[study.path(paths[fmt], PAGE_DIR, exists=False)] = payload
        if result != previous:
            latest.setdefault("page_exports", {})[stem] = result
            files[study.state] = latest
        with study.publish():
            install(study.meta, files)
    return dict(figure=stem, reused=False)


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
        with study.locked(), study.publish():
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


def verify_submission(study, state, obj):
    root = study.root / "投稿文件"
    if root.is_symlink() or not root.is_dir():
        raise project.Conflict("Submission directory changed.")
    checks = hashes(root)
    if (
        project.digest(checks) != obj["submission_hash"]
        or state.get("submission_hash") != obj["submission_hash"]
    ):
        raise project.Conflict("Submission files changed; move external edits before refreshing.")
    return root, checks


def cascade(study, state, doc, obj, folder, files):
    """Include only affected outputs in the proposal's rollback-capable commit."""
    root, checks = verify_submission(study, state, obj)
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
