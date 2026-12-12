"""Build one immutable set of measured columns per plotted series."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from sciplot_core.rendering_contract.quantities import canonical_unit, catalog, header
from .contracts import quantity, resolve_axis
from .tables import dataset, index_for, normal, read_table

COLUMNS = {
    "source",
    "sheet",
    "x",
    "y",
    "z",
    "low",
    "high",
    "label",
    "unit_row",
    "sample_row",
    "x_unit",
    "y_unit",
    "z_unit",
    "x_quantity",
    "y_quantity",
    "sha256",
}
FIGURE = COLUMNS | {
    "rule_id",
    "name",
    "series",
    "x_label",
    "y_label",
    "x_scale",
    "y_scale",
    "legend",
    "legend_columns",
    "line_only",
    "marker_every",
    "line_width_pt",
    "color_range",
    "marks",
    "script",
    "endotherm",
    "stack",
    "boxes",
}


def only_keys(mapping, allowed):
    if not isinstance(mapping, dict):
        raise ValueError("Expected a JSON object.")
    unknown = set(mapping) - allowed
    if unknown:
        raise ValueError("Unsupported fields: " + ", ".join(sorted(unknown)))


def archive_script(project, path):
    if not path:
        return None
    script = Path(path).expanduser()
    if not script.is_file():
        raise ValueError("Supply a regular script file.")
    with script.open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Supply a UTF-8 preprocessing script of at most 2 MB.")
    key = sha256(raw).hexdigest()
    project["scripts"][key] = {"name": script.name, "text": raw.decode("utf-8")}
    return key


def _column(names, key, role, rule_id, rule):
    if key is not None:
        try:
            return index_for(names, key)
        except ValueError:
            if not isinstance(key, str) or any(
                normal(header(n)[0]) == normal(key) for n in names
            ):
                raise
            candidates = {quantity(rule_id, key)}
            if (
                quantity(rule_id, key) in rule.get(role + "_options", [rule[role]])
                and [normal(header(n)[0]) for n in names].count(role) == 1
            ):
                return index_for(names, role)
            if candidates == {role}:
                raise
    else:
        candidates = {rule[role], role}
    matches = [
        i
        for i, name in enumerate(names)
        if quantity(rule_id, header(name)[0]) in candidates
    ]
    if len(matches) == 1:
        return matches[0]
    raise ValueError(f"Select the {role} column explicitly from {names}.")


def _paired_sample(row):
    # Never consume an observation as a sample label, even when x equals y.
    for left, right in zip(row[::2], row[1::2], strict=True):
        if (
            not isinstance(left, str)
            or left != right
            or not left.strip()
            or normal(left) in {"na", "n/a", "null", "none", "missing", "_"}
        ):
            return False
        try:
            float(left)
        except ValueError:
            continue
        return False
    return True


def _bindings(request, rule_id, rule, cache):
    base = {k: v for k, v in request.items() if k in COLUMNS}
    series = request.get("series", [{}])
    if not isinstance(series, list) or not series:
        raise ValueError("Supply at least one series.")
    for entry in series:
        only_keys(entry, COLUMNS)
        opts = {**base, **entry}
        if not opts.get("source"):
            raise ValueError("Each series needs a source table.")
        path = Path(opts["source"]).expanduser().resolve(strict=True)
        key = (path, opts.get("sheet"))
        if key not in cache:
            cache[key] = read_table(*key)
        table = cache[key]
        if "sha256" in opts and opts["sha256"] != table.sha256:
            raise ValueError("The prepared input differs from its requested digest.")
        names = table.headers
        # Explicitly paired, named DSC blocks are the only automatic multi-pair layout.
        if (
            rule.get("sample_blocks")
            and len(names) > 2
            and len(names) % 2 == 0
            and not {"series", "x", "y", "label"} & request.keys()
            and [normal(header(n)[0]) for n in names]
            == ["temperature", "heat_flow"] * (len(names) // 2)
        ):
            if len(table.rows) < 4 or not _paired_sample(table.rows[2]):
                raise ValueError(
                    "Provide the DSC sample row or select the column pairs explicitly."
                )
            for i in range(0, len(names), 2):
                yield (
                    table,
                    {**opts, "x": i, "y": i + 1, "sample_row": 2, "unit_row": 1},
                )
        else:
            yield table, opts


def _metadata(table, columns, options):
    # Recognize only a complete declared units row, never a row of numbers.
    unit_row = options.get("unit_row")
    if "unit_row" not in options:
        units = [str(table.rows[1][i] or "").strip() for i in columns.values()]
        known = (
            {axis[1] for axis in catalog()["axes"].values()}
            | set(catalog()["modulus_units"])
            | {"s", "h", "m", "min"}
        )
        if any(any(c.isalpha() or c in "%°" for c in u) for u in units) and all(
            canonical_unit(u) in known for u in units
        ):
            unit_row = 1
    if unit_row is not None and (type(unit_row) is not int or unit_row != 1):
        raise ValueError(
            "The optional unit row must immediately follow the header (unit_row=1)."
        )
    start = 2 if unit_row else 1
    sample_row = options.get("sample_row")
    if sample_row is not None:
        if (
            type(sample_row) is not int
            or sample_row != start
            or sample_row >= len(table.rows)
        ):
            raise ValueError(
                "The sample row must immediately follow the declared metadata."
            )
        start += 1
    return start, sample_row, unit_row


def measurements(request, name, rule, cache):
    only_keys(request, FIGURE)
    data, records, shared, categories = {}, [], {}, []
    for i, (table, opts) in enumerate(_bindings(request, name, rule, cache)):
        headers = table.headers
        cols = {
            role: _column(headers, opts.get(role), role, name, rule)
            for role in ("x", "y")
        }
        grid = rule.get("marks") == "grid"
        if grid != ("z" in opts):
            raise ValueError("Select x/y/z only for a heatmap.")
        if grid:
            cols["z"] = index_for(headers, opts["z"])
        if "low" in opts or "high" in opts:
            if "low" not in opts or "high" not in opts or grid:
                raise ValueError(
                    "Supply both processed absolute lower and upper limits."
                )
            for field in ("low", "high"):
                cols["y_" + field] = index_for(headers, opts[field])
        start, sr, ur = _metadata(table, cols, opts)
        if (
            rule.get("sample_blocks")
            and len(headers) == 2
            and ur == 1
            and "sample_row" not in opts
            and len(table.rows) > start
            and _paired_sample(table.rows[start])
        ):
            sr = start
            start += 1
        units, axes = {}, {}
        for role, idx in cols.items():
            h, u = header(headers[idx])
            observed = [u]
            if ur:
                observed.append(str(table.rows[ur][idx] or ""))
            if role in ("x", "y"):
                options = {**request, **opts}
                selector = opts.get(role)
                if (
                    isinstance(selector, str)
                    and normal(h) in {role, "value"}
                    and selector != role
                ):
                    if quantity(name, selector) in catalog()["axes"]:
                        options.setdefault(role + "_quantity", selector)
                coord = resolve_axis(
                    name, rule, role, h, opts.get(role + "_unit"), observed, options
                )
                units[role], axes[role] = coord["unit"], coord
            else:
                declared = units["y"] if role.startswith("y_") else opts.get("z_unit")
                facts = {
                    canonical_unit(x) for x in [*observed, declared] if x is not None
                }
                if len(facts) > 1:
                    raise ValueError("Inconsistent measurement and bound units.")
                units[role] = next(iter(facts), "")
        if not shared:
            shared = {key: dict(value) for key, value in axes.items()}
        elif shared["x"] != axes["x"] or any(
            shared["y"][field] != axes["y"][field]
            for field in ("unit", "scale", "direction")
        ):
            raise ValueError(
                "A shared axis requires matching units, scale and x quantity."
            )
        y = axes["y"]["quantity"]
        shared_y = shared["y"]
        if shared_y["quantity"] != y:
            members = set(shared_y.get("quantity_members", [shared_y["quantity"]])) | {
                y
            }
            if not any(members <= set(group) for group in catalog()["shared_axes"]):
                raise ValueError("These response quantities require separate figures.")
            labels = [catalog()["axes"][k][0] for k in sorted(members)]
            shared_y.update(
                quantity="response",
                quantity_members=sorted(members),
                label=request.get("y_label")
                or ", ".join(labels) + " (" + shared_y["unit"] + ")",
            )
        sample = str(opts.get("label") or Path(table.name).stem)
        if sr is not None:
            labels = {str(table.rows[sr][j] or "").strip() for j in cols.values()}
            if "" in labels or len(labels) != 1:
                raise ValueError("The selected pair does not share one sample ID.")
            sample = opts.get("label") or labels.pop()
        if not sample.strip() or any(item["sample"] == sample for item in records):
            raise ValueError("Provide a distinct nonempty label for every series.")
        values, region, labels = dataset(
            table,
            cols,
            units,
            start=start,
            sample_row=sr,
            unit_row=ur,
            categorical=rule["x"] == "category",
            grouped="boxes" in request,
        )
        if (labels or grid) and i:
            raise ValueError(
                "Use one prepared categorical or heatmap table per figure."
            )
        categories = labels
        sid = f"source:{i}"
        data[sid] = {
            "id": sid,
            "columns": values,
            "provenance": {
                "sources": [
                    {
                        "source_id": sid,
                        "sha256": table.sha256,
                        "table_selection": region,
                        "column_indices": cols,
                        "rows": list(range(start, len(table.rows))),
                    }
                ],
                "transforms": [],
            },
        }
        details = {}
        if labels:
            details["categories"] = labels
        if "boxes" in request:
            boxes = request["boxes"]
            if (
                not labels
                or "y_low" in cols
                or not isinstance(boxes, dict)
                or set(boxes) != set(labels)
            ):
                raise ValueError(
                    "Provide one externally computed box summary for each category."
                )
            details["boxes"] = boxes
        records.append(
            {
                **details,
                "dataset_id": sid,
                "sample": sample,
                "file": table.name,
                "y_quantity": y,
            }
        )
    return data, records, shared, categories
