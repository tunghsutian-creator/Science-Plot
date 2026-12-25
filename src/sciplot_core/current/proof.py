"""Compare scientific data here and send only presentation data and PDFs to Qt."""

from sciplot_core.plot_backends.managed import Renderer


def differences(base, stage, code, writer=None, *, routes=None):
    from functools import partial
    from .observations import changed_cells, statistic_changes, grid_row
    from .delivery_index import _text
    from sciplot_core.foundation.strict_json import decode_json

    a, b = (decode_json((p / "data" / (code + ".json")).read_bytes()) for p in (base, stage))
    count = 0
    rows = []

    def note(sample, field, old, new, index=None, unit=None, *, source=None, display=None):
        nonlocal count
        count += 1
        if writer is not None:
            source = source or {}
            link = source.get("link", {})
            sid = source.get("sample_id")
            if "row_samples" in link:
                sid = sample if sample in link["row_samples"] else None
            writer.writerow(
                [
                    _text(x) if isinstance(x, str) else x
                    for x in [
                        code,
                        sample,
                        field,
                        index,
                        unit,
                        old,
                        new,
                        sid,
                        link.get("condition"),
                        link.get("table"),
                    ]
                ]
            )
        if len(rows) < 6:
            if display:
                old, new = display
            title = field if index is None else f"{field}  /  row {index}  {unit or ''}"
            rows.append(
                [
                    sample,
                    title,
                    "—" if old is None else old,
                    "—" if new is None else new,
                ]
            )

    def rule(scale):
        bounds = scale["domain_rule"]
        if "padding" in bounds:
            return "padding " + str(bounds["padding"])
        return [bounds[k].get("value", bounds[k]["mode"]) for k in ("minimum", "maximum")]

    def endpoints(scale):
        return " to ".join(format(v, ".5g") for v in scale["domain"])

    axes = {axis["id"]: axis for axis in a["axes"]}
    for new in b["axes"]:
        old = axes[new["id"]]
        left, right = old["scale"], new["scale"]
        if left["domain_rule"] != right["domain_rule"]:
            note(old["id"], "bounds policy", rule(left), rule(right))
        if left["domain"] != right["domain"]:
            note(
                old["id"],
                "auto range" if left["domain_rule"] == right["domain_rule"] else "range",
                endpoints(left),
                endpoints(right),
            )
        for prop in ["label", "ticks", "tick_labels"]:
            if (
                prop == "ticks"
                and left["domain"] != right["domain"]
                and old["ticks_mode"] == new["ticks_mode"] == "automatic"
            ):
                continue
            if old.get(prop) != new.get(prop):
                note(old["id"], prop, old.get(prop), new.get(prop))

    def by_binding(sheet):
        return {item["binding_id"]: item for item in sheet["series"]}

    previous, current = by_binding(a), by_binding(b)
    origins = {item["binding_id"]: item for item in a["sources"]}
    for src in b["sources"]:
        binding = src["binding_id"]
        change = partial(note, source=src)
        before, after = previous[binding], current[binding]
        if before["n"] != after["n"]:
            change(after["label"], "observations", before["n"], after["n"])
        key = src["dataset_id"]
        sample = after["label"]
        left = a["datasets"][key]["columns"]
        right = b["datasets"][key]["columns"]
        prior = origins[binding]
        matrix = src.get("link", {}).get("row_samples")
        if matrix:
            for slot, label in enumerate(matrix, 1):
                for field, row, old, new, unit in changed_cells(
                    grid_row(left, slot), grid_row(right, slot)
                ):
                    change(label, field, old, new, row, unit)
        else:
            for field, row, old, new, unit in changed_cells(left, right):
                label = (
                    src["categories"][row - 1]
                    if "categories" in src and not {"link", "boxes"} & src.keys()
                    else sample
                )
                change(label, field, old, new, row, unit)
        for category in src.get("categories", [None]):
            label = sample if "link" in src else category or sample
            for field, row, old, new, unit in statistic_changes(
                prior, src, category, right["y"]["unit"]
            ):
                change(label, field, old, new, row, unit)
            old_hash = prior.get("statistics", {}).get(category, {}).get("checked_hash")
            new_hash = src.get("statistics", {}).get(category, {}).get("checked_hash")
            if old_hash != new_hash:
                review = src.get("statistics", {}).get(category, {}).get("review_with", {})
                upstream = src.get("link", {}).get("review_panel", "trace")
                target, page = (routes or {}).get(review.get("plot_id"), (upstream, None))
                change(
                    label,
                    f"Review of {target}",
                    old_hash,
                    new_hash,
                    display=(
                        "Prior trace" if old_hash else "Not reviewed",
                        f"Rechecked  /  p. {page}" if page else "Rechecked",
                    ),
                )
        if before["label"] != sample:
            change(sample, "legend", before["label"], sample)
        for oldmark, newmark in zip(before["marks"], after["marks"], strict=True):
            for prop in sorted(oldmark["style"].keys() | newmark["style"].keys()):
                old = oldmark["style"].get(prop, "auto")
                new = newmark["style"].get(prop, "auto")
                if old != new:
                    change(sample, prop, old, new)
    return count, rows


def proof(stage, records, base, writer=None, *, references=(), renderer: Renderer | None = None):
    from .publication import worker

    changed = [code for code, item in records.items() if item["action"] not in ("added", "reused")]
    first = int(bool(changed) and len(records) > 6) + (len(records) + 5) // 6 + 1
    routes = {
        records[code]["token"]["plot_id"]: (code, first + i) for i, code in enumerate(changed)
    }
    comparisons = {code: differences(base, stage, code, writer, routes=routes) for code in changed}
    inputs = (
        (root / "figures" / (code + ".pdf")).read_bytes()
        for root, keys in [(stage, records), (base, changed)]
        for code in keys
    )
    display = {
        code: dict(
            action=item["action"], evidence=dict(warnings=bool(item["evidence"].get("warnings")))
        )
        for code, item in records.items()
    }
    with worker(renderer) as lane:
        data, _ = lane.pdf_job(
            "proof_pdf", inputs, records=display, comparisons=comparisons, references=references
        )
    (stage / "proof.pdf").write_bytes(data)
