"""Collect only unreferenced study outputs while holding the publication lease."""

from sciplot_core.current.dialogue import _panel_slug
from . import history
from .state import install, read


def orphans(study, state, doc):
    live = {f["name"] for f in doc["figures"]}
    images = {r["pdf_sha256"] for n, r in state.get("renders", {}).items() if n in live}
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
    stems = {_panel_slug(f, doc).casefold() for f in doc["figures"]}
    for p in (study.root / "figures").iterdir():
        if p.suffix.lower() in {".pdf", ".svg"} and p.stem.casefold() not in stems:
            if not p.is_symlink() and p.is_file():
                yield p


def collect(study):
    from .proposals import listing

    with study.locked():
        state = read(study.state)
        doc, _ = study.document()
        files = dict.fromkeys(orphans(study, state, doc))
        done = [
            study.proposals / r["proposal_id"]
            for r in listing(study)
            if r["status"] in {"accepted", "rejected"}
        ]
        count = sum(p.stat().st_size for p in files) + sum(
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
