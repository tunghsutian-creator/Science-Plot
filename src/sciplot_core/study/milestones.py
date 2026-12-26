"""Write-once submission snapshots. Never use undo slots, cache entries or hard links."""

from pathlib import Path
import re
from tempfile import TemporaryDirectory

from sciplot_core.current import figure, project
from sciplot_core.foundation.strict_json import decode_json
from . import (
    derivation,
    ensure_current,
    exports,
    manuscript_ledger,
    previews,
    proposals,
    transaction,
)
from .state import now, read

ID = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$"


def identifier(key):
    if not isinstance(key, str) or not re.fullmatch(ID, key):
        raise ValueError("Use a milestone_id such as R0, R1-Major or Accepted.")
    return key


def load(study, state, doc, key):
    """Called under the paper lease. Both metadata and the v4 file are pinned by bytes."""
    record = state.get("milestones", {}).get(identifier(key))
    if not record:
        raise ValueError(f"Unknown milestone: {key}")
    root = study.meta / "milestones" / key
    raw = study.path(root / "milestone.json", ".sciplot").read_bytes()
    if previews.sha(raw) != record["metadata_sha256"]:
        raise project.Conflict(f"{key}: milestone metadata changed.")
    info = decode_json(raw)
    data = project.read_bytes(study.path(root / "Paper.sciplot", ".sciplot"))
    if previews.sha(data) != info["paper_sha256"]:
        raise project.Conflict(f"{key}: milestone snapshot changed.")
    past, generation = project.unpack(data)
    if (
        info["milestone_id"] != key
        or info["generation"] != generation
        or past["project_id"] != doc["project_id"]
    ):
        raise project.Conflict(f"{key}: detached submission snapshot.")
    proposals.validate_grid(info["grid"], past)
    return info, past


def number(row):
    return row["figure"] or row["source_data"].replace("Fig ", "Fig. ", 1)


def verify(study, state, doc):
    mapping = manuscript_ledger.mapping(doc, state["grid"])
    panels, derivations = {}, {}
    for fig in doc["figures"]:
        name, pid = fig["name"], fig["plot_id"]
        receipt = state.get("renders", {}).get(name)
        if not receipt or receipt.get("ir_hash") != figure.compile_plot(fig)["ir_hash"]:
            raise project.Conflict(f"Missing or stale rendering: {name}. Sync first.")
        previews.check_receipt(fig, receipt)
        exports.approved_pdf(study, doc, fig, receipt)
        path = previews.svg_path(study, doc, fig)
        data = path.read_bytes() if path.exists() else None
        if not data or previews.sha(data) != receipt.get("svg_sha256"):
            raise project.Conflict(f"Check {name} SVG and sync before sealing.")
        previews.audit_svg(data)
        derivation.validate(fig)
        for entry in fig.get("derivations", {}).values():
            evidence = entry["receipt"]
            derivations[evidence["manifest"]] = evidence["manifest_sha256"]
        panels[pid] = dict(
            name=name,
            figure_number=number(mapping[pid]),
            pdf_sha256=receipt["pdf_sha256"],
            svg_sha256=receipt["svg_sha256"],
        )
    return panels, derivations


def create(study, state, doc, gen, req):
    key = identifier(req.get("milestone_id"))
    title, note = req.get("title", key), req.get("note", "")
    if (
        not isinstance(title, str)
        or not isinstance(note, str)
        or len(title) > 200
        or len(note) > 4000
    ):
        raise ValueError("Use a short milestone title and note.")
    grid = state["grid"]
    if req.get("base_generation", gen) != gen or req.get(
        "base_grid_hash", project.digest(grid)
    ) != project.digest(grid):
        raise project.Conflict("论文或拼版已变化，请重新核对后封存。")
    root = study.meta / "milestones"
    dest = root / key
    registry = state.setdefault("milestones", {})
    if (
        root.is_symlink()
        or dest.is_symlink()
        or dest.exists()
        or any(k.casefold() == key.casefold() for k in registry)
    ):
        raise project.Conflict(f"{key}: milestone already exists or path is unsafe.")
    proposals.validate_grid(grid, doc)
    scanned = ensure_current(study, state, doc)
    panels, derivations = verify(study, state, doc)
    paper = project.read_bytes(study.file)
    if project.unpack(paper)[1] != gen:
        raise project.Conflict("Paper changed while sealing.")
    info = dict(
        milestone_id=key,
        title=title.strip() or key,
        note=note,
        created_at=now(),
        generation=gen,
        grid=grid,
        panels=panels,
        paper_sha256=previews.sha(paper),
        tables={t["path"]: scanned[t["path"]] for t in state["tables"].values()},
        derivations=derivations,
        inputs=scanned,
    )
    if (
        state.get("submission_hash")
        and state.get("submission_generation") == gen
        and state.get("submission_grid") == project.digest(grid)
    ):
        exports.verify_submission(study, state, False)
        info["submission_hash"] = state["submission_hash"]
    raw = project.encode(info)
    registry[key] = dict(
        {k: info[k] for k in ("milestone_id", "title", "note", "created_at", "generation")},
        metadata_sha256=previews.sha(raw),
        panel_count=len(panels),
    )
    with TemporaryDirectory(dir=study.meta) as tmp:
        folder = Path(tmp) / "seal"
        folder.mkdir()
        for filename, data in (("Paper.sciplot", paper), ("milestone.json", raw)):
            path = folder / filename
            transaction.write(path, data)
            path.chmod(0o444)
        transaction.sync(folder)
        with study.publish():
            if (
                root.is_symlink()
                or dest.exists()
                or dest.is_symlink()
                or project.read_bytes(study.file) != paper
                or ensure_current(study, state, doc) != scanned
            ):
                raise project.Conflict("Study or destination changed while sealing.")
            for fig in doc["figures"]:
                receipt = state["renders"][fig["name"]]
                for locate in (previews.pdf_path, previews.svg_path):
                    if previews.link_bytes(locate(study, doc, fig), receipt) is None:
                        raise project.Conflict("Panel removed while sealing.")
            if "submission_hash" in info:
                exports.verify_submission(study, state, False)
            root.mkdir(exist_ok=True)
            study.commit({dest: folder, study.state: state}, generation=gen)
            dest.chmod(0o555)
    return info


def manage(study, req):
    action = req.get("action", "list")
    with study.locked(readonly=action != "create"):
        state = read(study.state)
        if action == "list":
            rows = state.get("milestones", {}).values()
            return dict(milestones=sorted(rows, key=lambda row: row["created_at"], reverse=True))
        doc, gen = study.view_document()
        if action == "inspect":
            return load(study, state, doc, req.get("milestone_id"))[0]
        if action == "create":
            return create(study, state, doc, gen, req)
        raise ValueError("Choose list, create or inspect.")
