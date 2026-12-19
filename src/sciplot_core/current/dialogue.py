"""Small messages over local snapshots. Only the engine holds the full drawing."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from . import changes, external_stats, feedback, project, publication
from .figure import compile_plot, token
from .prepare import only_keys
from .runtime import producer
from .scene import Scene, index, reference
from .snapshot import open_source


def _options(labels):
    if (
        not 1 <= len(labels) <= 6
        or not all(
            isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,23}", k)
            for k in labels
        )
        or len({k.lower() for k in labels}) != len(labels)
    ):
        raise ValueError("Supply 1–6 distinct ASCII option names (1–24 characters).")


def _alternative(scene, edits):
    """One isolated fork. Reuse the editor's exact transition and validation."""
    intent = scene.intent(edits)
    doc, gen = scene.doc, scene.gen
    if intent["changes"]:
        doc = deepcopy(doc)
        result, gen = changes.prepare("intent", intent, doc, gen)
        if result["change_kinds"] != ["presentation"]:
            raise ValueError("Options may only change the presentation.")
    fig = project.select(doc, scene.fig["plot_id"])
    external_stats.require_current(doc, [fig])
    return doc, gen, fig


def _adjust(scene, req):
    """A single requested visual edit, with measured feedback and no trial state."""
    edits = req["edits"]
    if not isinstance(edits, dict) or not edits:
        raise ValueError("Supply a nonempty map of visual edits.")
    watch, _, view = feedback.request(scene, req)
    try:
        doc, gen, fig = _alternative(scene, [edits])
    except project.Conflict:
        raise
    except ValueError as exc:
        from .edit_review import review

        issues = review(scene, edits)
        if issues:
            error = ValueError(
                "Correct the reported fields together. No output installed."
            )
            error.reason_code, error.issues = "invalid_edits", issues
            raise error from exc
        raise
    with publication.publish(req["out"], scene.guards, kind="adjust") as (
        dest,
        stage,
        renderer,
    ):
        with TemporaryDirectory(dir=stage) as tmp:
            report = publication.render(fig, Path(tmp), False, renderer, watch=watch)
            if report["scientific_hash"] != token(scene.fig)["scientific_hash"]:
                raise ValueError("Submitted measurements changed.")
            Path(tmp, "figure.pdf").rename(stage / "figure.pdf")
        if project.save(stage / "Paper.sciplot", doc) != gen:
            raise ValueError("Staged project mismatch.")
        return dict(
            ref=reference(dest / "Paper.sciplot", gen, fig),
            project="Paper.sciplot",
            pdf="figure.pdf",
            **feedback.facts(scene, report, watch),
            **feedback.preview(scene, stage / "figure.pdf", report, watch, view),
        )


def _try(scene, req, base=None, folder=None):
    variants = req["variants"]
    if not isinstance(variants, dict):
        raise ValueError("Supply named options.")
    _options(variants)
    selectors = req.get("watch")
    if "watch" not in req:
        selectors = {
            scene.alias[layer]: [{"i": i} for i in indices]
            for layer, indices in (base["watch"] if base else {}).items()
        }
    watch, values = scene.observe(selectors)
    previous = base["options"][req["pick"]]["edits"] if base else []
    records, reply = {}, {}
    origin = token(scene.fig)["scientific_hash"]
    external_stats.require_current(scene.doc, [scene.fig])
    with publication.publish(
        req["out"], scene.guards, kind="trial", baseline=folder
    ) as (
        _,
        stage,
        renderer,
    ):
        for name, delta in variants.items():
            try:
                edits = [*previous, delta] if delta != {} else previous
                _, gen, fig = _alternative(scene, edits)
                with TemporaryDirectory(dir=stage) as tmp:
                    evidence = publication.render(
                        fig, Path(tmp), False, renderer, watch=watch
                    )
                    if evidence["scientific_hash"] != origin:
                        raise ValueError("Submitted measurements changed.")
                    facts = feedback.facts(scene, evidence, watch)
                    Path(tmp, "figure.pdf").rename(stage / (name + ".pdf"))
            except ValueError as exc:
                reply[name] = dict(
                    error=getattr(exc, "reason_code", None) or str(exc)[:180]
                )
                continue
            reply[name] = facts
            records[name] = dict(edits=edits, generation=gen, evidence=evidence)
        if not records:
            error = ValueError("No option passed.")
            error.issues = [reply]
            raise error
        # Preserve assignment order, e.g. unlock phase before setting a limit.
        payload = encode_json_line(
            dict(
                format="sciplot-trial-1",
                ref=scene.ref,
                generation=scene.gen,
                producer=base["producer"] if base else producer(),
                values=values,
                watch=watch,
                options=records,
            )
        )
        (stage / "proof.json").write_bytes(payload)
    return dict(proof=sha256(payload).hexdigest()[:24], options=reply)


def _read(folder, name):
    path = folder / name
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or linked trial file: {name}.")
    raw = path.read_bytes()
    return raw, sha256(raw).hexdigest()


def _use(source, req):
    folder = Path(req["dir"]).expanduser().absolute()
    if folder.is_symlink():
        raise ValueError("Select an original trial directory.")
    payload, digest = _read(folder, "proof.json")
    if digest[:24] != req["proof"]:
        raise ValueError("Trial receipt changed.")
    state = decode_json(payload)
    if state["format"] != "sciplot-trial-1" or state["producer"] != producer():
        raise ValueError("Trial belongs to a different engine. Repeat the trial.")
    scene = Scene(source, ref=state["ref"])
    if scene.gen != state["generation"]:
        raise project.Conflict("Repeat the trial with the current source.")
    scene.guards[folder / "proof.json"] = digest
    op = req["op"]
    names = req["pick"] if op == "view" else [req["pick"]]
    if not isinstance(names, list):
        raise ValueError("Supply selected labels in a list.")
    _options(names)
    pdfs = {}
    for name in names:
        if name not in state["options"]:
            raise ValueError(f"Option {name!r} unavailable.")
        record = state["options"][name]
        pdf, actual = _read(folder, name + ".pdf")
        if record["evidence"]["pdf_sha256"] != actual:
            raise ValueError(f"{name}.pdf changed.")
        scene.guards[folder / (name + ".pdf")] = actual
        pdfs[name] = pdf

    if op == "refine":
        return _try(scene, req, state, folder)
    if op == "detail":
        publication.recheck(scene.guards)
        if "target" in req:
            name = req["target"]
            parts = feedback.parts_for(scene, record["evidence"], state["watch"])
            if not isinstance(name, str) or name not in parts:
                raise ValueError("Select a watched series and mark, e.g. s1.errorbar.")
            return dict(rows=parts[name])
        return dict(
            edits=record["edits"],
            samples=state["values"],
            **scene.channels(state["watch"]),
            **feedback.facts(scene, record["evidence"], state["watch"], detail=True),
        )

    with publication.publish(req["out"], scene.guards, kind=op, baseline=folder) as (
        dest,
        stage,
        _,
    ):
        if op == "view":
            from .proof_views import make_view

            with TemporaryDirectory(dir=stage) as tmp:
                inputs = []
                for name, raw in pdfs.items():
                    path = Path(tmp, name + ".pdf")
                    path.write_bytes(raw)
                    inputs.append((name, path))
                return make_view(
                    inputs,
                    stage / "view.png",
                    width=req.get("width", 720),
                    box=feedback.region(
                        [state["options"][n]["evidence"] for n in names],
                        state["watch"],
                        req.get("box"),
                        scene,
                    ),
                )

        doc, gen, fig = _alternative(scene, record["edits"])
        ir = compile_plot(fig)
        evidence = record["evidence"]
        if (
            gen != record["generation"]
            or ir["ir_hash"] != evidence["ir_hash"]
            or ir["scientific_hash"] != evidence["scientific_hash"]
        ):
            raise project.Conflict("Drawing differs from trial. Repeat it.")
        if project.save(stage / "Paper.sciplot", doc) != gen:
            raise ValueError("Staged project mismatch.")
        (stage / "figure.pdf").write_bytes(pdf)
        if _read(stage, "figure.pdf")[1] != evidence["pdf_sha256"]:
            raise ValueError("Staged PDF mismatch.")
        return dict(
            ref=reference(dest / "Paper.sciplot", gen, fig),
            project="Paper.sciplot",
            pdf="figure.pdf",
        )


def handle(source, req):
    op = req["op"]
    if op == "guide":
        from .guide import guide

        return guide(req)
    if op in {"plan", "draw"}:
        from .planning import prepare

        return prepare(source, req)
    if op == "create":
        from .service import create

        only_keys(req, {"op", "figures", "paper", "style_from", "script"})
        result = create(
            dict(project_file=source, **{k: v for k, v in req.items() if k != "op"})
        )
        figures = result["figures"]
        response = dict(panels=index(figures))
        if len(figures) == 1:
            response["ref"] = reference(
                project.project_path(source), result["generation"], figures[0]
            )
        for key in ("statistics_pending", "unselected_records"):
            if result[key]:
                response[key] = result[key]
        return response
    if op == "open":
        only_keys(req, {"op", "panel", "ref"})
        if "ref" in req:
            if not isinstance(req["ref"], str):
                raise ValueError("Supply a panel reference.")
            return Scene(
                source, ref=req["ref"], panel=req.get("panel"), allow_panel=True
            ).overview()
        if "panel" not in req:
            from .linked import preflight

            doc = open_source(source, allow_panel=True)[1]
            preflight(doc)
            if "study_page" in doc:
                from .study_page import overview

                return dict(panels=index(doc["figures"]), page=overview(doc))
            return dict(panels=index(doc["figures"]))
        return Scene(source, panel=req["panel"], allow_panel=True).overview()
    if op in ("try", "get", "adjust"):
        extra = {
            "try": {"out", "variants"},
            "adjust": {"out", "edits", "preview"},
            "get": {"fields"},
        }
        only_keys(
            req,
            {"op", "ref", "watch"} | extra[op],
        )
        if not isinstance(req["ref"], str):
            raise ValueError("Supply a panel reference.")
        scene = Scene(source, ref=req["ref"], allow_panel=op != "try")
        if op == "adjust" and "study_panel" in scene.fig:
            from .study_panel import adjust

            return adjust(scene, req)
        if op == "adjust":
            return _adjust(scene, req)
        if op == "try":
            return _try(scene, req)
        fields = scene.properties(req.get("fields", []))
        indices, samples = scene.observe(req.get("watch", {}))
        if not fields and not samples:
            raise ValueError("Request fields or samples.")
        return {
            **({"fields": fields} if fields else {}),
            **({"samples": samples} if samples else {}),
            **scene.channels(indices),
        }
    if op in ("detail", "view", "commit", "refine"):
        extra = {
            "view": {"width", "box", "out"},
            "detail": {"target"},
            "commit": {"out"},
            "refine": {"watch", "variants", "out"},
        }
        only_keys(req, {"op", "dir", "proof", "pick"} | extra[op])
        return _use(source, req)
    raise ValueError(
        "Use guide, plan, draw, adjust, create, open, get, try, refine, detail, view or commit."
    )
