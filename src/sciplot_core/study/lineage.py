"""Forward dependencies only. No script execution or workbook inference."""

from pathlib import Path
from sciplot_core.current import external_stats, project, samples
from sciplot_core.foundation.file_hashing import file_sha256
from .state import read


def register(study, req):
    with study.locked():
        state = read(study.state)
        if _register(study, state, req):
            with study.publish():
                study.commit({study.state: state})
    result = dict(raw_files=state["raw_files"], scripts=state["scripts"])
    if unresolved := unreported_outputs(state):
        result["unresolved_units"] = [
            dict(table=path, reason="unreported") for path in sorted(unresolved)
        ]
    return result


def _register(study, state, req):
    changed = False
    for key, field, folder in (
        ("raw_files", "raw", "raw"),
        ("scripts", "scripts", "scripts"),
    ):
        for item in req.get(field, []):
            name = item.get("id") or item[field.rstrip("s") + "_id"]
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Supply a stable file ID.")
            path = study.path(item["path"], folder)
            data = dict(
                path=str(path.relative_to(study.root)),
                sha256=file_sha256(path),
                note=item.get("note", ""),
            )
            if field == "raw":
                data["kind"] = item.get("kind", "")
            else:
                inputs, outputs = item["inputs"], item["outputs"]
                if (
                    not isinstance(inputs, list)
                    or not inputs
                    or not set(inputs) <= state["raw_files"].keys()
                    or not isinstance(outputs, list)
                    or not outputs
                ):
                    raise ValueError("Declare registered inputs and prepared outputs.")
                paths = [study.path(p, "prepared", exists=False) for p in outputs]
                data.update(
                    inputs=inputs,
                    outputs=[str(p.relative_to(study.root)) for p in paths],
                )
            before = state[key].get(name)
            state[key][name] = data
            if field == "scripts":
                from . import derivation

                derivation.register(study, state, name)
            if before != data:
                changed = True
    return changed


def archive_sources(state, files):
    """Only bound producers, their inputs and the registered sidecars are private project files."""
    from .derivation import sidecar

    scripts, raw = {}, {}
    tables = set(files)
    for key, script in state["scripts"].items():
        outputs = [p for p in script["outputs"] if p in tables]
        if not outputs:
            continue
        row = scripts[key] = dict(script, outputs=outputs)
        files[row["path"]] = row["sha256"]
        for name in row["inputs"]:
            item = raw[name] = state["raw_files"][name]
            files[item["path"]] = item["sha256"]
        if receipts := row.pop("derivations", {}):
            for path in outputs:
                if path in receipts:
                    entry = receipts[path]
                    files[sidecar(path)] = entry["manifest_sha256"]
                    row.setdefault("derivations", {})[path] = entry
    return dict(raw_files=raw, scripts=scripts)


def restore_sources(study, state, saved):
    """Import through normal registration, comparing the saved hashes before committing."""
    if "scripts" not in saved and "raw_files" not in saved:
        return
    raw, scripts = saved["raw_files"], saved["scripts"]
    bound = {t["path"] for t in state["tables"].values()}
    if any(not set(s["outputs"]) <= bound for s in scripts.values()):
        raise ValueError("Unbound script in project archive.")
    _register(
        study,
        state,
        dict(
            raw=[dict(row, id=k) for k, row in raw.items()],
            scripts=[dict(row, id=k) for k, row in scripts.items()],
        ),
    )
    if state["raw_files"] != raw or state["scripts"] != scripts:
        raise project.Conflict("Registered sources differ from the archived project.")


def unreported_outputs(state):
    return {
        path
        for script in state["scripts"].values()
        for path, receipt in script.get("derivations", {}).items()
        if receipt.get("unit_unreported")
    }


def table_key(src):
    return src.get("paper_table") or src.get("link", {}).get(
        "table", src.get("relative_path", "prepared/" + src["file"])
    )


def tables(doc, paths):
    """Use accepted hashes, never the current disk hash as a substitute."""
    result = {}
    for f in doc["figures"]:
        for src in f["sources"]:
            key = table_key(src)
            origin = f["datasets"][src["dataset_id"]]["provenance"]["sources"][0]
            named = doc.get("paper", {}).get("tables", {})
            if "link" not in src and "paper_table" not in src and key in named:
                raise ValueError("A table ID collides with an independent prepared path.")
            path = src.get("relative_path") or paths.get(key, "prepared/" + src["file"])
            digest = named.get(key, {}).get("sha256", origin["sha256"])
            check = doc.get("prepared_checks", {}).get(key)
            if check and digest in check["origins"]:
                digest = check["sha256"]
            item = dict(path=path, sha256=digest)
            if result.setdefault(key, item) != item:
                raise ValueError(f"Use one prepared snapshot per table: {key}")
    return result


def graph(state, doc):
    paths = {k: v["path"] for k, v in state["tables"].items()}
    bound = tables(doc, paths)
    panels = {}
    by_id = {f["plot_id"]: f["name"] for f in doc["figures"]}
    for f in doc["figures"]:
        rows = list(samples.panel_entries(f))
        keys = {table_key(s) for s in f["sources"]}
        files = {bound[k]["path"] for k in keys}
        scripts = {k for k, v in state["scripts"].items() if files.intersection(v["outputs"])}
        for e in f.get("derivations", {}).values():
            scripts.update(
                k for k, v in state["scripts"].items() if v["path"] == e["receipt"]["script"]
            )
        raw = {name for key in scripts for name in state["scripts"][key]["inputs"]}
        reviews = {by_id[r["review_with"]["plot_id"]] for r in rows if "review_with" in r}
        from sciplot_core.current.themes import profiles

        styles = profiles(
            doc.get("paper", {}).get("samples", {}), f["spec"].get("rendering_contract")
        )
        colors = {}
        for row in rows:
            sid = row["sample_id"]
            style = f.get("sample_contract", {}).get(sid, styles.get(sid))
            if style:
                condition = row["condition"]
                paint = style.get("conditions", {}).get(condition, style["color"])
                colors.setdefault(sid, {})[condition or ""] = paint
        panels[f["name"]] = dict(
            colors=colors,
            tables=sorted(keys),
            scripts=sorted(scripts),
            raw=sorted(raw),
            samples=sorted({r["sample_id"] for r in rows}),
            reviews=sorted(reviews),
        )
    return dict(tables=bound, panels=panels)


def impact(state, links, req):
    keys = req.keys() & {"raw_id", "script_id", "table", "sample_id", "panel"}
    if len(keys) != 1:
        raise ValueError("Select a raw_id, script_id, table, sample_id or panel.")
    key = keys.pop()
    target = req[key]
    scripts = {
        name
        for name, data in state["scripts"].items()
        if (key == "raw_id" and target in data["inputs"]) or (key == "script_id" and name == target)
    }
    paths = {p for name in scripts for p in state["scripts"][name]["outputs"]}
    if key == "table":
        paths.add(links["tables"].get(target, {}).get("path", target))
    affected = {name for name, data in links["tables"].items() if data["path"] in paths}
    direct = {
        name
        for name, data in links["panels"].items()
        if affected.intersection(data["tables"])
        or (key == "sample_id" and target in data["samples"])
        or (key == "panel" and name == target)
    }
    if key in {"panel", "sample_id"}:
        affected = {k for name in direct for k in links["panels"][name]["tables"]}
        paths = {links["tables"][k]["path"] for k in affected}
    review = {
        name for name, data in links["panels"].items() if direct.intersection(data["reviews"])
    }
    return dict(
        affected_scripts=sorted(scripts),
        affected_tables=sorted(affected),
        prepared_paths=sorted(paths),
        direct_panels=sorted(direct),
        review_panels=sorted(review),
        locked_panels=sorted((direct | review).intersection(state["locked_panels"])),
    )


def direct_receipts(figures, tables, used):
    """Summarize exactly the bound values. Recompute from the saved project on demand."""
    data = {key: [] for key in sorted(used)[:6]}
    pages = {key: [] for key in data}
    for fig in figures:
        for src in fig["sources"]:
            key = table_key(src)
            if key not in data:
                continue
            ds = fig["datasets"][src["dataset_id"]]
            trace = ds["provenance"]["sources"][0]
            sheet = trace["table_selection"]["sheet"]
            if sheet is not None and sheet not in pages[key]:
                pages[key].append(sheet)
            data[key].append([sheet, trace["column_indices"], ds["columns"]])
    return {
        k: dict(tables[k], sheets=pages[k], data_sha256=project.digest(rows))
        for k, rows in data.items()
    }


def disk_hash(study, path):
    try:
        if path in (study.source_stamps or {}) or (
            Path(path).suffix.casefold() in {".csv", ".xlsx"}
            and not path.startswith(("scripts/", "prepared/"))
        ):
            from hashlib import sha256
            from sciplot_core.current.tables import read_scoped

            return sha256(
                read_scoped(
                    study.root,
                    study.path(path, "raw") if path.startswith("raw/") else study.table_path(path),
                    expected=(study.source_stamps or {}).get(path),
                    check_workbook=False,
                )
            ).hexdigest()
        if path.endswith(".derivation.json") and not path.startswith(
            ("prepared/", "raw/", "scripts/")
        ):
            return file_sha256(study.sidecar_path(path))
        return file_sha256(study.path(path, Path(path).parts[0]))
    except (ValueError, OSError):
        return None


def ambiguous(study, state, doc):
    """A legacy basename alone cannot distinguish two equally valid inputs."""
    legacy = {}
    for f in doc["figures"]:
        for src in f["sources"]:
            if "link" not in src and "relative_path" not in src:
                legacy.setdefault(src["file"], set()).add(f["name"])
    if not legacy:
        return []
    paths = {v["path"] for v in state["tables"].values()}
    paths.update(path for s in state["scripts"].values() for path in s["outputs"])
    paths.update(
        p.relative_to(study.root).as_posix()
        for p in (study.root / "prepared").rglob("*")
        if p.is_file() and not p.is_symlink()
    )
    issues = []
    for name, panels in legacy.items():
        candidates = sorted(p for p in paths if Path(p).name == name)
        if len(candidates) > 1:
            issues.append(
                dict(
                    code="ambiguous_prepared",
                    status="needs_refresh",
                    path=name,
                    prepared_paths=candidates,
                    direct_panels=sorted(panels),
                    review_panels=[],
                )
            )
    return issues


def binding(doc, key, table):
    """An unchanged measurement only attests the columns and samples actually read."""
    bindings = []
    for fig in doc["figures"]:
        for src in fig["sources"]:
            if table_key(src) == key:
                ref = fig["datasets"][src["dataset_id"]]["provenance"]["sources"][0]
                bindings.append(
                    [
                        fig["plot_id"],
                        src,
                        ref["sha256"],
                        ref["table_selection"],
                        ref["column_indices"],
                    ]
                )
    return project.digest([table, bindings])


def equivalent(state, doc, key, table, actual):
    verified = state.get("equivalent_inputs", {}).get(key)
    return (
        verified is not None and verified[1] == actual and verified[0] == binding(doc, key, table)
    )


def verified_versions(state, doc):
    """An equivalence proof covers only the bindings present before an append."""
    return {
        key: digest
        for key, (_, digest) in state.get("equivalent_inputs", {}).items()
        if key in state["tables"] and equivalent(state, doc, key, state["tables"][key], digest)
    }


def record_checks(doc, versions):
    """Keep original observations intact when only part of a table was re-read."""
    if not versions:
        return
    origins = {k: set() for k in versions}
    for fig in doc["figures"]:
        for src in fig["sources"]:
            key = table_key(src)
            if "link" not in src and key in origins:
                ref = fig["datasets"][src["dataset_id"]]["provenance"]["sources"][0]
                origins[key].add(ref["sha256"])
    for key, hashes in origins.items():
        if hashes and hashes != {versions[key]}:
            doc.setdefault("prepared_checks", {})[key] = dict(
                sha256=versions[key], origins=sorted(hashes)
            )
        elif "prepared_checks" in doc:
            doc["prepared_checks"].pop(key, None)


def alternatives(state, doc, tables, inputs):
    paths = {}
    for key, table in tables.items():
        path = table["path"]
        if path in inputs:
            paths.setdefault(path, []).append(key)
    result = {}
    for path, keys in paths.items():
        verified = state["equivalent_inputs"].get(keys[0])
        if verified and all(
            tables[k]["sha256"] == inputs[path]
            and equivalent(state, doc, k, tables[k], verified[1])
            for k in keys
        ):
            result[path] = verified[1]
    return result


def frozen_only(study, state, path, digest):
    """Absence is expected only for explicitly declared missing imported tables."""
    if not digest or not any(
        batch["frozen_only"].get(path) == digest for batch in state.get("import_batches", ())
    ):
        return False
    return not study.table_path(path, exists=False).exists()


def detect_drift(study, state, doc, links, *, scanned=None):
    drift = ambiguous(study, state, doc)
    if scanned is None:
        scanned = {}
    for entries, field, code, status in (
        (state["raw_files"], "raw_id", "raw_changed", "stale_upstream"),
        (state["scripts"], "script_id", "script_changed", "stale_script"),
        (links["tables"], "table", "prepared_changed", "needs_refresh"),
    ):
        for name, info in entries.items():
            if info["path"] not in scanned:
                scanned[info["path"]] = disk_hash(study, info["path"])
            actual = scanned[info["path"]]
            if actual != info["sha256"]:
                if (
                    field == "table"
                    and actual is None
                    and frozen_only(study, state, info["path"], info["sha256"])
                ):
                    continue
                if field == "table" and equivalent(state, doc, name, info, actual):
                    continue
                drift.append(
                    dict(
                        code=code,
                        status=status,
                        path=info["path"],
                        expected=info["sha256"],
                        actual=actual,
                        **{field: name},
                        **impact(state, links, {field: name}),
                    )
                )
    from . import derivation

    drift.extend(derivation.drift(study, state, doc, links, scanned))
    for issue in external_stats.pending(doc):
        drift.append(
            dict(
                code="statistics_pending",
                status="statistics_pending",
                direct_panels=[issue["name"]],
                review_panels=[],
                **issue,
            )
        )
    return drift


def untracked(study, state, links):
    known = {
        i["path"]
        for group in (state["raw_files"], state["scripts"], links["tables"])
        for i in group.values()
    }
    from .derivation import sidecar

    known.update(sidecar(t["path"]) for t in links["tables"].values())
    known.update(
        e["manifest"]
        for script in state["scripts"].values()
        for e in script.get("derivations", {}).values()
    )
    known.update(p for script in state["scripts"].values() for p in script["outputs"])
    return sorted(
        str(p.relative_to(study.root))
        for folder in ("raw", "scripts", "prepared")
        for p in (study.root / folder).rglob("*")
        if not p.is_symlink()
        and p.is_file()
        and not p.name.startswith(".")
        and str(p.relative_to(study.root)) not in known
    )


def registration(state, paths):
    """Only the producers of this exact output and their input identities matter."""
    outputs = {path: {} for path in paths if path.startswith("prepared/")}
    for key, script in state["scripts"].items():
        for path in outputs.keys() & set(script["outputs"]):
            raw = {
                name: (state["raw_files"][name]["path"], state["raw_files"][name]["sha256"])
                for name in script["inputs"]
            }
            outputs[path][key] = (
                script["path"],
                script["sha256"],
                raw,
                script.get("derivations", {}).get(path),
            )
    return {path: project.digest(producers) for path, producers in outputs.items()}
