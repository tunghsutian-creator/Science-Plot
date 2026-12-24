"""The previous accepted manifest is the checkpoint, including earlier partial rounds."""

import csv
from sciplot_core.plot_grammar.views import unique_bindings
from typing import NamedTuple
import io
from pathlib import Path
import re

from .contracts import validate_saved_units
from .snapshot import read_manifest
from .figure import token, change_kinds
from .samples import panel_entries


class Panel(NamedTuple):
    """Read-only view of one selected figure at a known project generation."""

    figure: dict
    project_id: str
    generation: str
    tables: dict

    @classmethod
    def capture(cls, doc, gen, figure):
        validate_saved_units(figure)
        return cls(figure, doc["project_id"], gen, doc.get("paper", {}).get("tables", {}))

    def identity(self):
        return dict(
            token=token(self.figure),
            project_id=self.project_id,
            name=self.figure["name"],
        )


def location(fig, index):
    label = re.sub(r"[^a-zA-Z0-9_-]+", "-", fig["name"]).strip("-")[:48] or "panel"
    return f"{index:02d}", f"{index:02d}-{label}"


def inventory(doc):
    return {
        f["plot_id"]: dict(token=token(f), folder=folder, stem=stem)
        for i, f in enumerate(doc["figures"], 1)
        for folder, stem in [location(f, i)]
    }


def compare(doc, current, since, digest):
    if not since or not digest:
        raise ValueError(
            "Supply --since DIRECTORY and its saved --baseline-sha256, or make a full delivery."
        )
    root = Path(since).expanduser()
    base, _ = read_manifest(root, digest)
    previous = base.get("inventory")
    if base.get("format") == "sciplot-paper-1":
        old = {p["token"]["plot_id"]: p["token"] for p in base["panels"]}
        if old.keys() != current.keys():
            raise ValueError("An earlier format baseline must contain every panel.")
        previous = {pid: {**current[pid], "token": tok} for pid, tok in old.items()}
    elif base.get("format") != "sciplot-paper-2":
        raise ValueError("Unknown baseline format.")
    if (
        base.get("project_id") != doc["project_id"]
        or not previous
        or not previous.keys() <= current.keys()
    ):
        raise ValueError("Use a full or cumulative delivery from this project.")
    changes = {}
    for pid, item in current.items():
        old = previous.get(pid)
        if old and (old["folder"], old["stem"]) != (item["folder"], item["stem"]):
            raise ValueError("Panel identity changed. Make a full delivery.")
        if kinds := change_kinds(old and old["token"], item["token"]):
            changes[pid] = kinds
    if not changes:
        raise ValueError("No changes since this delivery.")
    return changes


def replacements(receipt):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(["panel", "plot_id", "pdf", "change", "baseline_sha256"])
    for p in receipt["panels"]:
        pid = p["token"]["plot_id"]
        writer.writerow(
            [
                p["folder"],
                pid,
                p["stem"] + ".pdf",
                ",".join(receipt["changes"][pid]),
                receipt["baseline_sha256"],
            ]
        )
    return out.getvalue().encode("utf-8-sig")


def _text(value):
    # Protect spreadsheet readers. Exact unescaped strings remain in the JSON.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def table(fig):
    """Rows are prepared observations, including data hidden by sparse markers."""
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    common = ("x", "y", "y_low", "y_high", "z")
    extra = sorted({k for ds in fig["datasets"].values() for k in ds["columns"]} - set(common))
    roles = (*common, *extra)
    writer.writerow(
        [
            "dataset",
            "sample_id",
            "identity_basis",
            "condition",
            "table",
            "display",
            "row",
            "x_quantity",
            "y_quantity",
            "z_quantity",
            "x_unit",
            "y_unit",
            "z_unit",
            *(k + "_unit" for k in extra),
            *roles,
        ]
    )
    groups = {}
    for entry in panel_entries(fig):
        groups.setdefault(entry["dataset_id"], []).append(entry)
    for layer, _ in unique_bindings(fig):
        if layer["role"] == "media":
            continue
        key = layer["dataset_id"]
        cols = fig["datasets"][key]["columns"]
        ids = groups[key]
        for i, x in enumerate(cols["x"]["values"]):
            position = cols["y"]["values"][i] if "z" in cols else x
            item = ids[int(position) - 1 if len(ids) > 1 else 0]
            writer.writerow(
                [
                    key,
                    _text(item["sample_id"]),
                    item["match"],
                    _text(item["condition"] or ""),
                    _text(item.get("link", {}).get("table", "")),
                    _text(item["display"]),
                    i + 1,
                    _text(layer["mapping_semantics"]["x"]),
                    _text(layer["mapping_semantics"]["y"]),
                    _text(item["quantity"]) if "z" in cols else "",
                    *(_text(cols[k]["unit"]) if k in cols else "" for k in ("x", "y", "z", *extra)),
                    *(cols[k]["values"][i] if k in cols else "" for k in roles),
                ]
            )
    return out.getvalue().encode("utf-8-sig")
