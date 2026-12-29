"""Collect only unreferenced study outputs while holding the publication lease."""

from . import history, previews
from .state import install, read


def cleanup(study, state, doc):
    """Retire registered names without deleting externally edited or unowned copies."""
    files = dict.fromkeys(orphans(study, state, doc))
    records = state.get("meeting_png", {})
    if records:
        live = {previews.png_path(study, doc, f).name for f in doc["figures"]}
        folded = {name.casefold() for name in live}
        for name in records.keys() - live:
            record = records.pop(name)
            files[study.state] = state
            if name.casefold() in folded or not name.endswith(".png") or "/" in name:
                continue
            path = study.path("figures/" + name, "figures", exists=False)
            if path.is_file() and previews.sha(path.read_bytes()) == record["sha256"]:
                files[path] = None
    return files


def orphans(study, state, doc):
    live = {f["name"] for f in doc["figures"]}
    renders = [r for n, r in state.get("renders", {}).items() if n in live]
    images = {r["pdf_sha256"] for r in renders}
    images.update(previews.vector_path(study, r).stem for r in renders)
    retained = {item["id"] for item in history.summary(study)}
    for p in (study.meta / "cache").iterdir():
        if p.suffix not in {".png", ".svg"} or p.stem in images:
            continue
        if (
            p.suffix == ".png"
            and p.name.startswith("hist-")
            and p.name.split("-", 2)[1] in retained
        ):
            continue
        if not p.is_symlink() and p.is_file():
            yield p


def collect(study):
    from .proposals import listing

    with study.locked():
        state = read(study.state)
        doc, _ = study.document()
        files = cleanup(study, state, doc)
        done = [
            study.proposals / r["proposal_id"]
            for r in listing(study)
            if r["status"] in {"accepted", "rejected"}
        ]
        count = sum(p.stat().st_size for p in files if files[p] is None) + sum(
            p.stat().st_size
            for d in done
            for p in d.rglob("*")
            if not p.is_symlink() and p.is_file()
        )
        if "renewals" in state:
            for folder in done:
                state["renewals"].pop(folder.name, None)
            if done:
                files[study.state] = state
        if files or done:
            install(study.meta, files, retire=done)
        return dict(
            proposals=len(done),
            cache=sum(p.parent == study.meta / "cache" for p in files),
            figures=sum(p.parent == study.root / "figures" for p in files),
            bytes_removed=count,
        )
