"""SEP-1865 resource and small, paper-bound view operations."""

from base64 import b64encode
from codecs import utf_8_decode
from io import BytesIO
from pathlib import Path

from PIL import Image

from sciplot_core import __version__
from sciplot_core.current import project
from . import mcp_results
from .state import read
from . import composer, brief, exports, operate, previews, proposals

URI = "ui://sciplot/workbench.html"
RESOURCE = dict(
    uri=URI,
    name="SciPlot",
    mimeType="text/html;profile=mcp-app",
    _meta=dict(ui=dict(prefersBorder=False)),
)
LINK = {
    "ui": {"resourceUri": URI},
    "com.google.antigravity/ui": {
        "entrypoints": [dict(type="aux_pane", title="SciPlot", hideFloatingComposer=True)]
    },
}
UI = Path(__file__).with_name("ui")


def resource():
    def inline(name):
        lines = (UI / (name + ".js")).read_text().splitlines()
        return "\n".join(
            line.removeprefix("export ")
            for line in lines
            if not line.startswith(("import ", "export {"))
        )

    scripts = "\n".join(
        inline(k)
        for k in (
            "i18n",
            "common",
            "print",
            "gallery",
            "composer",
            "comparison",
            "pins",
            "vector",
            "probe",
            "viewer",
            "palette",
            "bridge",
        )
    )
    page = (
        (UI / "embedded.html")
        .read_text()
        .replace("/*css*/", (UI / "style.css").read_text())
        .replace("/*js*/", scripts.replace("__SCIPLOT_VERSION__", __version__))
    )
    return dict(RESOURCE, text=page)


def image(raw, width):
    with Image.open(BytesIO(raw)) as loaded:
        if max(loaded.size) > width:
            tile = loaded
            tile.thumbnail((width, width))
            out = BytesIO()
            tile.save(out, "PNG")
            raw = out.getvalue()
    return "data:image/png;base64," + b64encode(raw).decode()


def view(study):
    state = brief(study, sidebar=True)
    reviews = []
    for row in state["reviews"]:
        panels = {
            n: dict(
                has_derivation=p.get("has_derivation", True),
                **{
                    k: p[k]
                    for k in (
                        "before_size",
                        "after_size",
                        "change_kinds",
                        "invariance_report",
                        "changes",
                        "layout_issues",
                        "soft_warnings",
                        "quality_notes",
                    )
                },
            )
            for n, p in row["panels"].items()
        }
        reviews.append(
            dict(
                proposal_id=row["proposal_id"],
                generation=row["generation"],
                title=row["title"],
                rebuild=bool(row.get("rebuild")),
                kind=row["kind"],
                preference=row.get("preference"),
                renames=row.get("renames", {}),
                panels=panels,
                grid=proposals.panel_groups(row["grid"]),
                stale=row["stale"],
                selectable=row["selectable"],
                coupled=row.get("coupled", []),
                review_token=row["review_token"],
                blocked_panels=row["blocked_panels"],
                group_review=row.get("group_review", {}),
                warnings=row["warnings"],
                plates=row.get("plates", []),
                **{k: row[k] for k in ("steps", "retarget") if k in row},
                **(
                    {"before_grid": proposals.panel_groups(row["before_grid"])}
                    if "before_grid" in row
                    else {}
                ),
            )
        )
    return dict(
        title=state["title"],
        palette=state["palette"],
        palettes=state["palettes"],
        palette_undo=state["palette_undo"],
        soft_warnings=state["soft_warnings"],
        project_file=state["project_file"],
        context=state["context"],
        locked_panels=state["locked_panels"],
        grid=state["grid"],
        grid_hash=state["grid_hash"],
        single_mm=state["single_mm"],
        journal=state["journal"],
        initial_plate=state["initial_plate"],
        plate_label=state["plate_label"],
        reviews=reviews,
        generation=state["generation"],
    )


def vector(study, worker, panel, cursor, expected, proposal_id=None):
    """Page only the embedded transport. Later chunks read the same sealed file by offset."""
    # Valid XML needs at most two JSON bytes per UTF-8 byte, including escaped quotes.
    limit = mcp_results.BUDGET // 2 - 256
    start = 0
    if proposal_id is not None:
        with study.locked(readonly=True):
            record = proposals.pending(study, proposal_id, panel, expected)
            raw = proposals.candidate_svg(study, record, panel)
        version = record["panels"][panel]["receipt"]["svg_sha256"]
        if cursor:
            token, offset = cursor.split(":")
            start = int(offset)
            if token != version or not 0 < start < len(raw):
                raise project.Conflict("分图已变化，请重新打开。")
        return chunk(raw[start : start + limit], start, len(raw), version)
    if not cursor:
        raw = previews.svg(study, worker, panel, expected, viewer=True)
        if raw is None:
            return dict(pdf=True)
        if len(raw) <= limit:
            return dict(svg=raw.decode())
    with study.locked():
        if cursor and expected is not None:
            study.view_document(expected)
        receipt = read(study.state)["renders"][panel]
        path = previews.vector_path(study, receipt)
        stat = path.stat()
        version = project.digest(
            [
                str(path),
                panel,
                receipt["ir_hash"],
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
                stat.st_ctime_ns,
            ]
        )
        with path.open("rb") as stream:
            if cursor:
                token, offset = cursor.split(":")
                start = int(offset)
                if token != version or not 0 < start < stat.st_size:
                    raise project.Conflict("分图已变化，请重新打开。")
                stream.seek(start)
                raw = stream.read(limit)
            else:
                seal = raw[raw.rindex(previews.SEAL_PREFIX) :]
                stream.seek(-len(seal), 2)
                if stat.st_size != len(raw) or stream.read() != seal:
                    raise project.Conflict("分图已变化，请重新打开。")
                raw = raw[:limit]
    return chunk(raw, start, stat.st_size, version)


def chunk(raw, start, total, version):
    text, length = utf_8_decode(raw, "strict", start + len(raw) == total)
    result = dict(svg=text)
    if start + length < total:
        result["next_cursor"] = f"{version}:{start + length}"
    return result


def action(study, worker, args):
    op = args.pop("action")
    if op == "view":
        return view(study)
    expected = args.get("base_generation")
    if op == "vector":
        return vector(
            study,
            worker,
            args["panel"],
            args.get("vector_cursor"),
            expected,
            args.get("proposal_id"),
        )
    if op == "panel_points":
        from .panel_points import panel_points

        return panel_points(
            study, args["panel"], expected, args.get("points_offset", 0), args.get("proposal_id")
        )
    if op == "pdf_view":
        data = exports.panel_pdf(study, args["panel"], expected)
        raw = worker.pdf_view(data, args["viewport"])
        return dict(src="data:image/png;base64," + b64encode(raw).decode())
    if op == "image":
        name = args["panel"]
        if "proposal_id" in args:
            with study.locked():
                if expected is not None:
                    study.view_document(expected)
                record = proposals.load(study, args["proposal_id"])
                if record["status"] != "pending":
                    raise ValueError("Proposal already reviewed.")
                raw = proposals.artifact(study, record, name, args["side"])
        else:
            raw = previews.preview(study, worker, name, expected)
        return dict(src=image(raw, 720))
    if op == "plate":
        return composer.save(study, args)
    if op == "palette":
        return proposals.propose(study, proposals.palette_request(args), worker)
    if op == "rollback":
        from . import history

        with study.locked():
            rows = history.summary(study)
        if (
            not expected
            or not rows
            or not rows[0].get("palette")
            or rows[0]["id"] != args.get("history_id")
        ):
            raise ValueError("Choose the last accepted palette change.")
        return operate(
            study,
            dict(op="rollback", history_id=args["history_id"], base_generation=expected),
            renderer=worker,
        )
    if op == "context":
        return study.focus(dict(args, op=op))
    return operate(study, dict(args, op=op), renderer=worker)
