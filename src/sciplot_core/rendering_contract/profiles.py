"""Read a named profile once, freeze its physical contract, then replay offline."""

from functools import lru_cache
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator
from sciplot_core.foundation.strict_json import decode_json
from .projection import tint
from .registry import CUSTOM_ID, CUSTOM_IDS, HOUSE_ID, PRESETS, content_hash, load_contract, unified
from .schema import rendering_contract_schema

BUILTINS = {"default": HOUSE_ID, **{cid.split("-")[1]: cid for cid in PRESETS}}
NAME = re.compile(r"[\w-]{1,64}")
BOOL = {"type": "boolean"}
WIDTH = {"type": "number", "exclusiveMinimum": 0}
FIELDS = {
    "extends": {"enum": list(BUILTINS)},
    "palette.colors": {
        "type": "array",
        "minItems": 1,
        "uniqueItems": True,
        "items": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"},
    },
    "axis.frame_sides": {
        "type": "object",
        "properties": dict.fromkeys(("bottom", "left", "top", "right"), BOOL),
        "additionalProperties": False,
        "minProperties": 1,
    },
    "axis.auto_mirror": BOOL,
    "axis.outer_ticks": BOOL,
    "axis.minor_ticks_visible": BOOL,
    "line.width_pt": WIDTH,
    "axis.line_width_pt": WIDTH,
    "font.family": {"type": "string", "pattern": r"\S"},
}


def directory():
    return Path.home() / ".sciplot/styles"


def available(active):
    local = sorted(
        p.stem
        for p in directory().glob("*.json")
        if NAME.fullmatch(p.stem) and p.is_file() and p.stem != "sciplot"
    )
    return list(dict.fromkeys([*BUILTINS, *local, active]))


def freeze(name):
    if not NAME.fullmatch(name) or name in BUILTINS or name == "sciplot":
        raise ValueError("Choose a named style in ~/.sciplot/styles.")
    profile = decode_json((directory() / (name + ".json")).read_bytes())
    schema = dict(
        type="object", properties=FIELDS, additionalProperties=False, required=["extends"]
    )
    problem = next(Draft202012Validator(schema).iter_errors(profile), None)
    if problem:
        raise ValueError(f"Invalid style {name} at {problem.json_path}: {problem.message}")
    data = load_contract(BUILTINS[profile.pop("extends")])
    props = data["properties"]
    if "axis.frame_sides" in profile:
        profile["axis.frame_sides"] = props["axis.frame_sides"] | profile["axis.frame_sides"]
    if "axis.line_width_pt" in profile:
        for k in ("major", "minor"):
            profile[f"axis.{k}_tick_width_pt"] = profile["axis.line_width_pt"]
    return freeze_properties(data, name, profile)


def freeze_properties(data, name, profile):
    data["contract_id"] = CUSTOM_ID if unified(data) else "sciplot-custom-v4"
    props = data["properties"]
    profile["palette.id"] = name
    colors = profile.get("palette.colors", props["palette.colors"])
    for family in ("bar", "box"):
        for part, amount in (("fill", 0.67), ("border", 0.32)):
            profile[f"{family}.{part}_colors"] = {
                color: tint(color, amount).upper() for color in colors
            }
    props.update(profile)
    data["content_hash"] = content_hash(data)
    Draft202012Validator(rendering_contract_schema()).validate(data)
    return dict(contract_id=data["contract_id"], content_hash=data["content_hash"], snapshot=data)


@lru_cache(maxsize=24)
def embedded(data, digest):
    snap = json.loads(data)
    Draft202012Validator(rendering_contract_schema()).validate(snap)
    if (
        snap["contract_id"] not in CUSTOM_IDS
        or content_hash(snap) != digest
        or snap["content_hash"] != digest
    ):
        raise ValueError("The archived style does not match its digest.")
    return snap
