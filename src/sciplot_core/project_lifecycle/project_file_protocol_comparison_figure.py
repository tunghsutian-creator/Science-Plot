"""Bind paired measurements to their exact source cells and project revisions."""
from collections import defaultdict
from copy import deepcopy
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any

from sciplot_core.plot_engine.comparison_figure import comparison_figure
from sciplot_core.plot_document import seal_document
from sciplot_core.plot_document.measured_comparison import EVIDENCE, RULE, SIDES, descriptor
from sciplot_core.plot_ir.figure_document import create_figure_document, figure_spec
from sciplot_core.plot_ir.managed import validate_managed
from .contracts import RevisionToken
from .errors import EngineError

if TYPE_CHECKING:
    from sciplot_core.panel_assembly.archive_selection import PanelWitness


def measured_member(evidence: dict[str, Any], reference: "PanelWitness", observed: "PanelWitness") -> Callable[[str], dict[str, object]]:
    """Bind the two selected documents once; the group owner supplies the final plot identity."""
    return partial(comparison_document, evidence=evidence, reference_document=reference.envelope["document"],
                   observed_document=observed.envelope["document"])


def comparison_document(plot_id: str, evidence: dict[str, Any], reference_document: dict[str, Any],
                        observed_document: dict[str, Any]) -> dict[str, Any]:
    """Produce science in memory. The enclosing reviewed group owns its sole archive save."""
    docs = dict(zip(SIDES, (reference_document, observed_document), strict=True))
    if evidence.get("status") != "comparable" or any(
            RevisionToken.of(doc).to_payload() != evidence[side + "_revision"] for side, doc in docs.items()):
        raise EngineError("comparison_witness_mismatch", "Select these exact comparable measured revisions.")
    kind, pairs, axes = evidence["kind"], evidence["pairs"], evidence["axes"]
    datasets, slots = {}, {}
    declarations: dict[str, Any] = {}
    groups = _measurement_groups(kind, pairs)
    for i, (rows, side, sample) in enumerate(groups):
        ds, lid = f"paired:{i}", f"layer:paired:{i}"
        label = "Observed − reference" if side is None else f"{sample} {side.capitalize()}".strip()
        values = _paired_values(kind, rows, side)
        provenance = _sources(rows, kind, docs, declarations)
        columns = {}
        for ax, seq in values.items():
            key = "y" if ax in ("y_low", "y_high") else ax
            coord = axes.get(key, {"quantity": "Replicate count", "unit": ""})
            columns[ax] = {"values": seq, "label": label if ax == "z" else coord["quantity"], "unit": coord["unit"]}
        datasets[ds] = {"id": ds, "columns": columns, "provenance": {"sources": provenance, "transforms": []}}
        slots[lid] = {"series_id": lid, "sample": label, **{ax: {"source_id": ds, "column": ax} for ax in ("x", "y")},
                      **{ax + "_unit": axes[ax]["unit"] for ax in ("x", "y")}}
    spec = comparison_figure(figure_spec(reference_document), evidence, datasets, slots)
    template = {"kind": "sciplot_figure_template", "schema_version": 2, "template_id": RULE, "figure_spec": spec}
    binding = {"kind": "sciplot_binding", "schema_version": 1, "template_id": RULE,
               "data_sources": list(declarations.values()), "slots": slots, "transforms": [],
               "guards": {}, "provenance": {RULE: descriptor(evidence)}}
    doc = create_figure_document(template, binding, plot_id=plot_id)
    prov = doc["scientific"]["provenance"]
    prov["managed"]["rule_id"] = RULE
    prov[EVIDENCE] = deepcopy(evidence)
    prov["datasets"] = datasets
    return validate_managed(seal_document(doc))


def _measurement_groups(kind: str, pairs: list[dict[str, Any]]) -> list[tuple[list[dict[str, Any]], str | None, str]]:
    if kind == "dma":
        samples: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
        for pair in pairs:
            samples[pair["sample"]].append(pair)
        return [(rows, side, sample) for sample, rows in samples.items() for side in SIDES]
    if kind == "grouped":
        return [(pairs, side, "") for side in SIDES]
    return [(pairs, None, "")]


def _paired_values(kind: str, rows: list[dict[str, Any]], side: str | None) -> dict[str, Any]:
    if side is None:
        return {"x": [p["x"] for p in rows], "y": [p["y"] for p in rows], "z": [p["delta"] for p in rows]}
    data = [p[side] for p in rows]
    if kind == "dma":
        return {axis: [d[axis] for d in data] for axis in ("x", "y")}
    # These positions are part of the sealed paired dataset, independent of bar width.
    offset = -.2 if side == "reference" else .2
    return {"x": [j + 1 + offset for j in range(len(rows))],
            "y": [d["mean"] for d in data], "n": [d["n"] for d in data],
            **{key: [d["mean"] + sign*d["sd"] if d["sd"] is not None else None for d in data]
               for key, sign in (("y_low", -1), ("y_high", 1))}}


def _sources(rows: list[dict[str, Any]], kind: str, docs: dict[str, Any],
             declarations: dict[str, Any]) -> list[dict[str, Any]]:
    cells: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for pair in rows:
        for role in SIDES:
            member = pair[role]
            selected = [*member["observations"], *member["excluded"]] if kind == "grouped" else member["cells"].values()
            for cell in selected:
                sources = docs[role]["scientific"]["data_sources"]
                candidates = [(i, source) for i, source in enumerate(sources)
                              if source["sha256"] == cell["sha256"] and source["table_selection"]["sheet"] == cell["sheet"]
                              and source["table_selection"]["data_start_row"] <= cell["row_0"] < source["table_selection"]["data_end_row"]]
                chosen = [entry for entry in candidates if entry[1]["source_id"] == cell["source_id"]] or candidates
                if len(chosen) != 1:
                    raise EngineError("comparison_cell_source_ambiguous", "Cannot bind a paired cell to exactly one sealed source.")
                idx, src = chosen[0]
                sid = f"{role}:{idx}"
                if sid not in declarations:
                    declarations[sid] = {**deepcopy(src), "source_id": sid}
                cells[sid].append(cell)
    return [{**{k: declarations[sid][k] for k in ("source_id", "sha256", "table_selection")},
             "rows": sorted({c["row_0"] for c in observed}),
             "column_indices": {f"column:{c['column_0']}": c["column_0"] for c in observed}}
            for sid, observed in cells.items()]
