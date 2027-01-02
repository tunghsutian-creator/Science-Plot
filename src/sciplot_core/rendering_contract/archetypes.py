"""Compact drawing recipes. Share column roles between inspection and the visual catalog."""

from json import dumps
import re

NAMES = {
    "grouped_bars": (
        "grouped",
        "clustered bars",
        "分组柱",
        "簇状柱",
        "grouped boxes",
        "grouped points",
    ),
    "span_bar": ("energy level", "homo", "lumo", "span bar", "floating bar", "区间浮柱", "能级"),
    "dumbbell": ("paired dumbbell", "哑铃"),
    "lollipop": ("棒棒糖",),
    "raincloud": (
        "beeswarm",
        "rain cloud",
        "violin",
        "violin plot",
        "小提琴图",
        "云雨图",
        "蜜蜂群",
    ),
    "step_area_zoom": (
        "step",
        "area fill",
        "zoom",
        "inset zoom",
        "zoomed inset",
        "局部放大",
        "阶梯",
        "放大框",
    ),
    "bubble_4d": ("bubble", "气泡图"),
    "parametric_curves": ("parameter", "parametric", "参数曲线"),
    "tradeoff_cross": ("pareto", "tradeoff", "error cross", "权衡图"),
    "quiver_field": ("quiver", "vector field", "矢量场"),
    "ashby": ("ashby plot", "材料选择图"),
    "operando_vertical": ("operando", "原位谱图"),
    "stacked_ribbons": ("stacked bars", "ribbons", "堆叠柱"),
    "scatter_3d": ("3d scatter", "三维散点"),
    "waterfall_3d": ("3d waterfall", "三维瀑布"),
    "surface_3d": ("3d surface", "响应曲面"),
    "energy_pathway": ("reaction energy", "反应能垒", "能量路径"),
    "orientation_rose": ("rose_sector", "polar_bar", "取向玫瑰图"),
    "matrix_plot": ("matrix", "相关矩阵"),
    "joint_plot": ("joint", "联合分布图"),
    "facet_grid": ("facet", "facet_wrap", "分面图"),
    "mirror_plot": ("mirror", "butterfly", "镜像谱", "蝴蝶图"),
    "alluvial_flow": ("alluvial", "sankey", "桑基图", "冲积图"),
    "parallel_coordinates": ("parallel coordinates", "平行坐标图"),
}


def terms(text):
    """Tokenize names, headings and aliases consistently without stemming quantities."""
    forms = {
        "boxes": "box",
        "bars": "bar",
        "plots": "plot",
        "points": "point",
        "curves": "curve",
        "spectra": "spectrum",
        "sweeps": "sweep",
        "insets": "inset",
        "boxplots": "boxplot",
    }
    return {forms.get(word, word) for word in re.findall(r"[^\W_]+", text.casefold())}


def contains(text, query):
    translations = {
        "应力应变": "stress strain",
        "应力应变曲线": "stress strain",
        "拉伸曲线": "tensile curve",
        "拉伸强度": "tensile strength",
        "频率扫描": "frequency sweep",
    }
    words = terms(translations.get(query.strip(), query))
    return bool(words) and (words <= terms(text) or query.casefold().strip() in text)


def match(query):
    word = " ".join(query.casefold().split())
    for key, words in NAMES.items():
        if word == key or word in words:
            return key
    tokens = terms(word)
    return next(
        (key for key, words in NAMES.items() if any(tokens == terms(v) for v in (key, *words))),
        None,
    )


def table_example(name):
    """Return the column selectors and example headers without any presentation options."""
    if name in ("scatter_3d", "waterfall_3d", "surface_3d"):
        return dict(x=0, y=1, z=2), ["Time (s)", "Load (N)", "Voltage (V)"]
    if name == "energy_pathway":
        return dict(x=0, y=[2, 3], kind_column=1), ["Step", "StateKind", "A (eV)", "B (eV)"]
    if name == "orientation_rose":
        return dict(theta=0, r=1), ["Angle (°)", "Fraction (%)"]
    if name == "matrix_plot":
        return dict(row_var=0, col_var=1, value=2), ["Row", "Col", "Estimate"]
    if name == "alluvial_flow":
        return dict(source_node=0, target_node=1, value=2), ["source_node", "target_node", "value"]
    if name == "parallel_coordinates":
        axes = [
            dict(column=i, name=label, unit=unit, limits="auto")
            for i, (label, unit) in enumerate(
                [("Force", "N"), ("Time", "s"), ("Power", "W"), ("Mass", "g")], 1
            )
        ]
        return dict(sample_id=0, axes=axes), [
            "Sample",
            "Force (N)",
            "Time (s)",
            "Power (W)",
            "Mass (g)",
        ]
    return {}, []


def recipe(name):
    if name not in NAMES:
        raise ValueError("Select an archetype from the catalog overview.")
    path = "prepared/data.csv"
    cat = dict(rule_id="categorical", source=path, x=0)
    xy = dict(rule_id="ordinary_xy", source=path, x=0, y=1)
    selectors, columns = table_example(name)
    if selectors:
        spec = dict(rule_id=name, source=path, **selectors)
    if name == "grouped_bars":
        spec = dict(cat, marks="grouped_bars", y=[1, 2])
        columns = ["Sample", "Cold (MPa)", "Hot (MPa)"]
        switches = ["grouped_boxes", "grouped_points", "condition", "horizontal_bars"]
    elif name == "span_bar":
        spec = dict(cat, marks=name, low=1, high=2, endpoint_labels="auto")
        columns = ["Sample", "Low (eV)", "High (eV)"]
        switches = ["endpoint_labels", "orientation"]
    elif name == "dumbbell":
        spec = dict(cat, marks=name, before=1, after=2, arrow=True, delta_labels="auto")
        columns = ["Sample", "Before (V)", "After (V)"]
        switches = ["arrow", "delta_labels", "horizontal_bars"]
    elif name == "lollipop":
        spec = dict(cat, marks=name, y=1, base=0)
        columns = ["Sample", "Score"]
        switches = ["base", "horizontal_bars"]
    elif name == "raincloud":
        spec = dict(
            rule_id="raincloud_distribution",
            quantity="Force",
            unit="N",
            replicates=dict(source=path, sample_id=0, specimen_id=1, value=2),
            boxes=dict(A=dict(whisker_low=2, q1=3, median=4, q3=5, whisker_high=6)),
            density=dict(
                source="prepared/kde.csv",
                sample_id=0,
                value=1,
                density=2,
                derived=dict(inputs=["observations"], method="kde"),
            ),
        )
        columns = {
            "data.csv": ["Sample", "Specimen", "Force (N)"],
            "kde.csv": ["Sample", "Force (N)", "Density"],
        }
        switches = [
            "copy external five-number values into boxes keyed by sample ID, not column selectors",
            "fill_opacity",
            "half_box_beeswarm without density",
        ]
    elif name == "step_area_zoom":
        spec = dict(
            panel_size="150x85",
            bindings=dict(signal=dict(source=path, x=0, y=1)),
            views=[
                dict(
                    id="main",
                    rule_id="ordinary_xy",
                    bindings=["signal"],
                    marks="line",
                    interpolation="step-post",
                    area_fill=True,
                ),
                dict(
                    id="detail",
                    zoom=dict(view="main", x=[0.25, 2.25], y=[2, 4.5], callout="corners"),
                    placement=dict(parent_view="main", box=[0.68, 0.04, 0.29, 0.39]),
                ),
            ],
        )
        columns = ["Time (s)", "Output (V)"]
        switches = ["step-pre", "step-mid", "baseline", "callout"]
    elif name == "bubble_4d":
        spec = dict(xy, marks="point", color=2, size=3, field_palette="viridis")
        columns = ["X", "Y", "Color", "Size (nonnegative)"]
        switches = ["size_range_pt", "size_ticks", "color_range"]
    elif name == "parametric_curves":
        spec = dict(xy, marks="line", parameter=2, field_palette="plasma")
        columns = ["X", "Y", "Temperature (°C)"]
        switches = ["parameter", "color_by", "color_value"]
    elif name == "tradeoff_cross":
        spec = dict(xy, marks="point", x_low=2, x_high=3, y_low=4, y_high=5)
        columns = ["X", "Y", "X low", "X high", "Y low", "Y high"]
        switches = ["x_err", "y_err", "x_replicates", "y_replicates"]
    elif name == "quiver_field":
        spec = dict(
            xy,
            marks="quiver",
            panel_size="120x55",
            dx=2,
            dy=3,
            color=4,
            vector_key=dict(length=10, label="10 mm/s", location="top-right"),
        )
        columns = ["X", "Y", "dx", "dy", "Speed (mm/s)"]
        switches = ["x1", "y1", "vector_key", "field_palette"]
    elif name == "ashby":
        spec = dict(xy, marks="point", x_scale="log", y_scale="log")
        columns = ["Density (g/cm³)", "Modulus (GPa)"]
        switches = ["positive x and y", "point_labels"]
    elif name == "operando_vertical":
        spec = dict(xy, marks="line", orientation="vertical")
        columns = ["Time (s)", "Potential (V)"]
        switches = ["orientation", "y_direction"]
    elif name in ("scatter_3d", "waterfall_3d", "surface_3d"):
        switches = ["camera", "box_aspect"]
        if name == "scatter_3d":
            spec["wall_projections"] = dict(xy=True, xz=True, yz=True, drop_lines=True)
            switches.extend(["wall_projections", "line_3d", "bar_3d"])
        elif name == "waterfall_3d":
            spec.update(color_by="y", field_palette="viridis")
            switches.extend(["z_base", "fill_opacity", "one ordered x trace per y level"])
        else:
            spec["floor_contour"] = dict(enabled=True)
            switches.extend(["complete rectangular grid", "mesh_width_pt", "points"])
    elif name == "energy_pathway":
        spec["energy_labels"] = "auto"
        switches = ["state or ts", "barriers", "records"]
    elif name == "orientation_rose":
        spec["span_deg"] = 180
        switches = ["radial_scaling", "inner_radius", "clockwise", "width_deg"]
    elif name == "matrix_plot":
        spec["triangle"] = "split"
        switches = ["supply all cells", "diagonal", "size_value", "text", "field_palette"]
    elif name == "joint_plot":

        def margin(file, method, marks):
            return dict(
                source="prepared/" + file,
                x=0,
                y=1,
                marks=marks,
                derived=dict(inputs=["main"], method=method),
            )

        spec = dict(
            panel_size="90x85",
            joint_plot=dict(
                main=dict(source=path, x=0, y=1, marks="point"),
                top=margin("bins.csv", "histogram", "bar"),
                right=margin("density.csv", "kde", "line"),
            ),
        )
        columns = {
            "data.csv": ["Load (N)", "Time (s)"],
            "bins.csv": ["Load (N)", "Count"],
            "density.csv": ["Time (s)", "Density"],
        }
        switches = [
            "bind both prepared marginal tables",
            "line options include area_fill=true and interpolation",
            "marginal_ratio",
            "gap_mm",
        ]
    elif name == "facet_grid":
        spec = dict(
            xy,
            x=2,
            y=3,
            panel_size="150x112.5",
            marks="line",
            facet=dict(rows="Temperature", cols="Sample", strip="bar", context_traces=True),
        )
        columns = ["Sample", "Temperature (K)", "Time (s)", "Signal (V)"]
        switches = ["order", "wrap with by and ncol", "context_traces"]
    elif name == "mirror_plot":
        spec = dict(
            source=path,
            x=0,
            panel_size="120x85",
            mirror=dict(axis="y", top=dict(y=1), bottom=dict(y=2)),
        )
        columns = ["Shift (cm⁻¹)", "Observed (V)", "Reference (V)"]
        switches = ["positive magnitudes", "axis x with left and right for category bars"]
    elif name == "alluvial_flow":
        switches = [
            "positive flows on a 2–5 stage DAG",
            "stage_from and stage_to",
            "group",
            "node_labels",
            "allow_unbalanced_nodes",
        ]
    elif name == "parallel_coordinates":
        switches = [
            "4–12 axes with scale and direction",
            "highlight_samples",
            "color_by with field_palette",
        ]
    else:
        spec = dict(cat, y=[1, 2], stack_bars=dict(enabled=True, ribbons=True))
        columns = ["Sample", "Part A (%)", "Part B (%)"]
        switches = ["ribbons", "composition_100", "segment_labels"]

    def encode(v):
        return dumps(v, ensure_ascii=False, separators=(",", ":"))

    fields = []
    for k, v in spec.items():
        value = encode(v)
        if k == "joint_plot":
            value = (
                "{\n  "
                + ",\n  ".join(dumps(side) + ":" + encode(part) for side, part in v.items())
                + "}"
            )
        elif k == "axes":
            value = "[\n  " + ",\n  ".join(map(encode, v)) + "]"
        fields.append(dumps(k) + ":" + value)
    while len(fields) > 8:
        fields[:2] = [",".join(fields[:2])]
    rows = ['{"name":"Fig1a"', *(" " + v for v in fields)]
    template = ",\n".join(rows) + "\n}"
    result = dict(archetype=name, columns=columns, switches=switches, template=template)
    return result


def records_example(source, key, figure):
    """One reusable Study body for a long table with ordered sample or condition roles."""
    paper = dict(tables={key: dict(source, layout="records")})
    if "conditions" in figure:
        paper["conditions"] = figure["conditions"]
    return dict(kind="create", paper_config=paper, figures=[dict(figure, table=key)])


def authoring_example(query, *, path="prepared/a.csv"):
    """Exact requests for a binding choice. No new rules or archetypes."""
    query = " ".join(query.casefold().split())
    words = terms(query)
    if words in (
        {"error", "bar"},
        {"errorbar"},
        {"replicates"},
        {"误差棒"},
        {"boxplot"},
        {"box", "plot"},
        {"箱线图"},
    ):
        box = bool(words & {"box", "boxplot", "箱线图"})
        fig = dict(quantity="Strength", replicates=dict(source=path), projection=dict(points=True))
        if box:
            fig["projection"]["box"] = True
        else:
            fig.update(error_definition="SD")
        return dict(
            example=dict(kind="create", figures=[fig]),
            usage="Confirm independent specimens. "
            + (
                "Median and 1.5 IQR whiskers with observations."
                if box
                else "Mean ± sample SD and observations. Set error_definition=SEM for standard errors."
            ),
            csv="Sample,Specimen,Value (MPa)\nA,1,1\nA,2,2\nA,3,3\nB,1,3\nB,2,5\nB,3,7\n",
        )
    if query in ("single_values", "single values", "单值连线"):
        fig = dict(
            rule_id="cell_density",
            x=0,
            y=2,
            marks="point",
            connect=True,
            samples=["A", "B", "C", "D"],
            conditions=["Dry", "Wet"],
            y_scale="log",
        )
        return dict(
            example=records_example(dict(source=path), "obs", fig),
            csv="Sample,Condition,Cell density (cells cm⁻³)\n"
            "A,Dry,1000\nA,Wet,4000\nB,Dry,2000\nB,Wet,6000\n"
            "C,Dry,3000\nC,Wet,5000\nD,Dry,5000\nD,Wet,9000\n",
            usage="One value per cell. Confirm sample and condition order. Two condition lines, eight points, no statistics.",
        )
    elif query in ("connected_means", "connected means", "均值线"):
        fig = dict(
            quantity="Stress",
            replicates=dict(source=path),
            order=["A", "B", "C", "D"],
            marks="grouped_points",
            connect=True,
            color_by="condition",
            projection=dict(points=True, errorbar=True),
        )
        return dict(
            example=dict(
                kind="create", paper_config=dict(conditions=["Dry", "Wet"]), figures=[fig]
            ),
            csv="Sample,Condition,Specimen,Value (MPa)\n"
            + "".join(
                f"{s},{c},{n + 1},{(i + 3) * (j + 2) * 10 + n * 2}\n"
                for i, s in enumerate(fig["order"])
                for j, c in enumerate(("Dry", "Wet"))
                for n in range(5)
            ),
            usage="Two condition lines through eight means, sample SD, 40 unpaired observations, no bars. For connected bar tops set marks=grouped_bars.",
        )
    elif query in ("external_boxes", "external boxes", "外部极值须"):
        fig = dict(
            quantity="Stress",
            replicates=dict(source=path),
            marks="box",
            boxes=dict(A=dict(whisker_low=1, q1=2, median=3, q3=4, whisker_high=5)),
        )
        data = dict(csv="Sample,Value (MPa)\nA,1\nA,2\nA,3\nA,4\nA,5\n")
    elif query in ("whisker_definition", "minmax", "极值须"):
        fig = dict(
            quantity="Stress",
            replicates=dict(source=path),
            marks="box",
            whisker_definition="minmax",
        )
        data = dict(csv="Sample,Value (MPa)\nA,1\nA,2\nA,3\nA,4\nA,100\n")
    elif query in ("warning_display", "warning display", "警示显示"):
        layer = dict(binding_id="s", marks="point_line", warning_display="isolated")
        fig = dict(
            bindings=dict(s=dict(source=path, x=0, y=1, quality_flag="Status")),
            views=[dict(id="main", rule_id="ordinary_xy", layers=[layer])],
        )
        data = dict(csv="Time (s),Stress (MPa),Status\n1,1,ok\n2,4,WMa\n3,3,ok\n")
    elif query in ("color_scale_id", "shared color scale", "共享色阶"):
        return dict(
            view_example=dict(
                id="a",
                rule_id="heatmap",
                bindings=["a"],
                color_scale_id="u",
                color_range=[1, 4],
                colorbar_visible=False,
            ),
            usage="Use identical quantity, unit, palette and range across views. Set colorbar_visible=true on one.",
        )
    else:
        return None
    return dict(example=dict(kind="create", figures=[fig]), **data)


def rule_example(name):
    """Include a runnable Study example only when this rule is requested."""
    if name == "multi_view":
        panel = dict(
            name="Fig1",
            panel_size="90x78",
            bindings=dict(
                a=dict(source="prepared/a.csv", x=0, y=1, sample_id="A", specimen_id="1"),
                energy=dict(
                    quantity="Toughness", unit="MJ m⁻³", replicates=dict(source="prepared/work.csv")
                ),
            ),
            views=[
                dict(id="main", rule_id="tensile_curve", bindings=["a"]),
                dict(
                    id="work",
                    rule_id="categorical",
                    bindings=["energy"],
                    legend=False,
                    placement=dict(
                        parent_view="main",
                        anchor="bottom-right",
                        size_mm=[45, 33],
                        margins_mm=[13, 3, 2, 10],
                    ),
                ),
            ],
        )
        return dict(
            description="An independent inset binds its own measurements. Use zoom only for a window of the parent data. Confirm the statistic and specimen selection.",
            example=dict(figures=[panel]),
            files={
                "prepared/a.csv": "Strain (%),Tensile stress (MPa)\n0,0\n1,39\n2,44\n4,46\n5,48\n",
                "prepared/work.csv": "Sample,Specimen,Value (MJ m⁻³)\nA,1,2.1\nA,2,2.4\nB,1,3.8\nB,2,3.6\n",
            },
        )
    fig = dict(name="Fig1", rule_id=name)
    example = dict(figures=[fig])
    if name == "cell_density":
        info = authoring_example("single_values", path="prepared/data.csv")
        body = info["example"]
        body.pop("kind")
        return dict(description=info["usage"], csv=info["csv"], example=body)
    if name == "slope_map":
        fig.update(
            x=0,
            y=1,
            z=2,
            samples=["A", "B", "C", "D"],
            facet="horizontal",
            panel_size="180x55",
            limits=dict(x=[-2, 0]),
            color_range=[-0.5, 22],
        )
        body = records_example(dict(source="prepared/data.csv"), "obs", fig)
        return dict(
            description="One position per sample and row. Four horizontal profiles share a color range. Preserve negative values and the unmapped edge.",
            csv="Thickness position (mm),Sample,S (decades/mm)\n"
            + "".join(
                f"{x},{sample},{z + i}\n"
                for i, sample in enumerate(fig["samples"])
                for x, z in ((-1.7, -0.35), (-0.85, 5), (0, 18))
            ),
            example=dict(figures=body["figures"], paper_config=body["paper_config"]),
        )
    if name == "performance_radar":
        fig.update(table="obs", panel_size="120x55")
        example["paper"] = dict(
            samples={"A": {}, "B": {}},
            tables={"obs": dict(source="prepared/data.csv", layout="records")},
        )
    else:
        fig.update(source="prepared/data.csv", x=0, y=1)
    if name == "performance_radar":
        axes = [
            dict(name=key, unit=unit, scale_min=0, scale_max=outer, direction=direction)
            for key, unit, outer, direction in (
                ("Density", "g cm⁻³", 2, "lower_is_better"),
                ("Force", "N", 40, "higher_is_better"),
                ("Depth", "mm", 10, "higher_is_better"),
                ("Strength", "MPa", 80, "higher_is_better"),
                ("Specific impact strength", "kJ m⁻² cm³ g⁻¹", 70, "higher_is_better"),
            )
        ]
        example["paper"]["samples"]["B"].update(role="reference", group="Literature")
        fig.update(axes=axes)
        headers = ",".join(f"{a['name']} ({a['unit']})" for a in axes)
        csv = f"Sample,{headers}\nA,0.9,25,6,45,60\nB,1.2,,4,53,\n"
        description = "One row per Sample. Match each header, unit and scale. Put role and group in paper.samples, not groups[]. Leave missing cells blank. Only complete samples can close. Check nearby markers at print size."
    elif name == "heatmap":
        fig.update(z=2)
        csv = "Time (s),Pressure (MPa),Temperature (K)\n1,2,1\n2,2,2\n1,3,3\n2,3,4\n"
        description = "Use a measured x/y grid. For one spatial axis per sample see slope_map."
    elif name == "modulus_profile":
        fig.update(decorations=[dict(type="region", axis="x", range=[-2, -1.6], label="Edge")])
        csv = (
            "Thickness position (mm),Storage modulus (Pa)\n-2,1500\n-1,700\n0,800\n1,900\n2,1400\n"
        )
        description = "Use decorations for a region (alias span) or a rule. Neither adds a series to the legend."
    elif name == "categorical":
        fig.update(condition=1, y=2, low=3, high=4, marks="grouped_points")
        csv = "Sample,Condition,Strength (MPa),Low (MPa),High (MPa)\nA,Dry,4,3,6\nA,Wet,3,2,4\nB,Dry,7,5,9\nB,Wet,5,4,6\n"
        description = (
            "Use a row per sample and condition. Omit low and high for single measurements. "
            "For stacks use label on each component and sample IDs on rows. "
            "Summary tables accept Sample, Condition, Mean (unit), SD (unit), n."
        )
    else:
        return {}
    return dict(description=description, csv=csv, example=example)
