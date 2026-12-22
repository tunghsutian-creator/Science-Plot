"""SEP-1865 resource and small, paper-bound view operations."""

from base64 import b64encode
from io import BytesIO
from pathlib import Path

from PIL import Image

from sciplot_core import __version__
from . import composer, brief, operate, previews, proposals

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
            "gallery",
            "composer",
            "comparison",
            "pins",
            "vector",
            "viewer",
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
            n: {k: p[k] for k in ("before_size", "after_size", "change_kinds", "changes")}
            for n, p in row["panels"].items()
        }
        reviews.append(
            dict(
                proposal_id=row["proposal_id"],
                title=row["title"],
                rebuild=bool(row.get("rebuild")),
                panels=panels,
                stale=row["stale"],
                warnings=row["warnings"],
                plates=row.get("plates", []),
            )
        )
    return dict(
        title=state["title"],
        project_file=state["project_file"],
        context=state["context"],
        locked_panels=state["locked_panels"],
        grid=state["grid"],
        grid_hash=state["grid_hash"],
        initial_plate=state["initial_plate"],
        plate_label=state["plate_label"],
        reviews=reviews,
        generation=state["generation"],
    )


def action(study, worker, args):
    op = args.pop("action")
    if op == "view":
        return view(study)
    if op == "vector":
        return dict(svg=previews.svg(study, worker, args["panel"]).decode("utf-8"))
    if op == "image":
        name = args["panel"]
        if "proposal_id" in args:
            record = proposals.load(study, args["proposal_id"])
            if record["status"] != "pending":
                raise ValueError("Proposal already reviewed.")
            raw = proposals.artifact(study, record, name, args["side"])
        else:
            raw = previews.preview(study, worker, name)
        return dict(src=image(raw, 720))
    if op == "plate":
        return composer.save(study, args)
    if op == "context":
        return study.focus(dict(args, op=op))
    return operate(study, dict(args, op=op), renderer=worker)
