"""Compact drawing recipes. Load only for explicit visual catalog requests."""

from json import dumps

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
    "raincloud": ("beeswarm", "rain cloud", "云雨图", "蜜蜂群"),
    "step_area_zoom": ("step", "area fill", "zoom", "阶梯", "放大框"),
    "bubble_4d": ("bubble", "气泡图"),
    "parametric_curves": ("parameter", "parametric", "参数曲线"),
    "tradeoff_cross": ("pareto", "tradeoff", "error cross", "权衡图"),
    "quiver_field": ("quiver", "vector field", "矢量场"),
    "ashby": ("ashby plot", "材料选择图"),
    "operando_vertical": ("operando", "原位谱图"),
    "stacked_ribbons": ("stacked bars", "ribbons", "堆叠柱"),
}


def match(query):
    word = " ".join(query.casefold().split())
    return next((key for key, words in NAMES.items() if word == key or word in words), None)


def recipe(name):
    if name not in NAMES:
        raise ValueError("Select an archetype from the catalog overview.")
    path = "prepared/data.csv"
    cat = dict(rule_id="categorical", source=path, x=0)
    xy = dict(rule_id="ordinary_xy", source=path, x=0, y=1)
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
            "replace boxes with external summaries",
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
    else:
        spec = dict(cat, y=[1, 2], stack_bars=dict(enabled=True, ribbons=True))
        columns = ["Sample", "Part A (%)", "Part B (%)"]
        switches = ["ribbons", "composition_100", "segment_labels"]

    fields = [
        dumps(k) + ":" + dumps(v, ensure_ascii=False, separators=(",", ":"))
        for k, v in spec.items()
    ]
    if len(fields) > 8:
        fields[:2] = [",".join(fields[:2])]
    rows = ['{"name":"Fig1a"', *(" " + v for v in fields)]
    template = ",\n".join(rows) + "\n}"
    result = dict(archetype=name, columns=columns, switches=switches, template=template)
    stage = {
        "bubble_4d": "M4",
        "parametric_curves": "M5",
        "tradeoff_cross": "M6",
        "quiver_field": "M5",
    }.get(name)
    if stage:
        result.update(requires=stage, status="planned")
    return result
