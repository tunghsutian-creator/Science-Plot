"""Publish a self-contained response kit without touching the formal submission."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from sciplot_core.current import project, publication
from . import (
    composer,
    ensure_current,
    exports,
    milestones,
    plate_labels,
    plates,
    previews,
    sections,
    source_data,
    transaction,
)
from .state import read


BOOK = "Rebuttal Source Data.xlsx"


def destination(study, state):
    root = study.root / "exports" / "rebuttal"
    if root.resolve() != root or root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError("Choose a real rebuttal directory.")
    if root.exists() and exports.hashes(root) != state.get("rebuttal_files", {}):
        raise project.Conflict(
            "Rebuttal files changed outside SciPlot. Move the folder before exporting."
        )
    return root


def artwork(study, state, doc, fig):
    receipt = state["renders"][fig["name"]]
    previews.check_receipt(fig, receipt)
    pdf = exports.approved_pdf(study, doc, fig, receipt)
    svg = previews.link_bytes(previews.svg_path(study, doc, fig), receipt)
    if not svg:
        raise project.Conflict(f"Missing SVG for {fig['name']}. Sync first.")
    previews.audit_svg(svg)
    return pdf, svg


def automatic(names, sizes):
    """A group without a composed plate gets a native-size contact sheet."""
    x = y = row = width = 0
    cells = []
    for i, name in enumerate(names, 1):
        w, h = sizes[name]
        if x and x + w > 180:
            y += row + composer.ROW_GAP_MM
            row = x = 0
        cells.append((composer.lettering(i), dict(kind="panel", panel=name, box_mm=(x, y, w, h))))
        x += w
        width = max(width, x)
        row = max(row, h)
    return [(letter, dict(cell, page_mm=(width, y + row))) for letter, cell in cells]


def comparison(study, worker, info, past, original, revised, revised_size, spec):
    raw, _, evidence = previews.render(study, past, original, worker)
    if evidence["pdf_sha256"] != info["panels"][original["plot_id"]]["pdf_sha256"]:
        raise project.Conflict("Original rendering differs from the sealed PDF.")
    left = f"Original ({info['milestone_id']})"
    w, h = composer.sizes(past)[original["name"]]
    u, v = revised_size
    # Leave room for long round IDs and put captions in a separate top margin.
    split = max(w, (len(left) + 1) * spec["size"] / plate_labels.PT) + 6
    page = (split + max(u, 25), max(h, v) + 10)
    items = [
        (key, dict(kind="panel", panel=key, box_mm=box, page_mm=page))
        for key, box in (("a", (0, 10, w, h)), ("b", (split, 10, u, v)))
    ]
    pdf = plates.pdf(
        items, {"a": raw, "b": revised}, spec, worker, headings={"a": left, "b": "Revised"}
    )
    return pdf, page


def write_art(stage, stem, worker, pdf, size, svg=None):
    out = stage / stem
    out.parent.mkdir(exist_ok=True)
    transaction.write(out.with_name(out.name + ".pdf"), pdf)
    if svg:
        transaction.write(out.with_name(out.name + ".svg"), svg)
    transaction.write(out.with_name(out.name + ".png"), worker.pdf_png_300(pdf, *size))


def selection(study, state, doc, req):
    if "compare_panels" not in req and "compare_milestone" not in req:
        return None, None, {}
    names = req.get("compare_panels")
    panels = previews.panels(doc)
    if not (
        isinstance(names, list)
        and names
        and all(isinstance(n, str) and n in panels for n in names)
        and len(names) == len(set(names))
        and req.get("compare_milestone")
    ):
        raise ValueError("Choose compare_milestone and distinct current compare_panels.")
    info, past = milestones.load(study, state, doc, req["compare_milestone"])
    old = {f["plot_id"]: f for f in past["figures"]}
    originals = {}
    for name in names:
        pid = panels[name]["plot_id"]
        if pid not in old:
            raise ValueError(f"{name} did not exist in {info['milestone_id']}.")
        originals[name] = old[pid]
    return info, past, originals


def export(study, req, renderer):
    with project.directory_lock(study.root / "figures"), TemporaryDirectory(dir=study.meta) as tmp:
        return publish(study, req, renderer, Path(tmp) / "kit")


def publish(study, req, renderer, stage):
    with study.locked():
        state = read(study.state)
        doc, gen = study.document()
        grid = state["grid"]
        if req.get("base_generation", gen) != gen or req.get(
            "base_grid_hash", project.digest(grid)
        ) != project.digest(grid):
            raise project.Conflict("Study changed. Recheck the revised panels.")
        info, past, compare = selection(study, state, doc, req)
        root = destination(study, state)
    ensure_current(study, state, doc)
    plan = plates.planned(grid, rebuttal=True)
    mapping = source_data.numbers(grid, plan, rebuttal=True)
    if not mapping:
        raise ValueError("Add a rebuttal group with at least one approved panel.")
    figures = previews.panels(doc)
    sizes = composer.sizes(doc)
    spec = plate_labels.style(doc)
    placed = {c["panel"] for items in plan.values() for _, c in items if c["kind"] == "panel"}
    for group, code in sections.numbered(grid, rebuttal=True):
        pending = [n for n in group["panels"] if n not in placed]
        if code not in plan and pending:
            plan[code] = automatic(pending, sizes)
    stage.mkdir()
    buf = BytesIO()
    source_data.write(buf, source_data.sheets(figures, mapping))
    transaction.write(stage / BOOK, buf.getvalue())
    pdfs, svgs = {}, {}
    with publication.worker(renderer) as worker:
        for name, title in mapping.items():
            pdfs[name], svgs[name] = artwork(study, state, doc, figures[name])
            write_art(
                stage,
                "figures/" + title.replace(" ", ""),
                worker,
                pdfs[name],
                sizes[name],
                svgs[name],
            )
        for code, items in plan.items():
            name = items[0][1].get("panel")
            if len(items) == 1 and mapping.get(name) == f"Fig {code}":
                # A single unplaced figure has no panel letter. Reuse its
                # approved layers without adding a misleading “a” to the page.
                pdf, svg = pdfs[name], svgs[name]
            else:
                pdf = plates.pdf(items, pdfs, spec, worker)
                svg = exports._plate_svg(items, svgs, spec)
            write_art(
                stage,
                "plates/Figure" + code,
                worker,
                pdf,
                (plates.width(items), plates.height(items)),
                svg,
            )
        for name, original in compare.items():
            fig = figures[name]
            revised = pdfs.get(name) or artwork(study, state, doc, fig)[0]
            pdf, size = comparison(study, worker, info, past, original, revised, sizes[name], spec)
            slug = previews.pdf_path(study, doc, fig).stem
            write_art(stage, "comparisons/" + slug, worker, pdf, size)
    checks = exports.hashes(stage)
    with study.locked(), study.publish():
        latest = read(study.state)
        if study.document()[1] != gen or any(
            latest.get(k) != state.get(k)
            for k in ("grid", "tables", "raw_files", "scripts", "renders", "rebuttal_files")
        ):
            raise project.Conflict("Study changed during rebuttal export.")
        destination(study, latest)
        ensure_current(study, latest, doc)
        for name in mapping.keys() | compare.keys():
            artwork(study, latest, doc, figures[name])
        if compare:
            milestones.load(study, latest, doc, info["milestone_id"])
        root.parent.mkdir(exist_ok=True)
        study.commit({root: stage, study.state: dict(latest, rebuttal_files=checks)})
    return dict(
        path=str(root),
        panels=len(mapping),
        plates=len(plan),
        comparisons=len(compare),
        formats=["pdf", "png", "svg"],
        png_dpi=300,
    )
