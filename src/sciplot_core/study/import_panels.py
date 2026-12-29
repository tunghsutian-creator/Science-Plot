"""Project imported sample identities and paper styles without rebinding measurements."""

from copy import deepcopy
from hashlib import sha256

from sciplot_core.current import (
    changes,
    figure,
    linked,
    paper_style,
    project,
    samples,
    themes,
    view_graph,
)
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.plot_grammar.views import bound_layers
from sciplot_core.rendering_contract import domains, journals
from . import consolidate, derivation, previews, retarget


def _identities(fig):
    return list(
        dict.fromkeys(
            sid
            for src in fig["sources"]
            if "media" not in src
            for _, sid, _ in samples.identities(src)
        )
    )


def _mapped(items, mapping):
    result = {mapping.get(k, k): v for k, v in items.items()}
    if len(result) != len(items):
        raise ValueError("sample_map aliases two different groups.")
    return result


def _binding(record, mapping):
    """Only identity slots are names. Headers, formulas and specimen IDs are opaque."""
    for field in ("sample_id", "sample"):
        if isinstance(record.get(field), str):
            record[field] = mapping.get(record[field], record[field])
    for key in ("order", "row_samples", "categories", "samples"):
        if isinstance(record.get(key), list):
            record[key] = [mapping.get(s, s) if isinstance(s, str) else s for s in record[key]]
    for field in ("boxes", "box_review", "statistics", "specimens"):
        if isinstance(record.get(field), dict):
            record[field] = _mapped(record[field], mapping)
    if "category_ids" in record:
        record["category_ids"] = {
            mapping.get(k, k): mapping.get(v, v) for k, v in record["category_ids"].items()
        }


def _evidence(fig, stage, mapping):
    for key, entry in fig.get("derivations", {}).items():
        data = decode_json(entry["text"])
        for field in ("specimens", "summaries", "excluded"):
            for row in data.get(field, []):
                old = row["sample_id"]
                row["sample_id"] = mapping.get(old, old)
        for row in data.get("tests", []):
            if isinstance(row, dict):
                _binding(row, mapping)
        receipt = entry["receipt"]
        blob = project.encode(data)
        receipt["manifest_sha256"] = sha256(blob).hexdigest()
        entry.update(text=blob.decode(), bindings=derivation.bindings(fig, key, data))
        stage.files[receipt["manifest"]] = blob
        stage.registration["scripts"][data["script_id"]]["derivations"][receipt["path"]] = receipt
    derivation.validate(fig)


def _panel(fig, stage, mapping, doc, contract, harmonize):
    if not harmonize and not mapping:
        derivation.validate(fig)
        return
    spec = fig["spec"]
    before = project.digest(fig["datasets"])
    used = _identities(fig)
    styles = doc["paper"]["samples"]
    old_profiles = fig["sample_contract"]
    labels = {}
    for sid in used:
        new = mapping.get(sid, sid)
        old = old_profiles.get(sid, {})
        for name in (sid, old.get("category_label"), old.get("legend_label")):
            if name:
                labels[name] = styles[new].get("label", new)
    for src in fig["sources"]:
        for category, sid in src.get("category_ids", {}).items():
            new = mapping.get(sid, sid)
            if new in styles:
                labels[category] = styles[new].get("label", new)
    for meta in fig["bindings"].values():
        _binding(meta["input"], mapping)
    for src in fig["sources"]:
        if "media" in src or src.get("series_role") in ("reference", "literature"):
            continue
        if not ("categories" in src or "row_samples" in src.get("link", {})):
            src.setdefault("sample_id", src["sample"])
        _binding(src, mapping)
        if "link" in src:
            _binding(src["link"], mapping)
            if "material" in src["link"]:
                sid = src["sample_id"]
                src["link"]["material"] = styles[sid].get("material", styles[sid].get("label", sid))
    for row in fig["statistics"].values():
        _binding(row, mapping)
        for dim in row.get("dimensions", {}).values():
            _binding(dim, mapping)
    if harmonize:
        spec["rendering_contract"] = deepcopy(contract)
        spec["theme"] = dict(project={}, figure={})
        fig.pop("style_origin", None)
    contract = spec["rendering_contract"]
    fresh = view_graph._contract({}, doc, contract)
    profiles = fig["sample_contract"] = {}
    for old in used:
        new = mapping.get(old, old)
        profiles[new] = deepcopy(fresh[new])
        if not harmonize and old in old_profiles:
            profiles[new].update(
                {
                    k: v
                    for k, v in old_profiles[old].items()
                    if k not in {"legend_label", "category_label"}
                }
            )
    for guide in spec["guides"]:
        if "members" in guide:
            guide["members"] = _mapped(guide["members"], mapping)
    for view in spec["views"]:
        for axis in view["axes"]:
            if "tick_labels" in axis and any(
                s["id"] == axis["scale_id"] and s.get("quantity") == "category"
                for s in spec["scales"]
            ):
                axis["tick_labels"] = [labels.get(v, v) for v in axis["tick_labels"]]
    for layer, src in bound_layers(fig):
        sid = src.get("sample_id")
        if not sid or sid not in profiles:
            continue
        layer["sample_id"] = sid
        if "link" in src or "condition_name" in layer:
            continue
        profile = profiles[sid]
        title = profile["legend_label"]
        if src.get("specimen_id") and layer["label"] == src["specimen_id"]:
            title = src["specimen_id"]
        layer["label"] = layer["legend"]["label"] = title
        for guide in spec["guides"]:
            if layer["id"] in guide.get("labels", {}):
                guide["labels"][layer["id"]] = title
        for mark in layer["marks"]:
            ink = view_graph._style(
                mark["type"], profile, contract, auto_error=mark.get("auto_contrast")
            )
            ink.update(mark.get("color_overrides", {}))
            mark["style"].update(ink)
    if any("link" in src for src in fig["sources"]):
        paper_style.style_panel(fig, styles, restyle=True)
    _evidence(fig, stage, mapping)
    if before != project.digest(fig["datasets"]):
        raise ValueError("A sample mapping cannot change the observations.")


def _profiles(stage, entries, config, policy, contract, harmonize):
    colors = themes.contract_value("palette.colors", contract)
    markers = themes.contract_value("marker.sequence", contract)
    explicit = config.get("samples", {})
    if not isinstance(explicit, dict):
        raise ValueError("Supply sample profiles by sample ID.")
    sources = {}
    mappings = {}
    panels = previews.panels(dict(figures=stage.figures))
    for batch, entry in zip(stage.batches, entries, strict=True):
        mapping = entry.get("sample_map", {})
        if not isinstance(mapping, dict) or any(
            not isinstance(v, str) or not v.strip() or v != v.strip() for v in mapping.values()
        ):
            raise ValueError("sample_map requires nonempty target sample IDs.")
        seen = set()
        for name in entry["panels"].values():
            used = _identities(panels[name])
            _mapped(dict.fromkeys(used), mapping)
            seen.update(used)
            mappings[name] = mapping
            for old in used:
                sid = mapping.get(old, old)
                sources.setdefault(sid, stage.profiles[name].get(old, {}))
        if mapping.keys() - seen:
            raise ValueError("sample_map refers to a sample outside the selected panels.")
        batch["sample_map"] = mapping
    styles = policy["samples"]
    for i, key in enumerate(dict.fromkeys([*styles, *explicit, *sources])):
        origin = sources.get(key, {})
        style = dict(color=colors[i % len(colors)], marker=markers[i % len(markers)])
        if not harmonize:
            style.update(origin)
        else:
            for field in ("role", "group", "material", "radar"):
                if field in origin:
                    style[field] = origin[field]
            if origin.get("conditions"):
                style["conditions"] = {
                    k: colors[(i + j * len(sources)) % len(colors)]
                    for j, k in enumerate(origin["conditions"])
                }
        style.update(styles.get(key, {}))
        provided = explicit.get(key, {})
        if not isinstance(provided, dict):
            raise ValueError("Supply a style object for each sample.")
        style.update(provided)
        if key in styles and style != styles[key]:
            raise ValueError(
                "Import cannot change an existing profile. Review a paper revision first."
            )
        styles[key] = style
    if styles:
        linked.profiles(dict(samples=styles, units=policy["units"]))
    return mappings


def prepare(study, doc, grid, paths, state, body, group):
    if set(body) - {"imports", "paper", "theme", "journal", "harmonize_style", "retarget_widths"}:
        raise ValueError(
            "Supply imports and optional paper_config, journal, theme and style flags."
        )
    harmonize = body.get("harmonize_style", True)
    resize = body.get("retarget_widths", False)
    if type(harmonize) is not bool or type(resize) is not bool:
        raise ValueError("Use booleans for harmonize_style and retarget_widths.")
    stage = consolidate.stage_import(study, body["imports"])
    target = next((g for g in grid if g["id"] == group), None)
    if not target:
        raise ValueError("Select an existing grid group.")
    config = body.get("paper", {})
    if not isinstance(config, dict) or set(config) - {
        "samples",
        "palette",
        "units",
        "journal",
        "theme",
    }:
        raise ValueError("Import sample profiles, palette and target journal or theme only.")
    policy = doc.setdefault("paper", dict(samples={}, units={}))
    for key in ("journal", "theme", "palette", "units"):
        if key in config or key in body:
            value = body.get(key, config.get(key))
            if doc["figures"] and value != policy.get(
                key, {"journal": "house", "theme": "default"}.get(key)
            ):
                raise ValueError(
                    "Import into the current paper style. Review a global change separately."
                )
            policy[key] = value
    journal = policy.get("journal", "house")
    journals.profile(journal)
    contract = themes.active(doc, {})
    mappings = _profiles(stage, body["imports"], config, policy, contract, harmonize)
    if stage.tables:
        tables = policy.setdefault("tables", {})
        if stage.tables.keys() & tables.keys():
            raise ValueError("A named table already exists in the target paper.")
        for key, row in stage.tables.items():
            batch = next(b for b in stage.batches if key.startswith(b["batch_slug"] + ":"))
            _binding(row, batch["sample_map"])
        tables.update(stage.tables)
    if stage.workbooks:
        policy.setdefault("workbooks", []).extend(stage.workbooks)
    if stage.checks:
        doc.setdefault("prepared_checks", {}).update(stage.checks)
    paths.update(stage.paths)
    doc["scripts"].update(stage.embedded)
    before = {f["name"]: project.digest(f["datasets"]) for f in stage.figures}
    for fig in stage.figures:
        name = fig["name"]
        if (
            not isinstance(name, str)
            or not name.strip()
            or name.strip() != name
            or "/" in name
            or "\0" in name
        ):
            raise ValueError("Use a nonempty panel name without path separators.")
        if fig.get("domain_contracts"):
            policy.setdefault("embedded_domains", {}).update(fig["domain_contracts"])
        doc["figures"].append(fig)
        target["panels"].append(name)
    previews.panels(doc)
    with domains.using(doc):
        for fig in stage.figures:
            _panel(fig, stage, mappings[fig["name"]], doc, contract, harmonize)
            if not resize:
                journals.retarget(fig["spec"], journal)
                figure.fit(fig)
        if resize:
            retarget.prepare(doc, grid, state, dict(target_journal=journal, panels=list(before)))
        changes.finalize(doc)
    for fig in stage.figures:
        if project.digest(fig["datasets"]) != before[fig["name"]]:
            raise ValueError("An import cannot change measurements.")
        derivation.validate(fig)
    return stage
