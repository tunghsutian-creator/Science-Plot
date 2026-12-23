"""The public authoring vocabulary is also returned by rules_catalog."""

COMPOSITE = {
    "x": "custom",
    "y": "custom",
    "marks": "composite",
    "example": {
        "rule_id": "composite_plot",
        "source": "prepared/run.csv",
        "x": "Time",
        "y_label": "Signal",
        "layers": [
            {"type": "line", "y": "A", "label": "A"},
            {"type": "scatter", "y": "B", "label": "B"},
        ],
    },
    "layers": "Ordered bottom to top. Data layers inherit source, x, y, x_unit, y_unit. Optional sample_id, unique label. Use x_label and y_label including units. Linear or log via x_scale, y_scale. panel_size in mm, e.g. 89.375x55. Optional container {background, frame_sides}, axis_layout {x,y} with label_lines, visible, ticks_visible, tick_labels_visible, label_visible. legend boolean.",
    "coordinate": "cartesian (default); ternary: a,b,c columns, nonnegative, labels[3]?, label_orientation:parallel|horizontal; polar: theta,r and polar:{unit:deg|rad,clockwise?,origin_deg?,radius?}. Both single view: scatter, line (closed?), polygon. Ternary also contour with explicit triangles.",
    "derived": "For computed layers give derived:{inputs:[1-based data layer indices],method,params}. Never submit jittered or offset observations.",
    "types": {
        "polygon": "x,y closed per numeric group? or x,low,high envelope; opacity?",
        "contour": "x,y,z; levels? ascending interior cuts, color_range?:[min,max] enclosing z, z_label?, triangles? zero-based triples. Missing cells are blank.",
        "bracket": "x1,x2,y (tip base),text,tip_mm?; single frame",
        "waterfall": "layout for lines only: {offset_fraction?,labels:inline|right,reverse?}; one intensity scale",
        "line": "x,y",
        "scatter": "x,y",
        "fit": "x,y (prepared fit, dashed)",
        "band": "x,y,low,high (absolute enclosing columns)",
        "errorbar": "x,y,low,high",
        "bar": "numeric x,y, baseline 0",
        "box": "x,y observations with boxes keyed by consecutive positions 1,2,... Each summary has whisker_low,q1,median,q3,whisker_high,mean.",
        "region": {"axis": "x", "range": [1, 2]},
        "rule": {"axis": "y", "value": 0},
        "annotation": {"text": "Peak", "at": [3, 4], "arrow_to": [4, 2]},
    },
    "layout": "One optional layout. Inset position top-left, top-right, bottom-left, bottom-right or box [left,top,width,height] in frame fractions. Stack share x (vertical) or y (horizontal), 2–4 facets by 1-based data layer index. Break weights run low to high.",
    "inset": {"position": "top-right", "x": [1, 2], "y": [3, 5], "highlight": True},
    "stack": {
        "share": "x",
        "facets": [
            {"layers": [1], "weight": 7, "label": "A"},
            {"layers": [2], "weight": 3, "label": "B"},
        ],
    },
    "axis_break": {"axis": "x", "range": [3, 7], "weights": [1, 1]},
}
