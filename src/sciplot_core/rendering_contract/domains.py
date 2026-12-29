"""Declarative domain packs. Each build or replay owns its catalogue via ContextVar."""

from contextlib import contextmanager
from copy import deepcopy
from functools import lru_cache, wraps
from inspect import signature
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from jsonschema import Draft202012Validator

from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from .quantities import active_catalog, builtin_catalog, catalog, register_quantities

NAME = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,63}$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 160, "pattern": r"^[^\x00-\x1f]+$"}
BOOL = {"type": "boolean"}
SCALE = {"enum": ["linear", "log"]}
DIRECTION = {"enum": ["ascending", "descending"]}
LIMIT = 512 * 1024


def record(fields, *required):
    return dict(
        type="object", properties=fields, required=list(required), additionalProperties=False
    )


def collection(item):
    return dict(type="object", propertyNames=NAME, additionalProperties=item, maxProperties=128)


@lru_cache(maxsize=1)
def validator():
    dimensions = builtin_catalog()["dimensions"]
    run = record(dict(text=TEXT, italic=BOOL, subscript=BOOL), "text", "italic")
    quantity = record(
        dict(
            label=TEXT,
            dimension={"enum": list(dimensions)},
            unit={"type": "string"},
            scale=SCALE,
            direction=DIRECTION,
            label_runs=dict(type="array", items=run, maxItems=20),
            aliases=dict(type="array", items=TEXT, maxItems=32, uniqueItems=True),
        ),
        "label",
        "dimension",
        "unit",
    )
    rule = record(
        dict(
            x=NAME,
            y=NAME,
            z=NAME,
            marks={"enum": ["line", "point", "point_line", "bar", "grid"]},
            x_scale=SCALE,
            y_scale=SCALE,
            x_direction=DIRECTION,
            y_direction=DIRECTION,
            zero_x=BOOL,
            zero_y=BOOL,
            hide_x_ticks=BOOL,
            hide_y_ticks=BOOL,
            keywords=TEXT,
            description=TEXT,
            trajectory={
                "oneOf": [
                    {"const": True},
                    record(
                        dict(
                            subsequent_opacity={
                                "type": "number",
                                "exclusiveMinimum": 0,
                                "maximum": 1,
                            },
                            subsequent_style={"enum": ["solid", "dashed", "dotted", "dash-dot"]},
                        )
                    ),
                ]
            },
            aspect={"oneOf": [{"const": "equal"}, {"type": "number", "exclusiveMinimum": 0}]},
        ),
        "x",
        "y",
    )
    return Draft202012Validator(
        record(
            dict(domain_id=NAME, quantities=collection(quantity), rules=collection(rule)),
            "domain_id",
            "rules",
        )
    )


# These IDs were valid laboratory names in a v4 project before 12.1.
# Only saved definitions can reserve them. Never reinterpret an old local
# quantity as a new physical channel in a built-in rule.
_NEW_QUANTITIES = {
    "area_density",
    "absolute_mass",
    "density",
    "specific_volume",
    "specific_heat",
    "tensile_modulus",
    "tensile_toughness",
    "line_length",
    "equivalent_diameter",
    "force",
    "displacement",
    "creep_compliance",
    "normalized_modulus",
    "relaxation_modulus",
    "normalized_intensity",
    "reflectance",
    "capacity_retention",
    "photon_energy",
    "absolute_intensity",
    "mass_loss_rate",
}
_NEW_ALIASES = {
    "specific_heat_capacity",
    "heat_capacity",
    "cp",
    "c_p",
    "break_strain",
    "strain_at_break",
    "load",
    "normalized_relaxation_modulus",
    "relative_modulus",
    "normalised_modulus",
    "normalised_intensity",
    "absolute_scattering_intensity",
    "normalised_stress",
}


def normalize(raw, *, existing=False):
    data = deepcopy(raw)
    error = next(validator().iter_errors(data), None)
    if error:
        raise ValueError(f"Invalid domain at {error.json_path}: {error.message}")
    if len(json.dumps(data, allow_nan=False, ensure_ascii=False).encode()) > LIMIT:
        raise ValueError("Domain pack is too large.")
    base = builtin_catalog()
    if data["domain_id"] in base["domains"] or not data["rules"]:
        raise ValueError("Use a new domain ID and at least one rule.")
    quantities = data.setdefault("quantities", {})
    for key, q in quantities.items():
        if (key in base["axes"] or key in base["quantities"] or key == "custom") and not (
            existing and key in _NEW_QUANTITIES | _NEW_ALIASES
        ):
            raise ValueError(f"Reserved quantity {key}.")
        if q["unit"] not in base["dimensions"][q["dimension"]]["units"]:
            raise ValueError(f"Use a canonical unit of dimension {q['dimension']}.")
        if q.get("label_runs") and "".join(r["text"] for r in q["label_runs"]) != q["label"]:
            raise ValueError("Label runs must reconstruct the title.")
        q.setdefault("scale", "linear")
        q.setdefault("direction", "ascending")
    for name, rule in data["rules"].items():
        if (
            name in base["rules"]
            or (name in base["rule_aliases"] and not (existing and name == "compressive_curve"))
            or name in {"multi_view", "geometry", "media", "media_view"}
        ):
            raise ValueError(f"Reserved rule {name}.")
        for role in "xyz":
            if role in rule and rule[role] not in base["axes"] and rule[role] not in quantities:
                raise ValueError(f"Unknown quantity {rule[role]}.")
        kind = rule.setdefault("marks", "grid" if "z" in rule else "line")
        if ("z" in rule) != (kind == "grid") or (kind == "bar") != (rule["x"] == "category"):
            raise ValueError("Use z with grid and categorical x with bar.")
        if rule.get("trajectory") is not None and kind not in ("line", "point_line"):
            raise ValueError("Trajectory requires a line.")
        if rule.get("aspect") == "equal" and any(
            rule.get(k + "_scale", (base["definitions"] | quantities)[rule[k]]["scale"]) != "linear"
            for k in "xy"
        ):
            raise ValueError("Equal aspect requires linear axes.")
    return data


def directory():
    return Path.home() / ".sciplot/domains"


def discover():
    for path in sorted(directory().glob("*.json")):
        if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
            raise ValueError(f"Invalid domain file {path.name}.")
        data = normalize(decode_json(path.read_bytes()), existing=True)
        if data["domain_id"] != path.stem:
            raise ValueError(f"The domain ID must match {path.name}.")
        yield data


def save(raw):
    data = normalize(raw)
    name = data["domain_id"]
    folder = directory()
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError("Choose a local domain directory.")
    target = folder / (name + ".json")
    if target.exists() or target.is_symlink():
        raise ValueError("Domain already exists. Use a distinct ID.")
    catalog_with([*discover(), data])
    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder) as staged:
        staged.write(json.dumps(data, ensure_ascii=False, sort_keys=True).encode())
        staged.flush()
        os.fsync(staged.fileno())
        os.link(staged.name, target)
    return dict(domain_id=name, sha256=canonical_json_sha256(data), rules=list(data["rules"]))


def catalog_with(packs):
    data = deepcopy(builtin_catalog())
    data["custom"] = {}
    local_ids = {key for pack in packs for key in pack["quantities"]}
    # A general heading is not a reserved quantity ID. A laboratory can define
    # e.g. its own "length" with a controlled default and retain it on replay.
    for key in local_ids:
        data["general_terms"].pop(key, None)
    data["general_aliases"] = {
        alias: key for alias, key in data["general_aliases"].items() if key not in local_ids
    }
    reserved = local_ids & _NEW_QUANTITIES
    if reserved:
        for rule in data["rules"].values():
            for field in ("x_options", "y_options"):
                if field in rule:
                    rule[field] = [q for q in rule[field] if q not in reserved]
        for key in reserved:
            del data["axes"][key]
    data["quantities"] = {
        alias: key
        for alias, key in data["quantities"].items()
        if key not in reserved and alias not in local_ids
    }
    for package in packs:
        if "compressive_curve" in package["rules"]:
            data["rule_aliases"].pop("compressive_curve", None)
        name = package["domain_id"]
        if (
            name in data["domains"]
            or data["rules"].keys() & package["rules"].keys()
            or data["axes"].keys() & package["quantities"].keys()
        ):
            raise ValueError(f"Domain {name} overlaps another pack.")
        data["domains"][name] = list(package["rules"])
        data["custom"][name] = package
        data["rules"].update(package["rules"])
        data["definitions"].update(package["quantities"])
        register_quantities(data, package["quantities"])
        for key, q in package["quantities"].items():
            data["axis_titles"][key] = q.get("aliases", [])
    return data


def checked(pool):
    if not isinstance(pool, dict):
        raise ValueError("Invalid domain pool.")
    for key, pack in pool.items():
        if canonical_json_sha256(pack) != key or normalize(pack, existing=True) != pack:
            raise ValueError("Embedded domain digest or schema mismatch.")
    return list(pool.values())


@contextmanager
def using(doc, *, local=False):
    """The embedded copy wins. A pure replay never enumerates the user's directory."""
    pool = doc.get("domain_contracts", doc.get("paper", {}).get("embedded_domains", {}))
    packs = checked(pool)
    if local:
        known = {p["domain_id"] for p in packs}
        packs.extend(p for p in discover() if p["domain_id"] not in known)
    data = catalog_with(packs) if packs else catalog()
    token = active_catalog.set(data)
    try:
        yield data
    finally:
        active_catalog.reset(token)


def freeze(doc, fig):
    data = catalog()
    names = {v["rule_id"] for v in fig["spec"]["views"]}
    quantities = {s["quantity"] for s in fig["spec"]["scales"]}
    for package in data.get("custom", {}).values():
        if not (names & package["rules"].keys() or quantities & package["quantities"].keys()):
            continue
        digest = canonical_json_sha256(package)
        paper = doc.setdefault("paper", dict(samples={}, units={}))
        pool = paper.setdefault("embedded_domains", {})
        pool.setdefault(digest, deepcopy(package))
        fig.setdefault("domain_contracts", {})[digest] = pool[digest]


def restore(doc):
    pool = doc.get("paper", {}).get("embedded_domains", {})
    if pool:
        catalog_with(checked(pool))
    for fig in doc["figures"]:
        if "domain_contracts" in fig:
            refs = fig["domain_contracts"]
            if (
                not isinstance(refs, list)
                or not refs
                or any(not isinstance(key, str) or key not in pool for key in refs)
                or sorted(set(refs)) != refs
            ):
                raise ValueError("Missing embedded domain reference.")
            fig["domain_contracts"] = {key: pool[key] for key in refs}
        names = {v["rule_id"] for v in fig["spec"]["views"]} - {"geometry", "media", "media_view"}
        known = set(builtin_catalog()["rules"])
        for package in fig.get("domain_contracts", {}).values():
            known.update(package["rules"])
        frozen = set(fig.get("domain_contracts", {}))
        used = {s.get("quantity") for s in fig["spec"]["scales"]}
        if any(
            (used & pack["quantities"].keys() or names & pack["rules"].keys()) and k not in frozen
            for k, pack in pool.items()
        ):
            raise ValueError("Missing domain dependency.")
        if not names <= known:
            raise ValueError("Missing embedded measurement rule.")


def scoped(argument, *, local=False):
    """Make the whole operation, including planning and validation, see one catalog."""

    def decorate(operation):
        argspec = signature(operation)

        @wraps(operation)
        def wrapped(*args, **kwargs):
            if active_catalog.get() is not None:
                return operation(*args, **kwargs)
            doc = argspec.bind(*args, **kwargs).arguments[argument]
            with using(doc, local=local):
                return operation(*args, **kwargs)

        return wrapped

    return decorate
