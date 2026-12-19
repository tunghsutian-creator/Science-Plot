"""A single native canvas in a portable manuscript, with the page kept intact."""

from hashlib import sha256
from pathlib import Path

from . import journal, manuscript, project, publication, study_page, submission
from .delivery_index import Panel
from .runtime import producer
from .snapshot import DeliveryError, PAGE_FORMAT, PROJECT_FILE

DATA = "internal/figure.data.json"


def previews(root, stem, tiles):
    """Crop the finished PDF so previews keep page-specific labels and layout."""
    from PyQt6.QtCore import Qt
    from .proof import panel_image

    by_code = {stem + tile["label"]: tile for tile in tiles}
    image = None

    def preview(code):
        nonlocal image
        if image is None:
            image = panel_image(root, stem, 4096, 4096)
        tile = by_code[code]
        x, y, w, h = (
            round(tile[k] * dim)
            for k, dim in zip(
                ("x", "y", "w", "h"),
                (image.width(), image.height()) * 2,
                strict=True,
            )
        )
        if w < 1 or h < 1:
            raise ValueError("分图过小，无法核对预览。")
        return image.copy(x, y, w, h).scaled(
            252 * journal.PREVIEW_SCALE,
            192 * journal.PREVIEW_SCALE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    return preview


def panels_for(doc, generation, stem):
    return {
        stem + f["study_panel"]["label"]: Panel.capture(doc, generation, f)
        for f in doc["figures"]
    }


def handoff(snapshot, output_dir, verify, digest):
    doc = snapshot.doc
    page = study_page.overview(doc)
    stem = "Fig" + page["number"]
    pdf = f"figures/{stem}.pdf"
    panels = panels_for(doc, snapshot.generation, stem)
    plan = journal.scope(panels)
    layout = {pdf, PROJECT_FILE, DATA, journal.INTERNAL}
    if plan["file"]:
        layout.add(plan["file"])
    data = study_page.data_bytes(doc)
    fixed = dict(
        format=PAGE_FORMAT,
        snapshot=snapshot.identity,
        order=list(panels),
        page=page,
        publication=plan,
    )

    def check(root, state):
        if (
            any(state.get(k) != v for k, v in fixed.items())
            or set(state["files"]) != layout
            or state["files"][DATA] != sha256(data).hexdigest()
            or state["files"][pdf] != state.get("pdf_sha256")
            or project.read(root / PROJECT_FILE)[1] != snapshot.generation
        ):
            raise DeliveryError([dict(file=PROJECT_FILE, issue="snapshot_mismatch")])
        trace = submission.verify_book(root / journal.INTERNAL, panels)
        values = journal.verify(root, panels, plan, state["embedded"])
        return dict(
            verified=len(panels),
            scope="study_page",
            source_verified=False,
            pdf=pdf,
            trace_file=journal.INTERNAL,
            publication={**plan, **values},
            producer=state["producer"],
            **trace,
        )

    if verify is not None:
        if output_dir is not None:
            raise ValueError("Choose either publication or verification.")
        root = Path(verify).expanduser()
        state = manuscript.receipt(root, digest, page=True)
        result = check(root, state)
        publication.recheck(snapshot.guards)
        manuscript.receipt(root, digest, page=True)
        return result
    if digest is not None:
        raise ValueError("请在核验交接包时提供清单摘要。")
    target = publication.destination(output_dir, portable=True)
    with publication.publish(target, snapshot.guards, kind="manuscript") as (
        dest,
        stage,
        _,
    ):
        (stage / "internal").mkdir()
        (stage / "figures").mkdir()
        if project.save(stage / PROJECT_FILE, doc) != snapshot.generation:
            raise project.Conflict("交接工程与选中的版本不同。")
        vector, _ = study_page.render(doc)
        (stage / pdf).write_bytes(vector)
        (stage / DATA).write_bytes(data)
        submission.write_book(stage / journal.INTERNAL, panels)
        images = journal.write(
            stage, panels, plan, preview=previews(stage, stem, page["tiles"])
        )
        state = dict(
            **fixed,
            pdf_sha256=sha256(vector).hexdigest(),
            embedded=images,
            producer=producer(),
            files=manuscript.hashes(stage),
        )
        result = check(stage, state)
        raw = project.encode(state)
        (stage / "manifest.json").write_bytes(raw)
    return dict(
        delivery=str(dest),
        project_file=str(dest / PROJECT_FILE),
        manifest_sha256=sha256(raw).hexdigest(),
        **snapshot.identity,
        **result,
    )
