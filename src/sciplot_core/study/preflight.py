"""Read-only checks for the submission inspector and its verified proof."""

from sciplot_core.plot_grammar.views import unique_bindings
from hashlib import sha256
from pathlib import Path

from sciplot_core.current.snapshot import read_manifest
from .state import read
from .sections import excluded, manuscript


CHANNELS = {"line": ("line_color",), "point": ("marker", "marker_color"), "bar": ("fill_color",)}


def conflicts(doc, palette):
    # Only compare marks that encode the sample, within the same role and condition.
    seen = {}
    for fig in doc["figures"]:
        layers = unique_bindings(fig)
        single = len({s.get("link", {}).get("condition") for s in fig["sources"]}) == 1
        for layer, src in layers:
            sid = src.get("sample_id")
            link = src.get("link", {})
            if sid not in palette or palette[sid].get("role") == "reference":
                continue
            if "local_color" in layer:
                continue
            if link.get("legend_mode") == "overview" or link.get("connect") or "component" in link:
                continue
            role = (
                src.get("series_role", "data"),
                layer["role"],
                link.get("role"),
                link.get("legend_mode"),
                link.get("form"),
            )
            for mark in layer["marks"]:
                kind = mark["type"]
                for field in CHANNELS.get(kind, ()):
                    value = mark["style"].get(field)
                    if value:
                        encoding = (kind, kind == "bar" and single)
                        key = (
                            sid,
                            link.get(
                                "condition", src.get("condition", layer.get("condition_name"))
                            ),
                            role,
                            encoding,
                            field,
                        )
                        if "specimen_tint" in layer and field.endswith("_color"):
                            from sciplot_core.rendering_contract.projection import tint

                            base = fig["sample_contract"][sid]["color"]
                            if value.lower() == tint(base, layer["specimen_tint"]):
                                value = base
                        seen.setdefault(key, {}).setdefault(value.lower(), set()).add(fig["name"])
    issues = []
    for (sid, condition, *_, field), values in seen.items():
        names = set.union(*values.values())
        if len(values) > 1 and len(names) > 1:
            issues.append(
                dict(sample_id=sid, condition=condition, field=field, panels=sorted(names))
            )
    return issues


def delivery(study, state, generation):
    record = state.get("delivery")
    if (
        not record
        or record["generation"] != generation
        or record.get("excluded_rebuttal", []) != excluded(state.get("grid", []))
    ):
        return {}
    root = Path(record["delivery"])
    if root.parent != study.root or root.name == ".." or root.is_symlink():
        return {}
    for name in ("manifest.json", "proof.pdf"):
        path = root / name
        if path.is_symlink() or not path.is_file():
            return {}
    return dict(record, delivery=str(root))


def proof(study):
    with study.locked():
        record = delivery(study, read(study.state), study.document()[1])
        if not record:
            raise ValueError("请先生成当前版本的交付包。")
        root = Path(record["delivery"])
        manifest, _ = read_manifest(root, record["manifest_sha256"])
        raw = (root / "proof.pdf").read_bytes()
        if sha256(raw).hexdigest() != manifest["files"]["proof.pdf"]:
            raise ValueError("校样 PDF 与交付清单不一致。")
        return raw


def contract_errors(doc, gen, drift, grid=()):
    errors = []
    if gen and not any(d["code"] == "statistics_pending" for d in drift):
        try:
            from .exports import proof_panels

            proof_panels(manuscript(doc, grid), gen)
        except ValueError as exc:
            errors.append(str(exc))
    return errors


def inspect(doc, result, errors):
    from sciplot_core.current.color_review import preflight_colors

    ctx = result["context"]
    names = result["lineage"]["panels"]
    notes = sum(bool(ctx["panel_notes"].get(n)) for n in names)
    pins = sum(len(ctx["panel_pins"].get(n, ())) for n in names)
    return dict(
        upstream=dict(drift=len(result["drift"]), untracked=len(result["untracked_files"])),
        contract=errors,
        color_review=preflight_colors(doc) if not errors else {},
        styles=conflicts(doc, result["samples"]),
        annotations=dict(notes=notes, pins=pins),
        review=dict(pending=len(result["reviews"]), current=bool(result["delivery"])),
    )
