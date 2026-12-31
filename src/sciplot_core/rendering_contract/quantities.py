"""Declarative quantity names and unit typography shared by axes and scalar scales."""

from contextvars import ContextVar
from functools import lru_cache
import json
from pathlib import Path
import re


active_catalog = ContextVar("sciplot_catalog", default=None)


def catalog():
    return active_catalog.get() or builtin_catalog()


@lru_cache(maxsize=1)
def builtin_catalog():

    data = json.loads(Path(__file__).with_name("rules.json").read_bytes())
    ontology = json.loads(Path(__file__).with_name("ontology.json").read_bytes())
    dimensions = ontology["dimensions"]
    data.update(
        dimensions=dimensions,
        definitions=ontology["quantities"],
        quantities=ontology["aliases"],
        general_terms=ontology["general_terms"],
        general_aliases={
            alias: key
            for key, term in ontology["general_terms"].items()
            for alias in term.get("aliases", ())
        },
        unit_labels=ontology["unit_labels"],
        axis_titles=ontology["axis_titles"],
        units={u: dim["aliases"].get(u, []) for dim in dimensions.values() for u in dim["units"]},
        axes={},
        label_runs={},
    )
    register_quantities(data, data["definitions"])
    data.update(domains={}, rules={})
    for path in sorted(Path(__file__).with_name("domains").glob("*.json")):
        pack = json.loads(path.read_bytes())
        if path.stem != pack["domain_id"] or data["rules"].keys() & pack["rules"].keys():
            raise ValueError("Invalid built-in domain.")
        data["domains"][path.stem] = list(pack["rules"])
        data["rules"].update(pack["rules"])
    data["multi_view"] = dict(
        marks="views",
        keywords="stack_bars composition_100 ribbons segment_labels 堆叠柱 丝带 组分 vertical orientation 原位 伴随 Ashby star hexagon literature point_labels label_offsets iso_line 引线 文献 stick reference_tracks peak_callout coupled_x Arrhenius scattering photon affine waterfall contour decorations bracket region rule annotation 瀑布 等高线 显著性 polygon segment group_id coordinate ternary polar radar scalar_grid heatmap media_view shared_legend 多边形 线段 三元 极坐标 雷达 热图 媒体 共享图例",
        description="One managed FigureSpec v4. Declare a measurement rule, primitive layers, or a media asset per view.",
        bindings="Use source or a verified paper.tables ID in table. For statistics bind replicates once with Sample, optional Condition and Specimen, and Value. Supply a separate summary only if needed.",
        views="Each has id, rule_id and bindings or layers with binding_id. Cartesian axes share x/y_label, x/y_scale, x/y_direction, x/y_unit_unreported, limits and ticks with single figures. A zoom reuses its parent using zoom.view/x/y.",
        stack_bars="Categorical bars. Set enabled, optional ribbons and composition_100 booleans, segment_labels auto or none. Use one binding per component (same x, one y each). y=[columns] is only for a top-level wide source without views. Or use series or records with Component and optional components order. Supply external absolute total low/high on the final series. Percentages must already sum to 99.85–100.15% per category.",
        orientation="Set vertical on a Cartesian curve to plot independent x on paper y, response y and low/high on paper x. Configure axes.x.direction on paper. Share y and align with an operando heatmap.",
        coupled_x="Top x only. Use transform arrhenius_celsius, arrhenius_kelvin (1000/T or 1/T), scattering_d_spacing, photon_energy_ev, wavenumber_wavelength_um or affine (scale, offset, label). Optional ticks in top units. Use two stacked views sharing the x axis (stack.share='x') instead of dual y-axes.",
        waterfall="View with two or more lines. offset_fraction, labels inside_baseline (default)/inline/right, reverse. Offset DSC requires raw_y for export.",
        contour="Geometry mark. Bind x,y,z or a,b,c,z and triangles, supply levels, color_range and z_label. Per-view colorbar.",
        reference_tracks="Card binding IDs or {source,x,y,label} on a spectrum. series_role=reference excludes card data from measured samples. Use stick marks with base=0.",
        point_labels="Bind text on point layers or set point_labels={mode:auto|leader,font_size_pt:6}. Adjust label_offsets by zero-based row [right,up] mm. Use star or hexagon, series_role=literature and optional reference column for benchmarks outside sample n.",
        iso_line="Cartesian decoration. Supply through [x,y] and slope (log-log power), or p1 and p2. Optional text and text_position in [0,1].",
        peak_callout="Decoration with id, x, text, target_layer or display y, guide tick/drop_dashed/arrow, optional offset_mm [right,up].",
        decorations="View array of bracket, region, rule or annotation. For derived brackets give inputs as binding IDs, method and params. Confirm changes via prepared.derived.",
        placement="cell row/column or inset parent_view with size_mm and anchor, box_mm or box. Margins are left, top, right, bottom.",
        statistics="summary: sample_id, mean, sd, n. replicates: sample_id, specimen_id, value. Declare quantity and unit. Projection toggles bar, errorbar, points, box.",
        sharing=["share_scales", "shared_legend", "samples", "color_scale_id"],
        alignment="share_scales entries use axis x/y, views and optional align=true to lock plot edges. A heatmap cell has its own colorbar. Use shared_legend.anchor_view with location or shared_legend.cell with a free row and column.",
        geometry="For layers use a source binding and put x/y only in layer.mappings. Use marks=[{type:point,style:{marker:circle,marker_color:#333333}}]. Set x_scale/y_scale, x_label/y_label and limits on the view. Map polygon x/y plus optional group_id/ring_id/order, segment x0/y0/x1/y1 and arrow none/start/end/both, or line, point, text. Supply derived.inputs, method and params for computed tables.",
        coordinate="coordinate.kind ternary uses a,b,c and labels. Polar uses theta,r, unit deg/rad and radius. Radar uses spoke,value and ordered axes. Use the same coordinate.scale_id to link compatible component scales. Projected x/y are private.",
        media="kind=media_view references asset_id in assets. Freeze PNG/JPEG/single-page TIFF or closed static SVG from source. Give provenance, optional sha256, width_mm or height_mm on view. Scale bars require calibration with unit, units_per_pixel and evidence. Check effective_dpi and warnings.",
        composition=["grid", "stack", "axis_break"],
    )
    return data


def register_quantities(data, definitions):
    for key, item in definitions.items():
        if item["unit"] not in data["dimensions"][item["dimension"]]["units"]:
            raise ValueError(f"Invalid default unit for {key}.")
        data["axes"][key] = [item[k] for k in ("label", "unit", "scale", "direction")]
        if item.get("label_runs"):
            data["label_runs"][key] = item["label_runs"]


def allowed_units(key, *, general=False):
    data = catalog()
    if general and (term := data["general_terms"].get(key)):
        if term.get("any_unit"):
            return list(data["units"])
        if "dimensions" in term:
            return [
                unit
                for dimension in term["dimensions"]
                for unit in data["dimensions"][dimension]["units"]
            ] + term.get("extra_units", [])
    definition = data["definitions"][key]
    return definition.get("units", data["dimensions"][definition["dimension"]]["units"])


_EXO = re.compile(r"\bExo\s*(up\b|down\b|↑|↓|←|→)", re.I)


def exo_direction(text):
    if match := _EXO.search(text):
        return {"↑": "up", "↓": "down"}.get(match[1], match[1].lower())
    return None


def header(value):
    """Split only a unit suffix. Attached unknown arguments belong to the title."""
    if "exo" in value.lower() and _EXO.search(value):
        value = re.sub(r"[\s,;]+([\]\)])", r"\1", _EXO.sub("", value)).strip(" ,;")
    title, sep, unit = value.rpartition(" in ")
    if sep and title.strip() and unit in _axis_units():
        return title.strip(), unit
    match = re.fullmatch(r"(.+)(?:\(([^()]*)\)|\[([^\[\]]*)\])", value)
    if match:
        prefix, token, bracket = match.groups()
        if bracket is not None:
            return prefix.strip(), bracket
        last = prefix[-1]
        if (
            placeholder(token)
            or canonical_unit(token) in catalog()["units"]
            or not (last.isalnum() or last in "_'′″‘’“”")
        ):
            return prefix.strip(), token
        return value, None
    # Test the whole suffix so ω/rad/s keeps rad/s intact. An explicit
    # separator can follow a ratio title (A/B / kPa). Bare units and ratios
    # such as rad/s, σ/σ₀ and dW/dlog M must not turn into measurements.
    if "/" in value and canonical_unit(value) not in _axis_units():
        title, _, unit = value.partition(" / " if " / " in value else "/")
        if " / " in value and title.strip() and unit.strip():
            return title.strip(), canonical_unit(unit)
        if title.strip() and (placeholder(unit) or canonical_unit(unit) in _axis_units()):
            return title.strip(), unit.strip()
    return value, None


@lru_cache(maxsize=1)
def _axis_units():
    return frozenset(catalog()["units"]) - {""}


def canonical_unit(unit):
    unit = str(unit).strip()
    for name, aliases in catalog()["units"].items():
        if unit in aliases:
            return name
    return unit


def unit_suffix(unit):
    printed = catalog()["unit_labels"].get(unit, unit)
    return f" ({printed})" if printed else ""


_PLACEHOLDER = re.compile(
    r"^(?:(?:(?:source|raw)[\s_-]+)?units?|unreported|unknown|unspecified|not reported|not specified|tbd|"
    r"未(?:报|报告|知|注明|标注)|待(?:定|确认)|\?+)$",
    re.I,
)


def placeholder(value):
    return bool(value and _PLACEHOLDER.fullmatch(str(value).strip()))


def quantity_title(label, unit):
    """Strip only an inline unit that matches the bound canonical unit."""
    title, given = header(label)
    return title if given is not None and canonical_unit(given) == unit else label


def normalize_label(label, *, unit=None):
    """A bound unit may be in the source header as well as a separate field."""
    if unit is not None:
        unit = canonical_unit(unit)
        return quantity_title(label, unit) + unit_suffix(unit)
    title, given = header(label)
    # Preserve the author's deliberate slash typography on editable axes.
    if given is not None and label.endswith((")", "]")) and not exo_direction(label):
        known = canonical_unit(given)
        if known in catalog()["units"]:
            return title + unit_suffix(known)
    return label
