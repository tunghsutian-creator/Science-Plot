"""Publish selected figures from one snapshot and audit their source tables offline."""

import csv
from hashlib import sha256
import io
from pathlib import Path

from .delivery_index import _text
from . import project, delivery_index, submission, journal, public_data, workbook as public_book
from .linked import preflight
from .figure import token
from .samples import entries
from sciplot_core.foundation.file_hashing import file_sha256
from .delivery_index import Panel
from .snapshot import DeliveryError, open_source, read_manifest
from .publication import write_panel, panel_files, expected_hashes, publish


def change_log(doc, figures):
    recent = doc.get("paper", {}).get("last_refresh")
    if not recent:
        return None
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(
        [
            "panel",
            "figure",
            "sample_id",
            "condition",
            "table",
            "quantity",
            "unit",
            "channel",
            "row",
            "before",
            "after",
            "changed_cells",
            "base_generation",
            "old_source_sha256",
            "new_source_sha256",
        ]
    )
    any_changes = False
    for fig in figures:
        n = doc["figures"].index(fig) + 1
        for change in recent["changes"]:
            if change["plot_id"] != fig["plot_id"]:
                continue
            any_changes = True
            channels = dict(change["delta"])
            if reviewed := change.get("reviewed_against"):
                channels["review"] = dict(
                    unit="", count=0, examples=[(None, None, _text(reviewed))]
                )
            for channel, delta in channels.items():
                for row, before, after in delta["examples"]:
                    writer.writerow(
                        [
                            n,
                            _text(fig["name"]),
                            _text(change["sample_id"]),
                            _text(change.get("condition") or ""),
                            _text(change["link"]["table"]),
                            change["link"].get(channel, change["link"]["y"]),
                            delta["unit"],
                            channel,
                            row,
                            before,
                            after,
                            delta["count"],
                            recent["base_generation"],
                            change["before"]["sha256"],
                            change["after"]["sha256"],
                        ]
                    )
    return out.getvalue().encode("utf-8-sig") if any_changes else None


def _sheets(doc, gen, figures, current):
    return {current[f["plot_id"]]["stem"][:31]: Panel.capture(doc, gen, f) for f in figures}


def _public_sheets(sheets):
    result = {}
    for code, panel in sheets.items():
        match = journal.MAIN.fullmatch(panel.figure["name"])
        name = f"Fig {match[1]}{(match[2] or '').lower()}" if match else code
        if name in result:
            raise ValueError("Ambiguous public sheet title.")
        result[name] = public_data.sheet(panel.figure)
    return result


def deliver(
    path,
    output_dir,
    expected_generation,
    plot_ids=None,
    all_plots=False,
    tiff=False,
    changed=False,
    since=None,
    baseline_sha256=None,
    workbook=False,
):
    path, doc, gen, _ = open_source(path)
    if gen != expected_generation:
        raise project.Conflict("Reopen the project before publishing.")
    preflight(doc)
    current = delivery_index.inventory(doc)
    if changed:
        changes = delivery_index.compare(doc, current, since, baseline_sha256)
        plot_ids = list(changes)
    elif since or baseline_sha256:
        raise ValueError("Baseline arguments require --changed.")
    if all_plots:
        plot_ids = [f["plot_id"] for f in doc["figures"]]
    if not plot_ids or len(set(plot_ids)) != len(plot_ids):
        raise ValueError("Select distinct figures or --all.")
    figures = [project.select(doc, pid) for pid in plot_ids]
    from .external_stats import require_current

    require_current(doc, doc["figures"] if changed else figures)
    inputs = {path: gen}
    if changed:
        inputs[Path(since).expanduser() / "manifest.json"] = baseline_sha256
    panels = []
    with publish(output_dir, inputs, kind="paper", baseline=since) as (
        dest,
        stage,
        renderer,
    ):
        for fig in figures:
            item = current[fig["plot_id"]]
            stem = item["stem"]
            folder = stage / item["folder"]
            folder.mkdir()
            files = panel_files(stem, tiff)
            panel = Panel.capture(doc, gen, fig)
            evidence = write_panel(panel, folder, files, renderer)
            hashes = {p.name: file_sha256(p) for p in folder.iterdir()}
            if hashes != expected_hashes(panel, evidence, files):
                raise ValueError("Renderer output differs from its receipt.")
            panels.append(
                {
                    "folder": folder.name,
                    "stem": stem,
                    "name": fig["name"],
                    "token": item["token"],
                    "evidence": evidence,
                    "files": hashes,
                }
            )
        receipt = {
            "format": "sciplot-paper-2",
            "project_id": doc["project_id"],
            "generation": gen,
            "tiff": tiff,
            "panels": panels,
        }
        if all_plots or changed:
            receipt["inventory"] = current
        if changed:
            receipt.update(changes=changes, baseline_sha256=baseline_sha256)
            (stage / "replacements.csv").write_bytes(delivery_index.replacements(receipt))
        log = None if changed else change_log(doc, figures)
        if log:
            (stage / "changes.csv").write_bytes(log)
            receipt["changes_sha256"] = sha256(log).hexdigest()
        if workbook:
            excel = stage / "source-data.xlsx"
            sheets = _sheets(doc, gen, figures, current)
            trace = stage / journal.INTERNAL
            trace.parent.mkdir()
            submission.write_book(trace, sheets)
            submission.verify_book(trace, sheets)
            layouts = _public_sheets(sheets)
            public_book.write(excel, layouts)
            public_book.verify(excel, layouts)
            receipt.update(trace_sha256=file_sha256(trace), workbook_schema=public_book.SCHEMA)
            receipt["workbook_sha256"] = file_sha256(excel)
        raw = project.encode(receipt)
        (stage / "manifest.json").write_bytes(raw)
    references = entries(doc)
    selected = set(plot_ids)
    included = {e["sample_id"] for e in references if e["plot_id"] in selected}
    return {
        **receipt,
        "related_not_selected": [
            e for e in references if e["sample_id"] in included and e["plot_id"] not in selected
        ],
        "delivery": str(dest),
        "render": renderer.stats(),
        "manifest_sha256": sha256(raw).hexdigest(),
    }


def verify(path, delivery, manifest_sha256=None):
    """Resolve only fixed filenames. Never use a path supplied in the manifest."""
    path, doc, gen, _ = open_source(path)
    from .external_stats import require_current

    root = Path(delivery).expanduser()
    receipt, digest = read_manifest(root, manifest_sha256)
    panels = receipt["panels"]
    if (
        receipt["format"] not in ("sciplot-paper-1", "sciplot-paper-2")
        or receipt["project_id"] != doc["project_id"]
        or not isinstance(panels, list)
        or not panels
    ):
        raise ValueError("Invalid manifest or different project.")
    current = delivery_index.inventory(doc)
    modern = receipt["format"] == "sciplot-paper-2"
    issues = []
    selected = set()
    expected = {"manifest.json"}
    for index, panel in enumerate(panels, 1):
        pid = panel["token"]["plot_id"]
        item = current[pid]
        folder = root / (item["folder"] if modern else f"{index:02d}")
        stem = item["stem"] if modern else "figure"
        layout = panel_files(stem, receipt["tiff"])
        files = set(layout.values())
        expected.add(folder.name)
        if (
            pid in selected
            or (modern and panel["stem"] != stem)
            or panel["folder"] != folder.name
            or set(panel["files"]) != files
        ):
            raise ValueError("Duplicate plot or malformed file inventory.")
        selected.add(pid)

        def flag(reason, file=None, *, pid=pid, folder=folder):
            issues.append({"plot_id": pid, "folder": folder.name, "issue": reason, "file": file})

        if folder.is_symlink() or not folder.is_dir():
            flag("missing_or_linked_folder")
            continue
        for extra in sorted({p.name for p in folder.iterdir()} - files - {".DS_Store"}):
            flag("unexpected", extra)
        for name in sorted(files):
            file = folder / name
            if file.is_symlink() or not file.is_file() or file_sha256(file) != panel["files"][name]:
                flag("missing_or_altered", name)
        fig = project.select(doc, pid)
        if panel["token"] != token(fig) or panel["name"] != fig["name"]:
            flag("stale_figure")
            continue
        for name, value in expected_hashes(
            Panel.capture(doc, receipt["generation"], fig),
            panel["evidence"],
            layout,
        ).items():
            if value != panel["files"][name]:
                flag(
                    "render_receipt"
                    if name in (layout["pdf"], layout.get("tiff_300"))
                    else "source_mismatch",
                    name,
                )
    if "workbook_sha256" in receipt:
        expected.add("source-data.xlsx")
        excel = root / "source-data.xlsx"
        if (
            excel.is_symlink()
            or not excel.is_file()
            or file_sha256(excel) != receipt["workbook_sha256"]
        ):
            issues.append({"file": "source-data.xlsx", "issue": "missing_or_altered"})
        elif not issues:
            sheets = _sheets(
                doc, gen, [project.select(doc, p["token"]["plot_id"]) for p in panels], current
            )
            if receipt.get("workbook_schema") != public_book.SCHEMA:
                raise ValueError("Submission workbook format changed. Export the paper again.")
            expected.add("internal")
            trace = root / journal.INTERNAL
            if (
                trace.parent.is_symlink()
                or trace.is_symlink()
                or not trace.is_file()
                or file_sha256(trace) != receipt.get("trace_sha256")
                or set(trace.parent.iterdir()) != {trace}
            ):
                issues.append({"file": journal.INTERNAL, "issue": "missing_or_altered"})
            else:
                submission.verify_book(trace, sheets)
                public_book.verify(excel, _public_sheets(sheets))
    if "changes_sha256" in receipt:
        expected.add("changes.csv")
        log = root / "changes.csv"
        if log.is_symlink() or not log.is_file() or file_sha256(log) != receipt["changes_sha256"]:
            issues.append({"file": "changes.csv", "issue": "missing_or_altered"})
    require_current(doc, [project.select(doc, pid) for pid in selected])
    if "changes" in receipt:
        expected.add("replacements.csv")
        summary = root / "replacements.csv"
        if (
            set(receipt["changes"]) != selected
            or summary.is_symlink()
            or not summary.is_file()
            or summary.read_bytes() != delivery_index.replacements(receipt)
        ):
            issues.append({"file": "replacements.csv", "issue": "missing_or_altered"})
    if gen == receipt["generation"] and modern and "changes" not in receipt:
        raw_log = change_log(doc, [project.select(doc, p["token"]["plot_id"]) for p in panels])
        if (sha256(raw_log).hexdigest() if raw_log else None) != receipt.get("changes_sha256"):
            issues.append({"file": "changes.csv", "issue": "source_mismatch"})
    for extra in sorted({p.name for p in root.iterdir()} - expected - {".DS_Store"}):
        issues.append({"file": extra, "issue": "unexpected"})
    if project.read(path)[1] != gen:
        raise project.Conflict("The project changed during verification.")
    if issues:
        raise DeliveryError(issues)
    return {
        "verified": len(panels),
        "manifest_sha256": digest,
        "digest_supplied": manifest_sha256 is not None,
        "project_generation_changed": gen != receipt["generation"],
        "generation": gen,
    }
