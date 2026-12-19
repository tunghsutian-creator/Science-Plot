"""One complete, reproducible handoff from independent, read-only projects."""

import csv
from hashlib import sha256
from pathlib import Path
import shutil

from sciplot_core.foundation.strict_json import decode_json
from . import journal, project, submission
from .external_stats import require_current
from .figure import compile_plot, change_kinds
from .linked import preflight, panel_code, check_units
from sciplot_core.rendering_contract.quantities import canonical_unit
from .samples import identities
from .prepare import only_keys
from sciplot_core.foundation.file_hashing import file_sha256
from .delivery_index import Panel
from .snapshot import (
    PAGE_FORMAT,
    PROJECT_FILE,
    DeliveryError,
    read_manifest,
    open_source,
    Snapshot,
    source_guards,
)
from .publication import (
    destination,
    write_panel,
    panel_files,
    expected_hashes,
    publish,
    recheck,
)


def named_panels(doc):
    named = {f["name"]: f["plot_id"] for f in doc["figures"]}
    if len(named) != len(doc["figures"]):
        raise ValueError("Provide a panel map for duplicate names.")
    return named


def inputs(request, expected_generation=None):
    if isinstance(request, Snapshot):
        direct = request
    else:
        path = Path(request).expanduser()
        direct = None
        if path.suffix.lower() == ".sciplot" or path.is_dir():
            source, doc, gen, _ = open_source(path)
            direct = Snapshot(doc, gen, {source: gen})
    if direct:
        files = direct.guards
        config = dict(projects=[dict(project_id=direct.doc["project_id"])])
    else:
        files = {}
        if expected_generation is not None:
            raise ValueError(
                "For a release request pin expected_generation in each project entry."
            )
        path = path.resolve(strict=True)
        raw = path.read_bytes()
        config = decode_json(raw)
        files[path] = sha256(raw).hexdigest()
    only_keys(config, {"projects", "tiff", "titles"})
    if direct and expected_generation is not None:
        config["projects"][0]["expected_generation"] = expected_generation
    if type(config.get("tiff", False)) is not bool:
        raise ValueError("Use a boolean for tiff.")
    panels = {}
    profiles = {}
    units, names, labels = {}, {}, {}
    seen = set()
    owners = set()
    reports = []
    for item in config["projects"]:
        only_keys(
            item,
            {
                "file",
                "project_id",
                "expected_generation",
                "panels",
                "reference",
                "reference_sha256",
                "regions",
            },
        )
        if direct:
            doc, gen = direct.doc, direct.generation
        else:
            source, doc, gen, _ = open_source(path.parent / item["file"])
            files[source] = gen
        if doc["project_id"] != item["project_id"] or doc["project_id"] in owners:
            raise ValueError("Select each project once and pin its project_id.")
        if item.get("expected_generation", gen) != gen:
            raise project.Conflict(
                "Reopen the project before publishing.", generation=gen
            )
        owners.add(doc["project_id"])
        preflight(doc)
        for key, value in doc.get("paper", {}).get("units", {}).items():
            if units.setdefault(key, canonical_unit(value)) != canonical_unit(value):
                raise ValueError(f"Conflicting paper unit declarations for {key}.")
        selected = item["panels"] if "panels" in item else named_panels(doc)
        if not selected:
            raise ValueError("Declare the panels for each project.")
        chosen = {code: project.select(doc, pid) for code, pid in selected.items()}
        require_current(doc, chosen.values())
        if {"reference", "reference_sha256", "regions"}.intersection(item):
            if not {"reference", "regions"} <= item.keys():
                raise ValueError(
                    "Supply the reference workbook and its regions together."
                )
            mapped = {
                submission.resolve_region(doc, r)["plot_id"] for r in item["regions"]
            }
            if not mapped <= set(selected.values()):
                raise ValueError("Reference checks must identify selected panels.")
            ref = (path.parent / item["reference"]).resolve(strict=True)
            fingerprint, report = submission.check_reference(doc, ref, item)
            if files.setdefault(ref, fingerprint) != fingerprint:
                raise project.Conflict("The reference workbook changed.")
            reports.append(
                dict(
                    project_id=doc["project_id"],
                    sha256=fingerprint,
                    regions=item["regions"],
                    compared=[code for code, pid in selected.items() if pid in mapped],
                    not_mapped=[
                        code for code, pid in selected.items() if pid not in mapped
                    ],
                    **report,
                )
            )
        for code, fig in chosen.items():
            pid = fig["plot_id"]
            if panel_code(code) in seen or any(
                v.figure["plot_id"] == pid for v in panels.values()
            ):
                raise ValueError("Use distinct paper panel codes and plot IDs.")
            seen.add(code.lower())
            for src in fig["sources"]:
                if "link" not in src:
                    continue
                for _, sid, _ in identities(src):
                    style = doc["paper"]["samples"][sid]
                    condition = src["link"]["condition"]
                    paint = (
                        style["conditions"][condition] if condition else style["color"]
                    )
                    label = style.get("label", sid)
                    if (
                        names.setdefault(sid, (label, style["marker"]))
                        != (label, style["marker"])
                        or labels.setdefault(label, sid) != sid
                    ):
                        raise ValueError(
                            f"{code}: inconsistent sample identity for {sid}."
                        )
                    display = (label, paint.lower(), style["marker"])
                    if profiles.setdefault((sid, condition), display) != display:
                        raise ValueError(
                            f"{code}: inconsistent linked style for {sid}."
                        )
            panels[code] = Panel.capture(doc, gen, fig)
    if not panels:
        raise ValueError("Select at least one panel.")
    # An older independent curve can share a declared paper identity.
    # Inspect its effective style, including position-dependent defaults.
    for code, panel in panels.items():
        fig = panel.figure
        if any("link" in src for src in fig["sources"]):
            check_units(fig, units)
        selected = {
            src["dataset_id"]: src["sample_id"]
            for src in fig["sources"]
            if "link" not in src and (src.get("sample_id"), None) in profiles
        }
        if not selected:
            continue
        for layer in compile_plot(fig)["views"][0]["layers"]:
            sid = selected.get(layer["dataset_id"])
            if not sid:
                continue
            _, color, marker = profiles[sid, None]
            for mark in layer["marks"]:
                style = mark["style"]
                if (
                    mark["type"] == "line" and style["line_color"].lower() != color
                ) or (
                    mark["type"] == "point"
                    and (style["marker_color"].lower(), style["marker"])
                    != (color, marker)
                ):
                    raise ValueError(
                        f"{code}: {sid} disagrees with the linked paper style."
                    )
    return (
        panels,
        files,
        reports,
        config.get("tiff", False),
        journal.scope(panels, config.get("titles")),
    )


def hashes(root):
    result = {}
    for file in root.rglob("*"):
        if file.is_symlink():
            raise ValueError("Links are not allowed inside the release.")
        if (
            file.is_file()
            and file != root / "manifest.json"
            and file.name != ".DS_Store"
        ):
            result[file.relative_to(root).as_posix()] = file_sha256(file)
    return result


def receipt(root, digest, *, page=False):
    if not digest:
        raise ValueError("Provide the saved manifest SHA-256.")
    state, _ = read_manifest(root, digest)
    formats = (
        {PAGE_FORMAT} if page else {"sciplot-manuscript-2", "sciplot-manuscript-3"}
    )
    if state["format"] not in formats:
        raise ValueError(
            "Select a current manuscript release. For an earlier package, create a fresh baseline first."
        )
    actual = hashes(root)
    issues = [
        dict(file=k, issue="file_mismatch")
        for k in sorted(actual.keys() | state["files"].keys())
        if actual.get(k) != state["files"].get(k)
    ]
    if issues:
        raise DeliveryError(issues)
    return state


def verify_data(root, state, panels, reports, tiff, publication):
    if (
        list(panels) != state["order"]
        or reports != state["references"]
        or tiff != state["tiff"]
    ):
        raise ValueError("Panel selection, output options or reference checks changed.")
    if "snapshot" in state:
        if any(
            state["snapshot"] != dict(project_id=p.project_id, generation=p.generation)
            for p in panels.values()
        ):
            raise DeliveryError([dict(file=PROJECT_FILE, issue="snapshot_mismatch")])
    issues = []
    for code, panel in panels.items():
        item = state["panels"][code]
        if any(item[k] != v for k, v in panel.identity().items()):
            issues.append(dict(panel=code, issue="stale_figure"))
            continue
        expected = expected_hashes(
            panel._replace(generation=item["render_generation"]),
            item["evidence"],
            panel_files(code, tiff, manuscript=True),
        )
        for name, digest in expected.items():
            if state["files"].get(name) != digest:
                issues.append(dict(panel=code, file=name, issue="source_mismatch"))
    if issues:
        raise DeliveryError(issues)
    if state["format"] == "sciplot-manuscript-2":
        return dict(
            **submission.verify_book(root / "source-data.xlsx", panels),
            trace_file="source-data.xlsx",
            publication=None,
        )
    if publication != state["publication"]:
        raise ValueError("Publication headings or main panel selection changed.")
    trace = submission.verify_book(root / journal.INTERNAL, panels)
    verified = journal.verify(root, panels, publication, state["embedded"])
    feedback = {}
    for code, item in state["panels"].items():
        evidence = item["evidence"]
        notes = {
            k: evidence[k] for k in ("warnings", "marker_counts") if evidence.get(k)
        }
        if notes:
            feedback[code] = notes
    return dict(
        **trace,
        trace_file=journal.INTERNAL,
        publication={**publication, **verified},
        panel_feedback=feedback,
    )


def _review_only(base, code, figure):
    """Compare with the actual baseline, even when several refreshes intervened."""
    old = decode_json((base / "data" / (code + ".json")).read_bytes())
    sources = old["sources"]
    for prior, current in zip(sources, figure["sources"], strict=True):
        for key, stats in prior.get("statistics", {}).items():
            if "checked_hash" in stats:
                stats["checked_hash"] = (
                    current.get("statistics", {}).get(key, {}).get("checked_hash")
                )
    return (
        sources == figure["sources"]
        and old["datasets"] == figure["datasets"]
        and old["script"] == figure["script"]
        and old["rule_id"] == figure["rule_id"]
    )


def _action(panel, code, prior, base, tiff):
    if not prior or code not in prior["panels"]:
        return "added"
    old = prior["panels"][code]
    if old["project_id"] != panel.project_id:
        raise ValueError(f"{code}: a different project was substituted.")
    kinds = change_kinds(old["token"], panel.identity()["token"])
    if not kinds:
        return (
            "reissued"
            if prior["tiff"] != tiff or old["name"] != panel.figure["name"]
            else "reused"
        )
    if kinds == ["source"] and _review_only(base, code, panel.figure):
        return "reviewed"
    return "reissued" if kinds == ["revision"] else "+".join(kinds)


def _baseline(directory, digest, panels, *, portable):
    path = Path(directory).expanduser()
    prior = receipt(path, digest)
    if not prior["panels"].keys() <= panels.keys():
        raise ValueError(
            "Panel omitted or renamed. Review the selection before starting a new baseline."
        )
    if portable and (
        prior["tiff"]
        or prior["references"]
        or (prior.get("publication") or {}).get("titles")
    ):
        raise ValueError(
            "This baseline has TIFFs, reference checks or custom headings. "
            "Keep its manuscript request and use --output-dir, or explicitly start a fresh release."
        )
    return prior, path


def preview(doc, gen, baseline, blocked, *, portable=False):
    """Show exactly what a new or revised single-project handoff would contain."""
    if portable:
        panels, _, _, tiff, publication = inputs(Snapshot(doc, gen, {}))
    else:
        names = named_panels(doc)
        if len({panel_code(code) for code in names}) != len(names):
            raise ValueError("Use distinct panel codes.")
        panels = {f["name"]: Panel.capture(doc, gen, f) for f in doc["figures"]}
        tiff = False
        publication = journal.scope(names)
    prior, base, digest = None, None, None
    if baseline is not None:
        only_keys(baseline, {"directory", "manifest_sha256"})
        digest = baseline["manifest_sha256"]
        prior, base = _baseline(
            baseline["directory"], digest, panels, portable=portable
        )
        tiff = prior["tiff"]
    referenced = {
        code
        for report in (prior or {}).get("references", ())
        for code in report.get("compared", ())
    }
    sheets = {
        code: title for title, codes in publication["sheets"].items() for code in codes
    }
    affected, reused = [], []
    for code, panel in panels.items():
        action = _action(panel, code, prior, base, tiff)
        pending = panel.figure["plot_id"] in blocked
        if action == "reused" and not pending:
            reused.append(code)
            continue
        affected.append(
            dict(
                panel=code,
                action=action,
                review_required=pending,
                reference_mapped=code in referenced,
                files=panel_files(code, tiff, manuscript=True),
                worksheet=code,
                submission_sheet=sheets.get(code),
            )
        )
    return dict(
        baseline_sha256=digest,
        affected=affected,
        reused=reused,
        shared=[
            *([PROJECT_FILE] if portable else []),
            journal.INTERNAL,
            *([journal.PUBLIC] if publication["file"] else []),
            "proof.pdf",
            "changes.csv",
            *(["review.csv"] if prior else []),
            "manifest.json",
        ],
    )


def release(doc, generation, destination, guards, baseline=None):
    """Use exactly the same publication and verification code as a plain manuscript."""
    return run(
        Snapshot(doc, generation, guards),
        output_dir=destination,
        since=baseline["directory"] if baseline else None,
        manifest_sha256=baseline["manifest_sha256"] if baseline else None,
    )


def check_replay(path, request, baseline):
    """Lost reply: distinguish a complete, matching publication from an occupied path."""
    root = Path(path)
    if root.is_symlink() or not (root / "manifest.json").is_file():
        return
    state, digest = read_manifest(root)
    if state.get("snapshot") != dict(
        project_id=request["expected_project_id"],
        generation=request["proposed_generation"],
    ) or state.get("baseline") != (baseline or {}).get("manifest_sha256"):
        return
    checked = verify_release(root, digest)
    conflict = project.Conflict(
        "Verified the requested release already exists. No write was made.",
        generation=checked["generation"],
        state="already_current",
    )
    conflict.delivery = str(root)
    conflict.manifest_sha256 = digest
    raise conflict


def verify_release(path, manifest_sha256=None):
    source, doc, gen, baseline = open_source(path, allow_panel=True)
    if not baseline:
        raise ValueError(
            "Select a portable release or specify --delivery for a selection."
        )
    root = Path(baseline["directory"])
    digest = baseline["manifest_sha256"]
    if manifest_sha256 is not None and manifest_sha256 != digest:
        raise DeliveryError([dict(file="manifest.json", issue="digest")])
    snapshot = Snapshot(doc, gen, {source: gen, root / "manifest.json": digest})
    verified = run(snapshot, verify=root, manifest_sha256=digest)
    return dict(
        **verified,
        **snapshot.identity,
        project_file=str(source),
        delivery=str(root),
        manifest_sha256=digest,
        manifest_pinned=manifest_sha256 is not None,
    )


def run(
    request,
    output_dir=None,
    verify=None,
    since=None,
    manifest_sha256=None,
    expected_generation=None,
    publish_to=None,
):
    if publish_to is not None and (output_dir or verify):
        raise ValueError("Choose one publication destination.")
    selected = request
    if not isinstance(request, Snapshot):
        path = Path(request).expanduser()
        if publish_to is not None or path.suffix.lower() == ".sciplot" or path.is_dir():
            source, doc, gen, attached = open_source(path, allow_panel=True)
            selected = Snapshot(doc, gen, source_guards(source, gen, attached))
            if publish_to is not None:
                request = selected
                output_dir = destination(publish_to, portable=True)
                if attached and not since and "study_page" not in doc:
                    since = attached["directory"]
                    if manifest_sha256 is None:
                        manifest_sha256 = attached["manifest_sha256"]
    if isinstance(selected, Snapshot):
        if "study_page" in selected.doc:
            from .page_release import handoff

            if since:
                raise ValueError("整页请完整交接，不支持 --since。")
            if (
                expected_generation is not None
                and selected.generation != expected_generation
            ):
                raise project.Conflict(
                    "请重新核对整页版本。", generation=selected.generation
                )
            return handoff(selected, output_dir, verify, manifest_sha256)
        if any("study_panel" in f for f in selected.doc["figures"]):
            raise ValueError("单图画布工程请使用 export。整页工程可用 manuscript。")
    panels, files, reports, tiff, publication = inputs(selected, expected_generation)
    if verify:
        if since:
            raise ValueError("Use --since only when preparing a new release.")
        root = Path(verify).expanduser()
        state = receipt(root, manifest_sha256)
        result = verify_data(root, state, panels, reports, tiff, publication)
        recheck(files)
        if "snapshot" in state:
            result["producer"] = state.get("producer")
        return dict(verified=len(panels), **result)
    if manifest_sha256 and not since:
        raise ValueError("Select the corresponding prior release.")
    embedded_project = isinstance(request, Snapshot)
    prior, base = (
        _baseline(since, manifest_sha256, panels, portable=embedded_project)
        if since
        else (None, None)
    )
    records = {}
    if embedded_project:
        from .runtime import producer

        build = producer()
    with publish(output_dir, files, kind="manuscript", baseline=base) as (
        dest,
        stage,
        renderer,
    ):
        (stage / journal.INTERNAL).parent.mkdir()
        if embedded_project:
            saved = project.save(stage / PROJECT_FILE, request.doc)
            if saved != request.generation:
                raise project.Conflict(
                    "The staged project differs from the approved result."
                )
        (stage / "figures").mkdir()
        (stage / "data").mkdir()
        for code, panel in panels.items():
            action = _action(panel, code, prior, base, tiff)
            layout = panel_files(code, tiff, manuscript=True)
            if action == "reused":
                for name in layout.values():
                    shutil.copyfile(base / name, stage / name)
                records[code] = {**prior["panels"][code], "action": action}
            else:
                evidence = write_panel(panel, stage, layout, renderer)
                records[code] = dict(
                    **panel.identity(),
                    render_generation=panel.generation,
                    evidence=evidence,
                    action=action,
                )
        submission.write_book(stage / journal.INTERNAL, panels)
        embedded = journal.write(stage, panels, publication)
        with (stage / "changes.csv").open("w", newline="", encoding="utf-8-sig") as f:
            out = csv.writer(f)
            out.writerow(
                [
                    "panel",
                    "action",
                    "figure",
                    "source",
                    "old_pdf_sha256",
                    "new_pdf_sha256",
                ]
            )
            for code, p in records.items():
                name = f"figures/{code}.pdf"
                out.writerow(
                    [
                        code,
                        p["action"],
                        name,
                        f"data/{code}.csv",
                        prior["files"][name]
                        if prior and code in prior["panels"]
                        else "",
                        p["evidence"]["pdf_sha256"],
                    ]
                )
        from .proof import proof

        if since:
            with (stage / "review.csv").open(
                "w", newline="", encoding="utf-8-sig"
            ) as stream:
                review = csv.writer(stream)
                review.writerow(
                    [
                        "panel",
                        "series",
                        "field",
                        "row",
                        "unit",
                        "previous",
                        "current",
                        "sample_id",
                        "condition",
                        "table",
                    ]
                )
                proof(stage, records, base, review, references=reports)
        else:
            proof(stage, records, None, references=reports)
        state = dict(
            format="sciplot-manuscript-3",
            publication=publication,
            embedded=embedded,
            order=list(panels),
            baseline=manifest_sha256,
            tiff=tiff,
            references=reports,
            panels=records,
            files=hashes(stage),
        )
        if embedded_project:
            if project.read(stage / PROJECT_FILE)[1] != request.generation:
                raise DeliveryError(
                    [dict(file=PROJECT_FILE, issue="snapshot_mismatch")]
                )
            state["snapshot"] = request.identity
            state["producer"] = build
        checked = verify_data(stage, state, panels, reports, tiff, publication)
        raw = project.encode(state)
        (stage / "manifest.json").write_bytes(raw)
        if since:
            receipt(base, manifest_sha256)
    result = dict(
        delivery=str(dest),
        render=renderer.stats(),
        manifest_sha256=sha256(raw).hexdigest(),
        actions={k: v["action"] for k, v in records.items()},
        references=reports,
        **checked,
    )
    if embedded_project:
        result.update(
            **request.identity,
            producer=build,
            project_file=str(dest / PROJECT_FILE),
            verified=len(panels),
        )
    return result
