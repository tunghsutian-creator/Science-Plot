"""One self-contained study page with optional local controls."""

import json
from base64 import b64encode
from hashlib import sha256
from html import escape
from pathlib import Path
from string import Template
from . import chart, inbox

# Only passive documents get a link. Other files can still be located by path.
_DOCUMENTS = frozenset(
    ".csv .tsv .txt .md .json .xlsx .xls .docx .doc .pptx .pdf "
    ".png .jpg .jpeg .tif .tiff .webp .bmp .gif .sciplot".split()
)


def _location(root: Path, relative: str) -> dict:
    if not root.is_absolute() or any(p in ("", ".", "..") for p in relative.split("/")):
        return {}
    try:
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root.resolve(strict=True)) or not path.is_file():
            return {}
        mode = path.stat().st_mode
    except (OSError, ValueError, RuntimeError):
        return {}
    if path.suffix.lower() in _DOCUMENTS and not mode & 0o111:
        return {"path": str(path), "url": path.as_uri()}
    return {"path": str(path)}


def render(folder: Path, data: dict, staged: Path | None = None) -> str:
    """Render verified records. Only preview a bounded number of new tabular inputs."""

    def location(root, key, group, route_key):
        # A newly restored project is still private. Verify its staged files,
        # but render only final paths into the movable page.
        local = staged is not None and root in (folder, folder / inbox.NAME)
        source = staged / root.relative_to(folder) if local else root
        row = _location(source, key)
        if local and row:
            path = root / Path(row["path"]).relative_to(source)
            row["path"] = str(path)
            if "url" in row:
                row["url"] = path.as_uri()
        if "url" in row:
            row.update(route=group, key=route_key)
        return row

    files = []
    for key, meta in data["files"].items():
        alias, _, name = key.partition("/")
        loc = location(Path(data["roots"].get(alias, "")), name, "source", key)
        files.append(
            dict(
                key=key,
                location=loc,
                tags={k: meta[k] for k in _FIELDS if meta.get(k)},
                note=meta.get("note", ""),
                related=meta.get("related", ""),
            )
        )

    def located(item):
        return dict(
            item, location=location(folder, item["path"], "archive", item["path"])
        )

    history = [
        dict(located(item), files=[located(f) for f in item.get("files", [])])
        for item in data["history"]
    ]
    queue = list(data.get("queue", []))
    if queue:
        from . import recognize

        for i, item in enumerate(queue[:36]):
            key = item["key"]
            hint = recognize.inspect(staged or folder, key, data["files"][key])
            if hint:
                queue[i] = dict(item, hint=hint)
    payload = dict(
        board=data.get("board", {"todos": [], "journal": ""}),
        generation=data["generation"],
        fields=_FIELDS,
        inbox=data["roots"].get(inbox.NAME) if "queue" in data else None,
        queue=queue,
        decisions=data.get("decisions", {}),
        plot=chart.preview(staged or folder, history),
        plot_data=[located(item) for item in data.get("plot_data", [])],
        paper=data.get("paper", []),
        active=data.get("active"),
        updated=data["updated"],
        files=files,
        topics=data["topics"],
        history=history,
        pending=data.get("pending", []),
    )
    return _PAGE.substitute(
        connections="'self'",
        css=_CSS,
        archives=len(history),
        title=escape(data["title"]),
        headline=escape(data["title"].replace("/", " / ")),
        updated=escape(data["updated"]),
        generation=escape(data["generation"]),
        count=f"{len(files):,}",
        tasks=len(data["topics"]),
        stale=sum(bool(t["stale"]) for t in data["topics"].values()),
        agents=escape(str(folder / "AGENTS.md")),
        command=escape(data["command"]),
        payload=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace(
            "<", r"\u003c"
        ),
        digest=b64encode(sha256(_SCRIPT.encode()).digest()).decode(),
        script=_SCRIPT,
    )


_FIELDS = {
    "category": "分类",
    "sample": "试样 / 配方",
    "experiment": "实验",
    "condition": "条件",
    "figure": "图号",
    "specimen": "试件号",
    "span": "跨距",
}


_UI = Path(__file__).with_name("ui")

_PAGE = Template((_UI / "index.html").read_text(encoding="utf-8"))
_CSS = "\n".join(
    (_UI / path).read_text(encoding="utf-8")
    for path in (
        "glass.css",
        "canvas.css",
        "guides.css",
        "live.css",
        "marquee.css",
        "discussion.css",
        "codex.css",
        "trace.css",
    )
)
_SCRIPT = "\n".join(
    (_UI / path).read_text(encoding="utf-8")
    for path in (
        "workspace.js",
        "curve.js",
        "board.js",
        "guides.js",
        "live.js",
        "marquee.js",
        "trace.js",
        "discussion.js",
        "canvas.js",
        "library.js",
        "codex.js",
    )
)
