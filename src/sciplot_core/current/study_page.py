"""A manuscript canvas with independent, workbook-backed native figures."""

from copy import deepcopy
from math import isclose
import re

from sciplot_core.study import canvas, pageart
from . import project, study_panel


def binding(doc):
    """Pin source geometry and scientific inputs independently of presentation edits."""
    sheet = doc["study_page"]
    return project.digest(
        [
            sheet["number"],
            sheet["aspect"],
            sheet["baseline"],
            sheet["canvas_digest"],
            [study_panel.binding(f) for f in doc["figures"]],
        ]
    )


def create(number, layout, figures):
    if layout["outdated"] or layout.get("reviewPanels"):
        raise ValueError("请先复核画布、来源和待确认的分图。")
    baseline = [
        {k: tile[k] for k in ("label", *canvas.GEOMETRY)} for tile in layout["tiles"]
    ]
    doc = project.new()
    doc.update(
        figures=figures,
        study_page=dict(
            number=number,
            aspect=layout["aspect"],
            baseline=baseline,
            tiles=deepcopy(baseline),
            split_y=[],
            canvas_digest=project.digest(layout),
        ),
    )
    doc["study_page"]["binding"] = binding(doc)
    validate(doc)
    return doc


def validate(doc):
    try:
        page = doc["study_page"]
        if (
            set(doc) != {"study_page", "project_id", "figures", "scripts"}
            or doc["scripts"]
            or not isinstance(page, dict)
            or set(page)
            != {
                "number",
                "aspect",
                "tiles",
                "baseline",
                "split_y",
                "canvas_digest",
                "binding",
            }
            or not re.fullmatch("[a-f0-9]{64}", page["canvas_digest"])
        ):
            raise ValueError("Invalid study page.")
        labels = pageart.validate(page["aspect"], page["baseline"])
        pageart.validate(page["aspect"], page["tiles"])
        split = page["split_y"]
        if (
            not isinstance(split, list)
            or split != sorted(set(split))
            or set(split) - labels
        ):
            raise ValueError("Invalid page label settings.")
        if len(labels) < 2:
            raise ValueError("请从至少两块分图的画布生成整页。")
        for original, now, fig in zip(
            page["baseline"], page["tiles"], doc["figures"], strict=True
        ):
            single = dict(project_id=doc["project_id"], scripts={}, figures=[fig])
            study_panel.validate(single)
            meta = fig["study_panel"]
            if (
                meta["number"] != page["number"]
                or meta["label"] != original["label"]
                or meta["label"] != now["label"]
                # An accepted redraw retains its intrinsic aspect inside the
                # new frame, just like drawImage on the canvas.
                or (
                    "accepted" not in meta
                    and not isclose(
                        meta["aspect"],
                        page["aspect"] * original["w"] / original["h"],
                        abs_tol=1e-8,
                    )
                )
            ):
                raise ValueError("分图与原始画布不匹配。")
        if page["binding"] != binding(doc):
            raise ValueError("整页的分图或来源已改变。")
    except (TypeError, KeyError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError("Invalid study page snapshot.") from exc


def render(doc, *, tiff=False):
    page = doc["study_page"]
    recipes = {
        fig["study_panel"]["label"]: dict(
            fig["study_panel"], data=study_panel.data_for(fig)
        )
        for fig in doc["figures"]
    }
    return pageart.render_document(
        page["aspect"], page["tiles"], recipes, split_y=page["split_y"], tiff=tiff
    )


def overview(doc):
    p = doc["study_page"]
    return dict(
        number=p["number"], aspect=p["aspect"], tiles=p["tiles"], split_y=p["split_y"]
    )


def other_panels_hash(doc, selected):
    """Bind the other panels, in page order, including their current placement.

    Project reads already reconstruct and verify every figure against its pinned
    data. The page binding covers those inputs, not later style edits.
    Keep revision, user edits, spec, split labels and placement in the comparison.
    """
    page = doc["study_page"]
    peers = []
    for tile, fig in zip(page["tiles"], doc["figures"], strict=True):
        if fig["plot_id"] == selected["plot_id"]:
            continue
        peers.append(
            [
                fig["plot_id"],
                fig["revision"],
                fig["spec"],
                fig["study_panel"]["edits"],
                tile,
                tile["label"] in page["split_y"],
            ]
        )
    if len(peers) != len(doc["figures"]) - 1:
        raise ValueError("请选择当前整页内的分图。")
    return project.digest(
        [doc["project_id"], page["binding"], selected["plot_id"], peers]
    )


def _write(doc, stage, tiff=False):
    pdf, image = render(doc, tiff=tiff)
    (stage / "figure.pdf").write_bytes(pdf)
    if tiff:
        (stage / "figure.tiff").write_bytes(image)


def publish(doc, out, guards, *, recheck=None, selected=None):
    from . import publication
    from .scene import reference

    with publication.publish(out, guards, kind="page") as (dest, stage, _):
        generation = project.save(stage / "Paper.sciplot", doc)
        _write(doc, stage)
        delivery = publication.study_delivery(stage, generation)
        if recheck is not None:
            recheck()
    report = dict(
        project="Paper.sciplot",
        delivery=delivery,
        pdf="figure.pdf",
        project_generation=generation,
        page=overview(doc),
    )
    if selected is not None:
        from .figure import token

        report.update(
            ref=reference(dest / "Paper.sciplot", generation, selected),
            panel=selected["name"],
            **token(selected),
        )
    return report


def data_bytes(doc):
    from .figure import summary

    return project.encode(
        dict(
            page=overview(doc),
            figures=[summary(f, full=True) for f in doc["figures"]],
        )
    )


def export(guards, doc, generation, output_dir, tiff, with_data):
    from . import publication

    with publication.publish(output_dir, guards, kind="export") as (
        dest,
        stage,
        _,
    ):
        _write(doc, stage, tiff)
        if with_data:
            (stage / "figure.data.json").write_bytes(data_bytes(doc))
        delivery = publication.study_delivery(
            stage, generation, tiff=tiff, with_data=with_data
        )
        files = [
            str(dest / n)
            for n in publication.panel_files(
                "figure", tiff, with_data=with_data, csv=False
            ).values()
        ]
    return dict(
        project_id=doc["project_id"],
        generation=generation,
        page=overview(doc),
        files=files,
        delivery=delivery,
        pdf=str(dest / "figure.pdf"),
        **({"tiff": str(dest / "figure.tiff")} if tiff else {}),
    )


def edit_layout(scene, edits):
    page = deepcopy(scene.doc["study_page"])
    i = scene.doc["figures"].index(scene.fig)
    tile = page["tiles"][i]
    if "tile" in edits:
        change = edits.pop("tile")
        if change == "auto":
            page["tiles"][i] = page["baseline"][i].copy()
        elif (
            isinstance(change, dict) and change and set(change) <= set(canvas.GEOMETRY)
        ):
            tile.update(change)
        else:
            raise ValueError("请使用 tile 的 x、y、w、h 相对坐标或 auto。")
    if "y.split" in edits:
        flag = edits.pop("y.split")
        if type(flag) is not bool and flag != "auto":
            raise ValueError("请用布尔值或 auto 指定纵标题分行。")
        labels = set(page["split_y"])
        if flag is True:
            labels.add(tile["label"])
        else:
            labels.discard(tile["label"])
        page["split_y"] = sorted(labels)
    pageart.validate(page["aspect"], page["tiles"])
    return page
