"""Create one publication at a time from a single pinned study revision."""

from pathlib import Path
from tempfile import TemporaryDirectory
from sciplot_core.current import public_data
from sciplot_core.studio_core import svg_markers
from sciplot_core.studio_core.svg_interop_audit import audit as audit_svg
from sciplot_core.current.snapshot import read_manifest, DeliveryError
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO

from sciplot_core.current import publication, project, workbook
from . import (
    composer,
    ensure_current,
    require_accepted,
    require_resolved,
    lineage,
    plate_labels,
    plates,
    previews,
    source_data,
    sections,
    statistical_report,
)
from .state import install, read


def approved_pdf(study, doc, fig, receipt):
    if receipt["publication_qa"] != "passed" or receipt["scientific_audit"] != "passed":
        raise ValueError(f"{fig['name']} 未通过绘图核验。")
    pdf = previews.pdf_path(study, doc, fig).read_bytes()
    if previews.sha(pdf) != receipt["pdf_sha256"]:
        raise project.Conflict(f"{fig['name']} 的 PDF 已变化，请同步分图。")
    return pdf


def panel_pdf(study, name, expected):
    with study.locked():
        doc, _ = study.view_document(expected)
        fig = previews.panels(doc)[name]
        receipt = read(study.state)["renders"][name]
        previews.check_receipt(fig, receipt)
        return approved_pdf(study, doc, fig, receipt)


def location(study, state, kind):
    layout = state.get("output_layout")
    if layout == "exports-v1":
        base = study.root / "exports"
        if base.is_symlink():
            raise ValueError("输出目录不能是链接。")
        return (
            base / {"submission": "submission", "plate": "plates", "archive": "Project.zip"}[kind]
        )
    if layout is None:
        return (
            study.root
            / {"submission": "投稿文件", "plate": "拼版导出", "archive": "完整工程.zip"}[kind]
        )
    raise ValueError("Unknown export layout.")


def submitted_page(study, state, stem, signature):
    """Bind only the two files used by this proof. The submission stays read-only."""
    prefix = "plates/" + stem
    if state.get("submission_keys", {}).get(prefix) != signature:
        return {}
    root = location(study, state, "submission")
    checks = state.get("submission_files")
    if checks is None:
        # Older receipts cover the whole publication, without individual file digests.
        checks = existing(root, state, restore=True)
    page = {}
    folder = root.relative_to(study.root)
    for fmt in ("pdf", "svg"):
        name = prefix + "." + fmt
        path = study.path(folder / name, folder.parts[0], exists=False)
        if path.exists():
            raw = path.read_bytes()
            if previews.sha(raw) != checks.get(name):
                raise project.Conflict(f"{path.name} 已在外部修改，请先移走该文件。")
            page[fmt] = raw
    return page


def reveal(study, target, stem=None):
    state = read(study.state)
    if target in ("link_pdf", "link_svg"):
        doc, _ = study.document()
        fig = previews.panels(doc)[stem]
        locate = previews.svg_path if target == "link_svg" else previews.pdf_path
        path = locate(study, doc, fig)
        if previews.link_bytes(path, state["renders"][stem]) is None:
            raise project.Conflict(f"Missing {path.name}. Sync first.")
        return path
    if target in ("delivery", "delivery/figures", "figures"):
        folder = study.root / target
        if folder.resolve() != folder or not folder.is_dir():
            raise ValueError("请选择论文中的现有目录。")
        return folder
    if target == "rebuttal":
        from .rebuttal import destination

        path = destination(study, state)
        if not path.is_dir() or not state.get("rebuttal_files"):
            raise ValueError("Export the rebuttal kit first.")
        return path
    if target == "archive":
        path = location(study, state, "archive")
        if not state.get("archive_hash") or archive_hash(path) != state["archive_hash"]:
            raise ValueError("请先导出工程包。")
        doc, gen = study.document()
        key, _, _ = archive_inputs(state, gen, ensure_current(study, state, doc))
        if key != state.get("archive_key"):
            raise project.Conflict("论文或来源已更新，请重新导出工程包。")
        return path
    if target in ("plate", "submitted_page"):
        doc, _ = study.document()
        plan = plates.planned(state["grid"])
        pages = {"Figure" + key: items for key, items in plan.items()}
        if stem not in pages:
            raise project.Conflict("拼版已变化，请重新导出。")
        current = page_key(pages[stem], plate_labels.style(doc), state["renders"])
    if target == "plate":
        record = state.get("page_exports", {}).get(stem)
        if not record or record.get("key") != current:
            raise ValueError("请先导出本页。")
        path = location(study, state, "plate") / (stem + ".pdf")
        if path.resolve() != path or archive_hash(path) != record["pdf"]:
            raise ValueError("请先导出本页。")
        return path
    if target in ("submission", "submitted_page", "投稿文件"):
        root = location(study, state, "submission")
        if not state.get("submission_hash"):
            raise ValueError("请先导出投稿文件。")
        if target == "submitted_page":
            if "pdf" not in submitted_page(study, state, stem, current):
                raise ValueError("请先导出本页。")
            return root / "plates" / f"{stem}.pdf"
        existing(root, state)
        return root
    raise ValueError("请选择交付或分图目录。")


def _plate_svg(items, panels, spec):
    raw = plates.svg(items, panels, spec)
    audit_svg(raw)
    return raw


def page_export(study, req, renderer):
    """Publish one independent proof. Never touch an existing submission or its receipt."""
    state, _, doc, gen = study.snapshot()
    grid = state["grid"]
    if req["base_generation"] != gen or req["base_grid_hash"] != project.digest(grid):
        raise project.Conflict("论文或拼版已更新，请刷新后重试。")
    group = composer.find_group(grid, req["group"])
    composer.check_unique(grid)
    if sections.reply(group):
        raise ValueError("Use export_rebuttal for a rebuttal plate.")
    numbered = list(sections.numbered(grid))
    code = next(n for g, n in numbered if g is group)
    items = composer.items(group)
    if not items:
        raise ValueError("请先放入分图或外部占位。")
    if any(g is not group and n == code and composer.items(g) for g, n in numbered):
        raise ValueError("请选择不同的 Figure 编号。")
    names = [c["panel"] for _, c in items if c["kind"] == "panel"]
    figures = previews.panels(doc)
    spec = plate_labels.style(doc)
    receipts = {n: state["renders"][n] for n in names}
    for name, receipt in receipts.items():
        previews.check_receipt(figures[name], receipt)
    signature = page_key(items, spec, receipts)
    stem = f"Figure{code}"
    folder = location(study, state, "plate")
    if folder.is_symlink():
        raise ValueError("输出目录不能是链接。")
    paths = {k: folder / (stem + "." + k) for k in ("pdf", "svg")}
    previous = state.get("page_exports", {}).get(stem, {})

    def outputs():
        found = {}
        for fmt, path in paths.items():
            if path.is_symlink():
                raise ValueError("输出不能是链接。")
            if path.exists():
                digest = publication.file_sha256(path)
                if digest != previous.get(fmt):
                    raise project.Conflict(f"{path.name} 已在外部修改，请先移走该文件。")
                found[fmt] = digest
        return found

    links = lineage.graph(state, doc) if names else None

    def check_inputs(current):
        if not names:
            return
        drift = lineage.detect_drift(study, current, doc, links)
        require_resolved(
            [
                row
                for row in drift
                if set(names).intersection(row["direct_panels"] + row["review_panels"])
            ]
        )

    check_inputs(state)
    prior = submitted_page(study, state, stem, signature)
    if prior.keys() == paths.keys():
        return dict(figure=stem, target="submitted_page", reused=True)
    found = outputs()
    missing = paths.keys() - found.keys() if previous.get("key") == signature else paths.keys()
    if not missing:
        return dict(figure=stem, target="plate", reused=True)
    pdfs = {n: approved_pdf(study, doc, figures[n], receipts[n]) for n in names}
    data = {fmt: prior[fmt] for fmt in missing & prior.keys()}
    missing = missing - data.keys()
    if "svg" in missing:
        art = {
            n: previews.artwork(study, renderer, doc, figures[n], receipts[n], vector=True)["svg"]
            for n in names
        }
        data["svg"] = _plate_svg(items, art, spec)
    if "pdf" in missing:
        data["pdf"] = plates.pdf(items, pdfs, spec, renderer)
    with study.locked():
        latest = read(study.state)
        if (
            study.document()[1] != gen
            or latest["grid"] != grid
            or any(latest[k] != state[k] for k in ("scripts", "raw_files", "tables"))
            or any(latest["renders"].get(n) != r for n, r in receipts.items())
            or latest.get("page_exports", {}).get(stem, {}) != previous
            or outputs() != found
            or (prior and submitted_page(study, latest, stem, signature) != prior)
        ):
            raise project.Conflict("拼版或输出已变化，请重新导出。")
        check_inputs(latest)
        result = dict(found, key=signature)
        files = {}
        for fmt, payload in data.items():
            result[fmt] = previews.sha(payload)
            if result[fmt] != found.get(fmt):
                files[paths[fmt]] = payload
        if result != previous:
            latest.setdefault("page_exports", {})[stem] = result
            files[study.state] = latest
        with study.publish():
            if folder.resolve() != folder:
                raise ValueError("输出目录不能是链接。")
            folder.mkdir(exist_ok=True, parents=True)
            install(study.meta, files)
    return dict(figure=stem, target="plate", reused=False)


def hashes(folder):
    files = {}
    for p in folder.rglob("*"):
        if p.is_symlink():
            raise ValueError("投稿目录包含链接。")
        if p.is_file() and p.name != ".DS_Store":
            files[str(p.relative_to(folder))] = publication.file_sha256(p)
    return files


def panel_key(receipt):
    return project.digest([svg_markers.FORMAT, receipt["ir_hash"], receipt["pdf_sha256"]])


def page_key(items, spec, receipts):
    names = [c["panel"] for _, c in items if c["kind"] == "panel"]
    return project.digest(
        [svg_markers.FORMAT, items, spec, {name: receipts[name]["pdf_sha256"] for name in names}]
    )


BOOK = "Source Data.xlsx"
SUMMARY = statistical_report.NAME


class Publication:
    """The same dependency plan drives manual exports, archives and accepted rebuilds."""

    def __init__(self, study, state, doc, formats, root, previous):
        self.study, self.state, self.doc = study, state, doc
        self.formats, self.root, self.previous = formats, root, previous
        self.plan = plates.planned(state["grid"])
        self.mapping = source_data.numbers(state["grid"], self.plan)
        self.figures = previews.panels(sections.manuscript(doc, state["grid"]))
        self.spec = plate_labels.style(doc)
        self.outputs = {}
        self.receipts = state["renders"]
        self.stems = {n: "figures/" + v.replace(" ", "") for n, v in self.mapping.items()}
        self.sheets = source_data.sheets(self.figures, self.mapping)
        self.keys = {BOOK: source_data.signature(self.sheets)}
        for name, stem in self.stems.items():
            self.keys[stem] = panel_key(self.receipts[name])
        for code, items in self.plan.items():
            self.keys["plates/Figure" + code] = page_key(items, self.spec, self.receipts)
        old = state.get("submission_keys", {})
        reuse = {}
        for path in previous:
            stem, _, fmt = path.rpartition(".")
            key = old.get(BOOK if path == BOOK else stem)
            if key:
                reuse[key, fmt] = path
        self.files = {BOOK} if self.sheets else set()
        for stem in self.keys.keys() - {BOOK}:
            self.files.update(stem + "." + fmt for fmt in formats)
        self.known = {}
        for path in self.files:
            stem, _, fmt = path.rpartition(".")
            source = reuse.get((self.keys[BOOK if path == BOOK else stem], fmt))
            if source:
                self.known[path] = source
        self.missing = self.files - self.known.keys()
        if self.sheets:
            raw = statistical_report.compile_summary(self.figures, self.mapping)
            self.files.add(SUMMARY)
            self.keys[SUMMARY] = previews.sha(raw)
            self.outputs[SUMMARY] = raw

    def get(self, path):
        if path in self.outputs:
            return self.outputs[path]
        source = self.known[path]
        raw = (self.root / source).read_bytes()
        if previews.sha(raw) != self.previous[source]:
            raise project.Conflict("Submission changed during export.")
        return raw

    def panels(self, worker, candidate):
        pdfs = {}
        jobs = {}
        for name, stem in self.stems.items():
            fig = self.figures[name]
            receipt = self.receipts[name]
            if candidate and name in candidate["panels"]:
                pdfs[name] = candidate["files"][previews.pdf_path(self.study, self.doc, fig)]
            else:
                if candidate:
                    previews.check_receipt(fig, receipt)
                pdfs[name] = approved_pdf(self.study, self.doc, fig, receipt)
            if stem + ".pdf" in self.missing:
                self.outputs[stem + ".pdf"] = pdfs[name]
            todo = {fmt for fmt in ("svg", "tiff") if stem + "." + fmt in self.missing}
            if not todo:
                continue
            if candidate and name in candidate["panels"]:
                info = candidate["panels"][name]
                slug = Path(info["after_png"]).stem
                if "svg" in todo:
                    self.outputs[stem + ".svg"] = candidate["files"][
                        previews.vector_path(self.study, receipt)
                    ]
                if "tiff" in todo:
                    path = candidate["folder"] / "figures" / (slug + ".tiff")
                    raw = self.study.path(path, ".sciplot").read_bytes()
                    if previews.sha(raw) != receipt["tiff_300_sha256"]:
                        raise project.Conflict("Reviewed artwork changed.")
                    self.outputs[stem + ".tiff"] = raw
            else:
                cached = previews.vector_path(self.study, receipt)
                if "svg" in todo and (
                    raw := previews.read_vector(self.study, cached, receipt, persist=False)
                ):
                    self.outputs[stem + ".svg"] = raw
                    todo.remove("svg")
                if todo:
                    jobs.setdefault((self.keys[stem], frozenset(todo)), []).append(name)

        def render(lane, key):
            name = jobs[key][0]
            return previews.artwork(
                self.study,
                lane,
                self.doc,
                self.figures[name],
                self.receipts[name],
                vector="svg" in key[1],
                tiff="tiff" in key[1],
            )

        if jobs:
            for key, outputs in zip(jobs, previews.batch(worker, jobs, render), strict=True):
                for name in jobs[key]:
                    for fmt, payload in outputs.items():
                        self.outputs[self.stems[name] + "." + fmt] = payload
        return pdfs

    def reuse_page(self, stem):
        name = Path(stem).name
        record = self.state.get("page_exports", {}).get(name)
        if not record or record["key"] != self.keys[stem]:
            return
        for fmt in ("pdf", "svg"):
            target = stem + "." + fmt
            if target not in self.missing and not (
                fmt == "pdf" and stem + ".tiff" in self.missing and target not in self.known
            ):
                continue
            path = location(self.study, self.state, "plate") / (name + "." + fmt)
            if path.resolve() != path or not path.is_file():
                continue
            raw = path.read_bytes()
            if previews.sha(raw) == record[fmt]:
                self.outputs[target] = raw
                self.missing.discard(target)

    def build(self, worker=None, candidate=None):
        pdfs = self.panels(worker, candidate)
        for code, items in self.plan.items():
            stem = "plates/Figure" + code
            self.reuse_page(stem)
            names = [c["panel"] for _, c in items if c["kind"] == "panel"]
            if stem + ".svg" in self.missing:
                art = {n: self.get(self.stems[n] + ".svg") for n in names}
                self.outputs[stem + ".svg"] = _plate_svg(items, art, self.spec)
            if stem + ".pdf" in self.missing or stem + ".tiff" in self.missing:
                page = (
                    self.get(stem + ".pdf")
                    if stem + ".pdf" in self.known or stem + ".pdf" in self.outputs
                    else plates.pdf(items, {n: pdfs[n] for n in names}, self.spec, worker)
                )
                if stem + ".pdf" in self.missing:
                    self.outputs[stem + ".pdf"] = page
                if stem + ".tiff" in self.missing:
                    self.outputs[stem + ".tiff"] = worker.pdf_tiff(
                        page, plates.width(items), plates.height(items)
                    )
        if BOOK in self.missing:
            buf = BytesIO()
            source_data.write(buf, self.sheets)
            self.outputs[BOOK] = buf.getvalue()

    def changes(self, gen, files):
        checks = {}
        for path in self.files:
            source = self.known.get(path)
            digest = self.previous[source] if source else previews.sha(self.outputs[path])
            if path == SUMMARY and digest != self.keys[path]:
                raise project.Conflict("Statistical summary changed during export.")
            checks[path] = digest
            if digest != self.previous.get(path):
                files[self.root / path] = self.get(path)
        for path in self.previous.keys() - checks.keys():
            files[self.root / path] = None
        return dict(
            submission_keys=self.keys,
            submission_hash=project.digest(checks),
            submission_files=checks,
            submission_formats=sorted(self.formats),
            submission_generation=gen,
            submission_grid=project.digest(self.state["grid"]),
        )

    def archive(self, gen, tables, paper, sources):
        buf = BytesIO()
        with ZipFile(buf, "w", compression=ZIP_DEFLATED) as z:
            z.writestr(self.study.file.name, paper)
            z.writestr(
                "composition.json",
                project.encode(
                    dict(
                        grid=self.state["grid"],
                        generation=gen,
                        **sources,
                        paths={k: v["path"] for k, v in self.state["tables"].items()},
                        renders=self.receipts,
                        equivalent_inputs={
                            key: proof
                            for key, proof in self.state.get("equivalent_inputs", {}).items()
                            if key in self.state["tables"]
                            and tables[self.state["tables"][key]["path"]] == proof[1]
                        },
                    )
                ),
            )
            bound = {row["path"] for row in self.state["tables"].values()}
            for path, digest in tables.items():
                folder = path.split("/", 1)[0]
                if path in bound and folder != "prepared":
                    from sciplot_core.current.tables import read_scoped

                    raw = read_scoped(self.study.root, self.study.table_path(path))
                elif folder in ("prepared", "scripts", "raw"):
                    raw = self.study.path(path, folder).read_bytes()
                else:
                    raise ValueError("Invalid project input directory.")
                if previews.sha(raw) != digest:
                    raise project.Conflict(f"{path} 已变化，请重新导出。")
                z.writestr(path, raw)
            # An extracted project uses native panel names, independently of plate lettering.
            native = {
                stem: previews.pdf_path(self.study, self.doc, self.figures[name]).stem
                for name, stem in self.stems.items()
            }
            for fig in self.doc["figures"]:
                if fig["name"] in self.figures:
                    continue
                for locate in (previews.pdf_path, previews.svg_path):
                    path = locate(self.study, self.doc, fig)
                    data = previews.link_bytes(path, self.receipts[fig["name"]])
                    if data is None:
                        raise project.Conflict(f"Missing {path.name}. Sync first.")
                    z.writestr("figures/" + path.name, data)
            for path in sorted(self.files):
                stem, _, fmt = path.rpartition(".")
                dest = f"figures/{native[stem]}.{fmt}" if stem in native else path
                payload = self.get(path)
                if stem in native and fmt == "svg" and previews.SEAL_PREFIX in payload:
                    payload = payload.rpartition(previews.SEAL_PREFIX)[0]
                z.writestr(dest, payload)
        return buf.getvalue()


class MissingOutputs(project.Conflict):
    reason_code = "submission_missing"


def existing(root, state, *, restore=False):
    if root.is_symlink() or root.exists() and not root.is_dir():
        raise ValueError("输出目录不能是链接或文件。")
    files = hashes(root)
    expected = state.get("submission_hash")
    if (not files and not expected) or project.digest(files) == expected:
        return files
    known = state.get("submission_files", {})
    conflicts = sorted(p for p, digest in files.items() if known.get(p) != digest)
    if conflicts:
        raise project.Conflict(
            "投稿文件已在外部修改，请移走或恢复这些文件。 " + ", ".join(conflicts)
        )
    if not restore:
        missing = sorted(known.keys() - files.keys())
        raise MissingOutputs("投稿文件缺失。 " + ", ".join(missing or [root.name]))
    return files


def archive_hash(target):
    if target.is_symlink() or target.exists() and not target.is_file():
        raise ValueError("工程包路径无效。")
    return publication.file_sha256(target) if target.exists() else None


def export(study, req, renderer):
    # Serialize duplicate exports for this paper only. No workspace write lock during drawing.
    with project.directory_lock(study.root / "figures"):
        return publish(study, req, renderer)


def archive_inputs(state, gen, scanned):
    from sciplot_core import __version__

    files = {t["path"]: scanned[t["path"]] for t in state["tables"].values()}
    sources = lineage.archive_sources(state, files)
    key = project.digest(
        [gen, state["grid"], files, sources, workbook.SCHEMA, svg_markers.FORMAT, __version__]
    )
    return key, files, sources


def publish(study, req, renderer):
    bundle = req.get("archive", False)
    formats = {"pdf", "svg"} if bundle else set(req.get("formats", ["svg", "pdf"]))
    if formats - {"svg", "pdf", "tiff"} or not formats & {"pdf", "svg"}:
        raise ValueError("请选择 SVG 或 PDF。")
    with study.locked():
        state = read(study.state)
        if bundle and study.file.exists():
            paper = project.read_bytes(study.file)
            doc, gen = project.unpack(paper)
        else:
            doc, gen = study.document()
        require_accepted(study, doc)
    grid = project.digest(state["grid"])
    if req.get("base_generation", gen) != gen or req.get("base_grid_hash", grid) != grid:
        raise project.Conflict("论文已更新，请重新导出。")
    scanned = ensure_current(study, state, doc)
    scope = doc if bundle else sections.manuscript(doc, state["grid"])
    if not scope["figures"]:
        raise ValueError("No manuscript panels. Use export_rebuttal.")
    for fig in scope["figures"]:
        previews.check_receipt(fig, state["renders"][fig["name"]])
    root = location(study, state, "submission")
    target = location(study, state, "archive") if bundle else root
    if bundle:
        old_archive = archive_hash(target)
        if old_archive and old_archive != state.get("archive_hash"):
            raise ValueError("完整工程包已在外部修改。")
        key, tables, sources = archive_inputs(state, gen, scanned)
        if old_archive and key == state.get("archive_key"):
            with study.locked():
                latest = read(study.state)
                if (
                    study.document()[1] != gen
                    or latest != state
                    or archive_hash(target) != old_archive
                    or ensure_current(study, latest, doc) != scanned
                ):
                    raise project.Conflict("工程包或输入已变化。")
                return dict(
                    path=str(target),
                    panels=len(doc["figures"]),
                    plates=len(plates.planned(state["grid"])),
                    reused=True,
                )
    restore = bundle or req.get("restore_missing") is True
    previous = existing(root, state, restore=restore)
    if restore and not bundle:
        formats.update(state.get("submission_formats", []))
    job = Publication(study, state, doc, formats, root, previous)
    result = dict(
        path=str(target),
        panels=len(scope["figures"]),
        plates=len(job.plan),
        formats=sorted(formats),
    )
    with publication.worker(renderer) as worker:
        job.build(worker)
    files = {}
    if bundle:
        data = job.archive(gen, tables, paper, sources)
        files[target] = data
        update = dict(archive_hash=previews.sha(data), archive_key=key)
    else:
        update = job.changes(gen, files)
        # A cascade regenerates working copies. Only an explicit submission advances the comparison.
        reused = not files and all(state.get(k) == v for k, v in update.items())
        if reused and state.get("last_export_generation") == gen:
            return dict(result, reused=True)
        update["last_export_generation"] = gen
        update["last_export_grid"] = grid
    with study.locked():
        latest = read(study.state)
        if (
            study.document()[1] != gen
            or any(
                latest.get(k) != state.get(k)
                for k in ("grid", "renders", "tables", "raw_files", "scripts", "submission_hash")
            )
            or existing(root, latest, restore=restore) != previous
        ):
            raise project.Conflict("论文已更新，请重新导出。")
        current = ensure_current(study, latest, doc)
        if bundle and (archive_hash(target) != old_archive or current != scanned):
            raise project.Conflict("工程包或输入已变化。")
        with study.publish():
            for folder in {p.parent for p in files}:
                if folder.resolve() != folder:
                    raise ValueError("输出目录不能是链接。")
                folder.mkdir(exist_ok=True, parents=True)
            install(study.meta, {**files, study.state: dict(latest, **update)})
    return dict(result, reused=False if bundle else reused)


def verify_submission(study, state, restore):
    root = location(study, state, "submission")
    return root, existing(root, state, restore=restore)


def cascade(study, state, doc, obj, folder, files, renderer, restore):
    root, checks = verify_submission(study, state, restore)
    job = Publication(study, state, doc, set(state["submission_formats"]), root, checks)
    with publication.worker(renderer) as worker:
        job.build(worker, candidate=dict(panels=obj["panels"], files=files, folder=folder))
    state.update(job.changes(obj["generation"], files))
    return checks


def proof_panels(doc, gen):
    from sciplot_core.current.linked import validate_links, panel_code, check_units
    from sciplot_core.current.external_stats import require_current
    from sciplot_core.current.samples import identities
    from sciplot_core.current.figure import compile_plot
    from sciplot_core.plot_grammar.views import layers as all_layers
    from sciplot_core.rendering_contract.quantities import canonical_unit
    from sciplot_core.current.publication import Panel

    panels, units, profiles, names, labels, seen = {}, {}, {}, {}, {}, set()
    chosen = previews.panels(doc)
    require_current(doc, chosen.values())
    validate_links(doc)
    for key, value in doc.get("paper", {}).get("units", {}).items():
        if units.setdefault(key, canonical_unit(value)) != canonical_unit(value):
            raise ValueError(f"Conflicting paper unit declarations for {key}.")
    for code, fig in chosen.items():
        pid = fig["plot_id"]
        if panel_code(code) in seen or any(v.figure["plot_id"] == pid for v in panels.values()):
            raise ValueError("Use distinct paper panel codes and plot IDs.")
        seen.add(code.lower())
        for src in fig["sources"]:
            if "link" not in src:
                continue
            for _, sid, _ in identities(src):
                style = doc["paper"]["samples"][sid]
                condition = src["link"]["condition"]
                paint = style.get("conditions", {}).get(condition, style["color"])
                label = style.get("label", sid)
                if (
                    names.setdefault(sid, (label, style["marker"])) != (label, style["marker"])
                    or labels.setdefault(label, sid) != sid
                ):
                    raise ValueError(f"{code}: inconsistent sample identity for {sid}.")
                display = (label, paint.lower(), style["marker"])
                if profiles.setdefault((sid, condition), display) != display:
                    raise ValueError(f"{code}: inconsistent linked style for {sid}.")
        panels[code] = Panel.capture(doc, gen, fig)
    if not panels:
        raise ValueError("Select at least one panel.")
    # An older independent curve can share a declared paper identity.
    # Inspect its effective style, including position-dependent defaults.
    for code, panel in panels.items():
        fig = panel.figure
        if any("link" in src for src in fig["sources"]):
            check_units(fig, units)
        selected = {
            src["dataset_id"]: src["sample_id"]
            for src in fig["sources"]
            if "link" not in src and (src.get("sample_id"), None) in profiles
        }
        if not selected:
            continue
        for layer in all_layers(compile_plot(fig)):
            sid = selected.get(layer["dataset_id"])
            if not sid:
                continue
            _, color, marker = profiles[sid, None]
            for mark in layer["marks"]:
                style = mark["style"]
                if (mark["type"] == "line" and style["line_color"].lower() != color) or (
                    mark["type"] == "point"
                    and (style["marker_color"].lower(), style["marker"]) != (color, marker)
                ):
                    raise ValueError(f"{code}: {sid} disagrees with the linked paper style.")

    public_data.scope(panels)
    return panels


def receipt(root, digest):
    if not digest:
        raise ValueError("Provide the saved manifest SHA-256.")
    state, _ = read_manifest(root, digest)
    if state["format"] != "sciplot-study-4":
        raise ValueError(
            "Select a current manuscript release. For an earlier package, create a fresh baseline first."
        )
    actual = hashes(root)
    actual.pop("manifest.json", None)
    issues = [
        dict(file=k, issue="file_mismatch")
        for k in sorted(actual.keys() | state["files"].keys())
        if actual.get(k) != state["files"].get(k)
    ]
    if issues:
        raise DeliveryError(issues)
    return state


def proof_summary(state, doc):
    mapping = source_data.numbers(state["grid"], plates.planned(state["grid"]))
    return statistical_report.compile_summary(previews.panels(doc), mapping)


def write_proof(state, doc, gen, stage, tiff, base):
    from sciplot_core.current.proof import proof
    from sciplot_core.current.publication import panel_files, expected_hashes, write_panel
    from sciplot_core.plot_backends.managed import RendererPool

    summary = proof_summary(state, doc)
    panels = proof_panels(doc, gen)
    plan = public_data.scope(panels)
    for name in ("internal", "figures", "figures_svg", "data"):
        (stage / name).mkdir(parents=True)

    def action(code):
        from sciplot_core.foundation.strict_json import decode_json

        path = Path("data") / (code + ".json")
        if not base or not (base / path).is_file():
            return "added"

        # A replaced view graph may have different dataset keys and axis identities.
        def identity(root):
            data = decode_json((root / path).read_bytes())
            return (
                {axis["id"] for axis in data["axes"]},
                {(src["binding_id"], src["dataset_id"]) for src in data["sources"]},
            )

        return "source" if identity(base) == identity(stage) else "added"

    def issue(worker, pair):
        code, panel = pair
        layout = panel_files(code, tiff, manuscript=True)
        evidence = write_panel(panel, stage, layout, worker)
        if evidence["pdf_sha256"] != state["renders"][code]["pdf_sha256"]:
            raise project.Conflict("The rendered proof differs from the reviewed panel.")
        for name, digest in expected_hashes(panel, evidence, layout).items():
            if publication.file_sha256(stage / name) != digest:
                raise DeliveryError([dict(file=name, issue="source_mismatch")])
        return dict(
            **panel.identity(),
            render_generation=gen,
            evidence=evidence,
            action=action(code),
        )

    with publication.worker() as renderer:
        records = dict(
            zip(panels, RendererPool().map(panels.items(), issue, parent=renderer), strict=True)
        )
        workbook.write_book(stage / public_data.INTERNAL, panels)
        workbook.verify_book(stage / public_data.INTERNAL, panels)
        public_data.write(stage, panels, plan)
        public_data.verify(stage, panels, plan, {})
        proof(stage, records, base, renderer=renderer)
    (stage / SUMMARY).write_bytes(summary)
    manifest = dict(
        format="sciplot-study-4",
        generation=gen,
        tiff=tiff,
        panels=records,
        files=hashes(stage),
        publication=plan,
        workbook_schema=workbook.SCHEMA,
    )
    if manifest["files"].get(SUMMARY) != previews.sha(summary):
        raise project.Conflict("Statistical summary changed during delivery.")
    raw = project.encode(manifest)
    (stage / "manifest.json").write_bytes(raw)
    digest = previews.sha(raw)
    receipt(stage, digest)
    return digest


def deliver(study, req):
    from sciplot_core.current import workbook

    state, _, doc, gen = study.snapshot()
    ensure_current(study, state, doc)
    full_doc = doc
    doc = sections.manuscript(doc, state["grid"])
    dest = study.root / Path(req.get("output_dir", "delivery"))
    if (
        dest.parent != study.root
        or dest.name
        in {
            ".",
            "..",
            "raw",
            "scripts",
            "prepared",
            "figures",
            ".sciplot",
            "exports",
            "投稿文件",
            "拼版导出",
        }
        or dest.is_symlink()
        or dest.exists()
        and not dest.is_dir()
    ):
        raise ValueError("Select a delivery directory under the study root.")
    workbook_schema = workbook.SCHEMA
    old = state.get("delivery", {})
    baseline = {}
    if old.get("delivery") == str(dest) and dest.is_dir():
        previous = receipt(dest, old["manifest_sha256"])
        if (
            old["generation"] == gen
            and previous["panels"].keys() == previews.panels(doc).keys()
            and previous["tiff"] == req.get("tiff", False)
            and previous["files"].get(SUMMARY) == previews.sha(proof_summary(state, doc))
            and old.get("workbook_schema") == workbook_schema
        ):
            from sciplot_core.current.contracts import validate_saved_units

            for fig in doc["figures"]:
                validate_saved_units(fig)
            with study.locked():
                latest = read(study.state)
                if (
                    study.document()[1] != gen
                    or latest["grid"] != state["grid"]
                    or latest.get("delivery") != old
                ):
                    raise project.Conflict("Delivery changed during verification.")
                ensure_current(study, latest, full_doc)
                return dict(old, reused=True)
        if previous["panels"].keys() <= previews.panels(doc).keys():
            baseline = dict(since=dest, manifest_sha256=old["manifest_sha256"])
    with TemporaryDirectory(dir=study.meta) as tmp:
        stage = Path(tmp) / "export"
        digest = write_proof(state, doc, gen, stage, req.get("tiff", False), baseline.get("since"))
        verified = len(doc["figures"])
        result = dict(
            generation=gen,
            verified=verified,
            excluded_rebuttal=sections.excluded(state["grid"]),
            delivery=str(dest),
            manifest_sha256=digest,
            workbook_schema=workbook_schema,
        )
        with study.locked(), study.publish():
            latest = read(study.state)
            if (
                study.document()[1] != gen
                or latest["grid"] != state["grid"]
                or latest.get("delivery", {}) != old
            ):
                raise project.Conflict("Recheck the latest project before delivery.")
            ensure_current(study, latest, full_doc)
            if dest.is_symlink():
                raise ValueError("Linked delivery directory.")
            if dest.exists() and any(dest.iterdir()):
                if old.get("delivery") != str(dest):
                    raise ValueError("Choose an empty output directory.")
                receipt(dest, old["manifest_sha256"])
            install(study.meta, {dest: stage, study.state: dict(latest, delivery=result)})
    return result
