"""Editable native marks for two independently witnessed sets of measurements."""
from collections import defaultdict
from copy import deepcopy
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any

from sciplot_core.policy.current_categorical_geometry import summary_bar_fill, summary_bar_width
from sciplot_core.plot_document import seal_document
from sciplot_core.plot_document.measured_comparison import EVIDENCE, RULE, SIDES, descriptor
from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges
from sciplot_core.plot_ir.figure_document import create_figure_document, figure_spec
from sciplot_core.plot_ir.managed import validate_managed
from sciplot_core.studio_render.models import DEFAULT_PALETTE
from sciplot_core.task_semantic_axes import axis_spec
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
            RevisionToken.of(doc).to_payload() != evidence[side + "_revision"] for side,doc in docs.items()):
        raise EngineError("comparison_witness_mismatch", "Select these exact comparable measured revisions.")
    kind, pairs, axes = evidence["kind"], evidence["pairs"], evidence["axes"]
    spec = deepcopy(figure_spec(reference_document))
    view, = spec["views"]
    view["layers"] = []
    view.pop("display_stack", None)
    spec["annotations"] = []
    from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
    spec["domain_semantics"] = CURRENT_VIEW_V2
    spec["guides"] = []
    if kind != "scalar":
        spec["guides"] = [{"id":"guide:legend","type":"legend","scope":"view","view_id":view["id"],
                           "layer_ids":[],"order":[],"labels":{},"visible":True,
                           "location":"inside-best","columns":1,"style":{}}]
    datasets, slots, declarations = {}, {}, {}
    bounds: defaultdict[str, list[float]] = defaultdict(list)
    samples = list(dict.fromkeys(p["sample"] for p in pairs)) if kind=="dma" else []
    if kind == "dma" and len(samples) > 4:
        spec["layout"].update(width_mm=160, height_mm=100)
        spec["guides"][0]["columns"] = 2
    if kind == "grouped" and len(pairs) > 6:
        spec["layout"]["width_mm"] = max(155, 12 * len(pairs))
    groups = [([p for p in pairs if p["sample"]==sample],side,sample) for sample in samples for side in SIDES
              ] if kind=="dma" else ([(pairs,side,"") for side in SIDES] if kind=="grouped" else [(pairs,None,"")])
    for i,(rows,side,sample) in enumerate(groups):
        ds, lid = f"paired:{i}", f"layer:paired:{i}"
        label = "Observed − reference" if side is None else (sample+" "+side.capitalize()).strip()
        color = DEFAULT_PALETTE[i%len(DEFAULT_PALETTE)]
        marks: list[dict[str, object]]
        if kind=="dma":
            values = {ax:[p[side][ax] for p in rows] for ax in ("x","y")}
            # Point marks show exact common observations, without interpolating gaps.
            marks = [{"id":f"point:{i}", "type":"point","style":{"marker_color":color}}]
        elif kind=="grouped":
            data = [p[side] for p in rows]
            values = {"x":[j+1+(-.2 if side=="reference" else .2) for j in range(len(rows))],
                      "y":[d["mean"] for d in data], "n":[d["n"] for d in data],
                      **{key:[d["mean"]+sign*d["sd"] if d["sd"] is not None else None for d in data]
                         for key,sign in (("y_low",-1),("y_high",1))}}
            marks = [{"id":f"bar:{i}","type":"bar","width_data":summary_bar_width(len(rows), 2),
                      "baseline":0., "style":{"fill_color":summary_bar_fill(color, 0, 1), "border_width_pt":0.0}},
                     {"id":f"error:{i}","type":"errorbar","style":{}}]
        else:
            values = {"x":[p["x"] for p in rows],"y":[p["y"] for p in rows],"z":[p["delta"] for p in rows]}
            grid = {ax+"_values":sorted(set(values[ax])) for ax in ("x","y")}
            if min(map(len,grid.values()))<2:
                raise EngineError("comparison_grid_incomplete","A native scalar comparison needs at least two shared positions on each axis.")
            span = max(abs(v) for v in values["z"]) or 1.
            marks = [{"id":"mark:scalar","type":"scalar_grid","style":{},"grid":grid,"color_range":[-span,span]}]
        cells = defaultdict(list)
        for p in rows:
            for role in SIDES:
                member=p[role]
                selected = [*member["observations"],*member["excluded"]] if kind=="grouped" else member["cells"].values()
                for cell in selected:
                    sources=docs[role]["scientific"]["data_sources"]
                    candidates=[(idx,s) for idx,s in enumerate(sources) if s["sha256"]==cell["sha256"] and
                                s["table_selection"]["sheet"]==cell["sheet"] and
                                s["table_selection"]["data_start_row"]<=cell["row_0"]<s["table_selection"]["data_end_row"]]
                    exact=[entry for entry in candidates if entry[1]["source_id"]==cell["source_id"]]
                    if len(exact or candidates)!=1:
                        raise EngineError("comparison_cell_source_ambiguous","Cannot bind a paired cell to exactly one sealed source.")
                    idx,src=(exact or candidates)[0]
                    sid=f"{role}:{idx}"
                    declarations[sid]={**deepcopy(src),"source_id":sid}
                    cells[sid].append(cell)
        provenance=[]
        for sid, observed in cells.items():
            src=declarations[sid]
            provenance.append({k:src[k] for k in ("source_id","sha256","table_selection")} |
                              {"rows":sorted({c["row_0"] for c in observed}),
                               "column_indices":{f"column:{c['column_0']}":c["column_0"] for c in observed}})
        columns={}
        for ax, seq in values.items():
            key="y" if ax in ("y_low","y_high") else ax
            coord=axes.get(key,{"quantity":"Replicate count","unit":""})
            columns[ax]={"values":seq,"label":label if ax=="z" else coord["quantity"],"unit":coord["unit"]}
            bounds[key].extend(v for v in seq if v is not None)
        datasets[ds]={"id":ds,"columns":columns,"provenance":{"sources":provenance,"transforms":[]}}
        slots[lid]={"series_id":lid,"sample":label,**{ax:{"source_id":ds,"column":ax} for ax in ("x","y")},
                    **{ax+"_unit":axes[ax]["unit"] for ax in ("x","y")}}
        view["layers"].append({"id":lid,"dataset_id":ds,"mappings":{k:k for k in values if k!="n"},
            "mapping_semantics":{ax:axes[ax]["quantity"] for ax in ("x","y")},"x_scale":"scale:x","y_scale":"scale:y",
            "z_order":i,"style":{},"role":"measurement","label":label,
            "legend":{"visible":kind!="scalar","label":label},"marks":marks})
    spec["scales"],view["axes"]=[],[]
    for ax,side in (("x","bottom"),("y","left")):
        coord=dict(axes[ax])
        if kind=="grouped" and ax=="x":
            coord.update(label="Sample / condition",minimum=.5,maximum=len(pairs)+.5)
        if kind=="grouped" and ax=="y":
            bounds[ax].append(0.)
        if kind=="scalar":
            lo,hi=scalar_grid_edges(grid[ax+"_values"])
            coord.update(minimum=lo,maximum=hi)
        scale,axis=axis_spec(ax,coord,side,coord["unit"],bounds[ax],{})
        if kind=="grouped" and ax=="x":
            axis.update(ticks=list(range(1,len(pairs)+1)),ticks_mode="fixed",
                        tick_labels=[" / ".join(filter(None,(p["sample"],p["condition"]))) for p in pairs])
        spec["scales"].append(scale)
        view["axes"].append(axis)
    template={"kind":"sciplot_figure_template","schema_version":2,"template_id":RULE,"figure_spec":spec}
    binding={"kind":"sciplot_binding","schema_version":1,"template_id":RULE,"data_sources":list(declarations.values()),
             "slots":slots,"transforms":[],"guards":{},"provenance":{RULE:descriptor(evidence)}}
    doc=create_figure_document(template,binding,plot_id=plot_id)
    prov=doc["scientific"]["provenance"]
    prov["managed"]["rule_id"]=RULE
    prov[EVIDENCE]=deepcopy(evidence)
    prov["datasets"]=datasets
    return validate_managed(seal_document(doc))
