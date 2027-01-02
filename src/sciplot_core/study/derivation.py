"""Verify external computation evidence. Never evaluate a formula or run a script."""

from hashlib import sha256
from math import isfinite
from pathlib import Path
import re

from sciplot_core.current.observations import matches, moments

from sciplot_core.current import project, samples, tables as prepared
from sciplot_core.current.addresses import catalog
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.rendering_contract.quantities import canonical_unit, header
from . import lineage


def text(row, key):
    value = row.get(key) if isinstance(row, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"derivation: require nonempty {key}.")
    return value


def digest(row, key):
    value = text(row, key)
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError(f"derivation: invalid {key}.")
    return value


def relative(row, key, folder):
    value = text(row, key)
    parts = value.split("/")
    if len(parts) < 2 or parts[0] != folder or set(parts) & {"", ".", ".."}:
        raise ValueError(f"derivation: expected a relative path in {folder}/.")
    return value


def numeric(value):
    return type(value) in (float, int) and isfinite(value)


def match(sid, field, value, expected, *, index=None):
    if not numeric(value) or not matches(value, expected):
        hint = ""
        if index is not None and field in ("sd", "sem"):
            divisor = " / math.sqrt(len(values))" if field == "sem" else ""
            hint = (
                f" Recompute summaries[{index}].{field} on included specimens with sample SD (ddof=1). "
                f"Example {field} = statistics.stdev(values){divisor}"
            )
        raise ValueError(f"derivation {sid} {field}: expected {expected!r}, found {value!r}.{hint}")


def groups(data):
    """Return independent checks, never infer a missing measurement or a missing summary."""
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
    ):
        raise ValueError("Expected derivation schema_version 1.")
    for key in ("quantity", "script_id"):
        text(data, key)
    missing = data.get("unit_unreported", False)
    if not isinstance(missing, bool) or (missing and data.get("unit") != ""):
        raise ValueError('derivation: unit_unreported=true requires unit="".')
    if not missing:
        text(data, "unit")
    digest(data, "script_sha256")
    method = data.get("method")
    text(method, "title")
    if "formula" in method:
        text(method, "formula")
    if not isinstance(method.get("parameters", {}), dict):
        raise ValueError("Expected a method.parameters object.")
    for field in ("raw_inputs", "specimens", "summaries"):
        if not isinstance(data.get(field), list) or not data[field]:
            raise ValueError(f"derivation: require {field}.")
    if not isinstance(data.get("excluded", []), list):
        raise ValueError("Expected an excluded list.")
    raw = set()
    for row in data["raw_inputs"]:
        key = text(row, "raw_id")
        relative(row, "path", "raw")
        digest(row, "sha256")
        if key in raw:
            raise ValueError(f"Duplicate raw_id {key}.")
        raw.add(key)
    found = {}
    excluded = set()
    for row in data.get("excluded", []):
        key = text(row, "sample_id"), text(row, "specimen_id")
        text(row, "reason")
        if key in excluded:
            raise ValueError(f"Duplicate excluded specimen {key}.")
        excluded.add(key)
    seen = set()
    for row in data["specimens"]:
        sid, ident = text(row, "sample_id"), text(row, "specimen_id")
        key = sid, ident
        if key in seen or type(row.get("included")) is not bool or not numeric(row.get("value")):
            raise ValueError(
                f"{key}: expected unique specimen, boolean included and numeric value."
            )
        seen.add(key)
        if "trace_ref" in row:
            trace = row["trace_ref"]
            text(trace, "panel")
            if "source" in trace:
                relative(trace, "source", "prepared")
        if "window" in row:
            window = row["window"]
            if (
                not isinstance(window, dict)
                or not all(numeric(window.get(k)) for k in ("x_min", "x_max"))
                or window["x_min"] > window["x_max"]
            ):
                raise ValueError(f"Invalid window for {key}.")
            text(window, "x_unit")
        if row["included"]:
            if key in excluded:
                raise ValueError(f"Included and excluded specimen {key}.")
            found.setdefault(sid, {})[ident] = row["value"]
        elif key not in excluded:
            text(row, "reason")
    result = {}
    for index, row in enumerate(data["summaries"]):
        sid = text(row, "sample_id")
        values = list(found.get(sid, {}).values())
        n = len(values)
        if sid in result or type(row.get("n")) is not int or row["n"] != n or n < 2:
            raise ValueError(
                f"{sid}: require one summary, n = {n} included specimens (>=2), found {row.get('n')!r}."
            )
        stats = moments(values)
        for key, value in stats.items():
            match(sid, key, row.get(key), value, index=index)
        if "error_definition" in row and row["error_definition"] not in ("SD", "SEM", "min_max"):
            raise ValueError(f"{sid}: specify SD, SEM or min_max.")
        result[sid] = dict(values=found[sid], **stats)
    if result.keys() != found.keys():
        raise ValueError("Every included sample needs a summary.")
    return result


def sidecar(path):
    return str(Path(path).with_suffix(".derivation.json"))


def registered(study, state, path, script_id=None):
    """Read exact external bytes once and pin the output, executable and raw inputs together."""
    name = sidecar(path)
    file = study.sidecar_path(name)
    if not file.exists():
        return None
    if not path.startswith("prepared/"):
        raise ValueError("Use a registered prepared/ table for a derivation manifest.")
    raw = study.path(name, "prepared").read_bytes()
    data = decode_json(raw)
    groups(data)
    key = data["script_id"]
    script = state["scripts"].get(key)
    if (
        not script
        or script_id not in (None, key)
        or set(script["inputs"]) != {r["raw_id"] for r in data["raw_inputs"]}
    ):
        raise ValueError(f"{name}: check registered script_id and raw_inputs.")
    paths = {script["path"]: data["script_sha256"]}
    if data["script_sha256"] != script["sha256"]:
        raise ValueError(f"{name}: script_sha256 differs from registration.")
    for row in data["raw_inputs"]:
        src = state["raw_files"][row["raw_id"]]
        if any(src[k] != row[k] for k in ("path", "sha256")):
            raise ValueError(f"{name}: raw_inputs {row['raw_id']} differs from registration.")
        paths[row["path"]] = row["sha256"]
    for source, expected in paths.items():
        if lineage.disk_hash(study, source) != expected:
            raise ValueError(f"derivation_stale: {source} differs from {expected}.")
    output = lineage.disk_hash(study, path)
    if not output or data.get("output_sha256", output) != output:
        raise ValueError(f"{path}: missing output or wrong output_sha256.")
    receipt = dict(
        path=path,
        sha256=output,
        manifest=name,
        manifest_sha256=sha256(raw).hexdigest(),
        script=script["path"],
        **({"unit_unreported": True} if data.get("unit_unreported") else {}),
    )
    return receipt, raw.decode("utf-8")


def register(study, state, key):
    script = state["scripts"][key]
    for path in script["outputs"]:
        if path.endswith(".derivation.json"):
            continue
        if pair := registered(study, state, path, key):
            script.setdefault("derivations", {})[path] = pair[0]


def inputs(record, data):
    return {
        record["path"]: record["sha256"],
        record["manifest"]: record["manifest_sha256"],
        record["script"]: data["script_sha256"],
        **{r["path"]: r["sha256"] for r in data["raw_inputs"]},
    }


def bindings(fig, key, data):
    """Match the actual plotted channels, not display strings or formula text."""
    verified = groups(data)
    rows = {r["sample_id"]: r for r in data["summaries"]}
    result = []
    for src in fig["sources"]:
        role = src.get("statistic_role", "")
        if lineage.table_key(src) != key or role in ("replicates", "x_replicates", "y_replicates"):
            continue
        dataset = src["dataset_id"]
        axis = {}
        if role in ("x_summary", "y_summary"):
            d = role[0]
            group = src["statistic_id"]
            dimension = fig["statistics"][group]["dimensions"][d]
            # One schema-v1 manifest certifies one physical quantity. A wide
            # summary may also carry a second, separately verified property.
            if (
                dimension["quantity"].casefold() != data["quantity"].casefold()
                or canonical_unit(data["unit"]) != dimension["unit"]
            ):
                continue
            dataset = group + ":x_summary"
            combined = fig["datasets"][dataset]["columns"]
            cols = {
                "x": combined["x"],
                **{"y" + suffix: combined[d + suffix] for suffix in ("", "_low", "_high")},
            }
            axis = {"channel": d}
        else:
            cols = fig["datasets"][dataset]["columns"]
            if (
                src["y_quantity"].casefold() != data["quantity"].casefold()
                or canonical_unit(data["unit"]) != cols["y"]["unit"]
            ):
                raise ValueError(
                    f"{key}: derivation quantity or unit does not match {src['y_quantity']} ({cols['y']['unit']})."
                )
        for i, (category, sid, _) in enumerate(samples.identities(src)):
            if sid not in verified:
                raise ValueError(f"{key}: no derivation summary for {sid}.")
            fact = verified[sid]
            record = (
                fig["statistics"].get(src.get("statistic_id"))
                or src.get("statistics", {}).get(category)
                or src.get("mean_evidence")
            )
            if axis:
                record = record["dimensions"][axis["channel"]]
            if record and not record.get("summary_only"):
                values = record["values"]
                if len(values) != len(fact["values"]):
                    raise ValueError(f"{sid}: different specimen count.")
                if "specimens" in record and "observation_ids" not in record:
                    for ident, value in zip(record["specimens"], values, strict=True):
                        if ident not in fact["values"]:
                            raise ValueError(f"{sid}: unknown specimen {ident}.")
                        match(sid, f"specimen {ident}", value, fact["values"][ident])
                else:
                    for v, expected in zip(
                        sorted(values), sorted(fact["values"].values()), strict=True
                    ):
                        match(sid, "specimen", v, expected)
            if len(cols["y"]["values"]) != len(src.get("categories", [sid])):
                raise ValueError(f"{key}: require a single summary per sample.")
            match(sid, "mean", cols["y"]["values"][i], fact["mean"])
            definition = rows[sid].get("error_definition", data.get("error_definition"))
            if record and ("sem" in record or "sd" in record):
                bound = "SEM" if "sem" in record else "SD"
                if definition and bound != definition:
                    raise ValueError(f"{sid}: expected {definition}, bound {bound}.")
                definition = bound
            if definition is not None and definition not in ("SD", "SEM", "min_max"):
                raise ValueError(f"{sid}: specify SD, SEM or min_max.")
            if "y_low" in cols:
                definition = definition or "SD"
                if definition == "min_max":
                    ends = min(fact["values"].values()), max(fact["values"].values())
                else:
                    spread = fact[definition.lower()]
                    ends = fact["mean"] - spread, fact["mean"] + spread
                for end, value in zip(("y_low", "y_high"), ends, strict=True):
                    match(sid, f"{definition} {end}", cols[end]["values"][i], value)
            else:
                definition = None
            result.append(
                dict(
                    dataset_id=dataset,
                    **axis,
                    sample_id=sid,
                    error_definition=definition,
                    x=cols["x"]["values"][i],
                    statistic_id=src.get("statistic_id"),
                )
            )
    if not result:
        raise ValueError(f"{key}: a derivation must bind a summary.")
    return result


def check_summary(study, fig, key, receipt, data, cache):
    """Validate ancillary n and uncertainty columns on plain, directly bound summary tables."""
    summaries = {r["sample_id"]: r for r in data["summaries"]}
    for src in fig["sources"]:
        if lineage.table_key(src) != key or "statistic_role" in src or "link" in src:
            continue
        origin = fig["datasets"][src["dataset_id"]]["provenance"]["sources"][0]
        table = prepared.snapshot(
            study.path(receipt["path"], "prepared"), origin["table_selection"]["sheet"], cache
        )
        if table.sha256 != receipt["sha256"]:
            raise project.Conflict("Prepared evidence changed while checking statistics.")
        for i, (_, sid, _) in enumerate(samples.identities(src)):
            row = origin["rows"][i]
            for j, name in enumerate(table.headers):
                label, unit = header(name)
                field = label.casefold()
                if field not in ("n", "sd", "sem", "mean"):
                    continue
                if unit and field != "n" and canonical_unit(unit) != canonical_unit(data["unit"]):
                    raise ValueError(f"{sid}: conflicting {field} unit.")
                value = prepared.number(table.rows[row][j], row, j)
                match(sid, field, value, summaries[sid][field])


def validate(fig):
    """Reopen and verify even without any external files."""
    for key, e in fig.get("derivations", {}).items():
        receipt = e["receipt"]
        raw = e["text"].encode()
        data = decode_json(raw)
        relative(receipt, "script", "scripts")
        if (
            sha256(raw).hexdigest() != digest(receipt, "manifest_sha256")
            or sidecar(relative(receipt, "path", "prepared"))
            != relative(receipt, "manifest", "prepared")
            or data.get("output_sha256", receipt["sha256"]) != digest(receipt, "sha256")
            or bindings(fig, key, data) != e["bindings"]
        ):
            raise ValueError("Detached derivation evidence.")


def freeze(study, state, base, doc, tables, affected, kind):
    """Only new or deliberately replaced measurements may acquire fresh evidence."""
    files = {}
    previous = {f["plot_id"]: f for f in base["figures"]}
    cache = {}
    for fig in doc["figures"]:
        if fig["name"] not in affected:
            continue
        prior = previous.get(fig["plot_id"], {})
        existing = prior.get("derivations", {})
        evidence = {}
        for key in sorted({lineage.table_key(src) for src in fig["sources"]}):
            table = tables[key]
            path = table["path"]
            old = existing.get(key)
            if kind in ("rollback", "rename"):
                item = fig.get("derivations", {}).get(key)
                if item:
                    evidence[key] = item
                    if kind == "rename":
                        files.update(inputs(item["receipt"], decode_json(item["text"])))
                continue
            if kind in ("adjust", "retarget", "palette") and old:
                evidence[key] = old
                files.update(inputs(old["receipt"], decode_json(old["text"])))
                continue
            if path not in cache:
                cache[path] = registered(study, state, path)
            pair = cache[path]
            pinned = [
                v["derivations"][path]
                for v in state["scripts"].values()
                if path in v.get("derivations", {})
            ]
            if not pair:
                if old or pinned:
                    raise ValueError(f"derivation_stale: restore {sidecar(path)}.")
                files[sidecar(path)] = None
                continue
            receipt, raw = pair
            if receipt["sha256"] != table["sha256"] or any(pin != receipt for pin in pinned):
                raise ValueError(f"derivation_stale: check {path} and register the new output.")
            data = decode_json(raw)
            files.update(inputs(receipt, data))
            refs = {}
            for specimen in data["specimens"]:
                if trace := specimen.get("trace_ref"):
                    name = trace["panel"]
                    target = next((f for f in doc["figures"] if f["name"] == name), None)
                    if target and (
                        "source" not in trace
                        or any(
                            tables[lineage.table_key(s)]["path"] == trace["source"]
                            for s in target["sources"]
                        )
                    ):
                        refs[name] = target["plot_id"]
                    elif old and old["text"] == raw and name in old["traces"]:
                        refs[name] = old["traces"][name]
            bound = bindings(fig, key, data)
            check_summary(study, fig, key, receipt, data, cache)
            evidence[key] = dict(receipt=receipt, text=raw, bindings=bound, traces=refs)
        if evidence:
            fig["derivations"] = evidence
        else:
            fig.pop("derivations", None)
    return files


def drift(study, state, doc, links, scanned):
    issues = []
    bound = {row["path"] for row in links["tables"].values()}
    for script in state["scripts"].values():
        for output, receipt in script.get("derivations", {}).items():
            if output in bound:
                continue
            for source, expected in [
                (output, receipt["sha256"]),
                (receipt["manifest"], receipt["manifest_sha256"]),
            ]:
                if source not in scanned:
                    scanned[source] = lineage.disk_hash(study, source)
                if scanned[source] != expected:
                    issues.append(
                        dict(
                            code="derivation_stale",
                            status="derivation_stale",
                            path=source,
                            expected=expected,
                            actual=scanned[source],
                            table=output,
                            **lineage.impact(state, links, dict(table=output)),
                        )
                    )
    for fig in doc["figures"]:
        for key in links["panels"][fig["name"]]["tables"]:
            table = links["tables"][key]
            path = table["path"]
            e = fig.get("derivations", {}).get(key)
            if e:
                rec = e["receipt"]
                data = decode_json(e["text"])
                files = inputs(rec, data)
                script = state["scripts"].get(data["script_id"], {})
                if (
                    script.get("path") != rec["script"]
                    or script.get("sha256") != data["script_sha256"]
                    or set(script.get("inputs", [])) != {r["raw_id"] for r in data["raw_inputs"]}
                    or any(
                        any(
                            state["raw_files"].get(r["raw_id"], {}).get(k) != r[k]
                            for k in ("path", "sha256")
                        )
                        for r in data["raw_inputs"]
                    )
                    or table["sha256"] != rec["sha256"]
                    or path != rec["path"]
                ):
                    files[rec["manifest"]] = "registration_changed"
            else:
                name = sidecar(path)
                try:
                    if not study.sidecar_path(name).exists():
                        continue
                except ValueError:
                    files = {name: "invalid_path"}
                else:
                    files = {name: "unbound"}
            for name, expected in files.items():
                if name not in scanned:
                    scanned[name] = lineage.disk_hash(study, name)
                if scanned[name] is None and lineage.frozen_only(study, state, name, expected):
                    continue
                if scanned[name] != expected:
                    issues.append(
                        dict(
                            code="derivation_stale",
                            status="derivation_stale",
                            path=name,
                            expected=expected,
                            actual=scanned[name],
                            table=key,
                            **lineage.impact(state, links, dict(table=key)),
                        )
                    )
    return list({project.digest(row): row for row in issues}.values())


def has_cards(fig):
    return bool(fig.get("derivations")) or any(
        "computed" in r for r in fig.get("statistics", {}).values()
    )


def _computed_cards(study, fig, ids, links, bracket, item):
    for src in fig["sources"]:
        group = src.get("statistic_id")
        if not src.get("input_role") or not ids.intersection(
            {src["dataset_id"], group + ":replicates"}
        ):
            continue
        key = lineage.table_key(src)
        if key in fig.get("derivations", {}):
            continue
        ds = fig["datasets"][src["dataset_id"]]
        x = ds["columns"]["x"]["values"][0]
        if bracket and x not in (item["x1"], item["x2"]):
            continue
        record = fig["statistics"][group]
        table = links["tables"][key]
        stale = (
            [] if lineage.disk_hash(study, table["path"]) == table["sha256"] else [table["path"]]
        )
        stats = record["computed"]
        method = stats["method"]
        if "external_box" in record:
            method = "Arithmetic mean, sample SD (n-1), SEM = SD / sqrt(n), external box (method unverified)"
        yield dict(
            dataset_id=src["dataset_id"],
            statistic_id=group,
            sample_id=record["sample_id"],
            quantity=record["quantity"],
            unit=record["unit"],
            condition=record.get("condition"),
            x=x,
            error_definition="SEM" if "sem" in record else "SD",
            method=dict(title=method),
            summary=dict(
                sample_id=record["sample_id"],
                n=record["n"],
                **{**record.get("external_box", stats["box"]), "mean": record["mean"]},
                sd=stats["sd"],
                sem=stats["sem"],
            ),
            specimens=[
                dict(specimen_id=sid, value=value, row=row + 1)
                for sid, value, row in zip(
                    record["specimens"], record["values"], record["rows"], strict=True
                )
            ],
            observation_ids=record.get("observation_ids"),
            excluded=[],
            trace_panels=[],
            verified=not stale,
            stale=stale,
            raw_inputs=[table],
        )


def cards(study, panel, target, expected=None, proposal_id=None):
    if proposal_id is None:
        state, _, doc, generation = study.snapshot(readonly=True)
    else:
        from .state import read

        with study.locked(readonly=True):
            doc, record = study.review_document(proposal_id, panel, expected)
            generation = record["generation"]
            state = dict(read(study.state), tables=record["tables"], grid=record["grid"])
    if expected not in (None, generation):
        raise project.Conflict("Reopen the current panel.")
    by_id = {f["plot_id"]: f["name"] for f in doc["figures"]}
    fig = next((f for f in doc["figures"] if f["name"] == panel), None)
    if not fig:
        raise ValueError("Unknown panel.")
    item = catalog(fig["declaration"]).get(target)
    if not item:
        raise ValueError("Unknown provenance target.")
    links = lineage.graph(state, doc)
    issues = drift(study, state, doc, links, {})
    result = []
    for view in fig["spec"]["views"]:
        view_id = view["id"].removeprefix("view:")
        bracket = target.startswith(f"decoration:{view_id}:") and item["type"] == "bracket"
        ids = {
            layer["dataset_id"]
            for layer in view["layers"]
            if (bracket or layer["id"] == target) and "dataset_id" in layer
        }
        if not ids:
            continue
        result.extend(_computed_cards(study, fig, ids, links, bracket, item))
        for key, e in fig.get("derivations", {}).items():
            data = decode_json(e["text"])
            rec = e["receipt"]
            stale = [d["path"] for d in issues if d["table"] == key]
            for b in e["bindings"]:
                if b["dataset_id"] not in ids and not (
                    b["statistic_id"] and b["statistic_id"] + ":replicates" in ids
                ):
                    continue
                if bracket and b["x"] not in (item["x1"], item["x2"]):
                    continue
                sid = b["sample_id"]
                specimens = [r for r in data["specimens"] if r["sample_id"] == sid]
                traces = {
                    e["traces"].get(r["trace_ref"]["panel"]) for r in specimens if "trace_ref" in r
                }
                result.append(
                    dict(
                        **b,
                        quantity=data["quantity"],
                        unit=data["unit"],
                        method=data["method"],
                        summary=next(r for r in data["summaries"] if r["sample_id"] == sid),
                        specimens=[r for r in specimens if r["included"]],
                        excluded=[r for r in data.get("excluded", []) if r["sample_id"] == sid]
                        + [r for r in specimens if not r["included"] and r.get("reason")],
                        trace_panels=sorted(by_id[t] for t in traces if t in by_id),
                        verified=not stale,
                        stale=stale,
                        script_id=data["script_id"],
                        script_sha256=data["script_sha256"],
                        raw_inputs=data["raw_inputs"],
                        manifest_sha256=rec["manifest_sha256"],
                        output_sha256=rec["sha256"],
                    )
                )
    return dict(panel=panel, target=target, generation=generation, cards=result)
