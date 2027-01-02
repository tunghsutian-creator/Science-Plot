"""Public v3 acceptance matrix. Build fresh fixtures, retire sources and cold-replay."""

import inspect
from itertools import combinations
import json
import math
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import pymupdf
from PIL import Image

from sciplot_core.rendering_contract import contract_value
from sciplot_core.current import color_review

from sciplot_core.current import project, publication, figure
from sciplot_core.current.planning import prepare as handle
from sciplot_core.study import source_data, composer, plates, plate_labels
from test_coordinate_views import field, coordinate, table
from test_media_views import media
from test_view_graph import render


def density(x, values, bw):
    low, high = min(values) - 2.5 * bw, max(values) + 2.5 * bw
    grid = [low + i * (high - low) / 88 for i in range(89)]
    freq = [sum(math.exp(-0.5 * ((v - y) / bw) ** 2) for v in values) for y in grid]
    edge = [0.36 * f / max(freq) for f in freq]
    return [(x - r, y) for r, y in zip(edge, grid, strict=True)] + [
        (x + r, y) for r, y in reversed(list(zip(edge, grid, strict=True)))
    ]


def distribution(root):
    script = root / "compute.py"
    script.write_text("import math\n" + inspect.getsource(density))
    bindings, layers, samples = {}, [], {}
    for i, label in enumerate(("Reference", "Cycle 1", "Cycle 2"), 1):
        key = f"group{i}"
        samples[key] = dict(legend_label=label)
        raw = sorted(
            3.35
            + i * 0.93
            + math.sin(j * 1.84) * (0.5 + 0.23 * i)
            + 0.55 * math.cos(j * 1.33)
            + 0.035 * j
            for j in range(29)
        )

        def add(tag, rows, marks, i=i, key=key, **extra):
            name = key + tag
            src = table(
                root, name, "Group,Strength (MPa)" + (",Part" if len(rows[0]) == 3 else ""), rows
            )
            mapping = dict(x=0, y=1)
            if len(rows[0]) == 3:
                mapping["group_id"] = 2
            bindings[name] = dict(source=src, sample_id=key)
            if tag != "raw":
                bindings[name]["derived"] = dict(
                    inputs=[key + "raw"],
                    method=tag,
                    params=(
                        {"bandwidth": 0.62} if tag == "KDE" else {"indices": [0, 7, 14, 21, 28]}
                    ),
                )
            layers.append(dict(binding_id=name, mappings=mapping, marks=marks, **extra))

        add("raw", [(i, v) for v in raw], ["point"], visible=False)
        add("KDE", density(i, raw, 0.62), ["polygon"])
        q1, median, q3 = raw[7], raw[14], raw[21]
        box = [
            (i - 0.11, q1, 1),
            (i + 0.11, q1, 1),
            (i + 0.11, q3, 1),
            (i - 0.11, q3, 1),
            (i - 0.11, q1, 1),
        ]
        for j, y in enumerate((raw[0], raw[-1], median)):
            half = 0.11 if j == 2 else 0.05
            box.extend([(i - half, y, 2 + j), (i + half, y, 2 + j)])
        box.extend([(i, raw[0], 5), (i, q1, 5), (i, q3, 6), (i, raw[-1], 6)])
        add(
            "quantiles",
            box,
            [dict(type="line", style=dict(line_style="solid"))],
            overlay_of=key + "KDE",
        )
        add(
            "median",
            [(i, median)],
            [
                dict(
                    type="point",
                    style=dict(marker="circle", marker_fill_color="#ffffff"),
                )
            ],
            overlay_of=key + "KDE",
        )
    return dict(
        name="Fig1a",
        panel_size="60x55",
        bindings=bindings,
        samples=samples,
        script=str(script),
        views=[
            dict(
                id="distributions",
                limits=dict(x=[0.45, 3.55], y=[0, 11]),
                ticks=dict(x=[1, 2, 3], y=[0, 2, 4, 6, 8, 10]),
                layers=layers,
                axis_layout=dict(x=dict(minor_ticks_visible=False)),
            )
        ],
    )


def ribbon(lo, hi, amount):
    lower = []
    for i in range(49):
        t = i / 48
        lower.append((2.4 + 7.2 * t, lo + (hi - lo) * (3 * t**2 - 2 * t**3)))
    return lower + [(x, y + amount) for x, y in reversed(lower)]


def flows(root):
    script = root / "route.py"
    script.write_text(inspect.getsource(ribbon))
    flux = [(1, 4), (2, 2), (3, 4)]
    b = dict(flow=dict(source=table(root, "flow", "X,Y", flux)))
    layers = [dict(binding_id="flow", mappings=dict(x=0, y=1), marks=["point"], visible=False)]

    def poly(name, rows, sample, params, *, outline=True):
        b[name] = dict(
            source=table(root, name, "X,Y", rows),
            sample_id=sample,
            space="layout",
            derived=dict(inputs=["flow"], method="routing", params=params),
        )
        layers.append(
            dict(
                binding_id=name,
                mappings=dict(x=0, y=1),
                marks=[
                    "polygon" if outline else dict(type="polygon", style=dict(border_width_pt=0))
                ],
            )
        )

    bands = []
    for i, (a, d, sample) in enumerate([(9, 11, "AP"), (7, 4, "AQ"), (0, 0, "BQ")]):
        height = flux[i][1]
        points = ribbon(a, d, height)
        bands.append(points)
        assert all(
            math.isclose(points[-1 - n][1] - v, height) for n, (_, v) in enumerate(points[:49])
        )
        poly(f"band{i}", points, sample, dict(flow_id=i + 1, source=a, target=d), outline=False)
    # Check both ends and every linear interval between consecutive route vertices.
    for n in range(49):
        assert all(math.isclose(p[n][0], bands[0][n][0]) for p in bands)
        assert all(u[n][1] >= v[-1 - n][1] - 1e-10 for u, v in zip(bands, bands[1:], strict=False))
    for i, (x, y, h, sample) in enumerate(
        [
            (2, 7, 6, "AP"),
            (2, 0, 4, "BQ"),
            (9.6, 11, 4, "AP"),
            (9.6, 0, 6, "AQ"),
        ]
    ):
        n = 0 if x == 2 else 48
        attached = [(p[n][1], p[-1 - n][1]) for p in bands if y <= p[n][1] < y + h]
        assert min(a for a, _ in attached) == y and max(b for _, b in attached) == y + h
        assert sum(b - a for a, b in attached) == h
        poly(
            f"node{i}",
            [(x, y), (x + 0.4, y), (x + 0.4, y + h), (x, y + h)],
            sample,
            dict(origin=[x, y], height=h),
        )
    b["names"] = dict(
        source=table(
            root,
            "labels",
            "X,Y,Label",
            [(0.87, 10, "A  6"), (0.87, 2, "B  4"), (11.15, 13, "P  4"), (11.15, 3, "Q  6")],
        ),
        space="layout",
        derived=dict(inputs=["flow"], method="labels"),
    )
    layers.append(dict(binding_id="names", marks=["text"], mappings=dict(x=0, y=1, text=2)))
    hide = dict(visible=False, ticks_visible=False, tick_labels_visible=False, label_visible=False)
    return dict(
        name="Fig1b",
        panel_size="90x55",
        bindings=b,
        samples={key: dict(legend_label=key) for key in ("AP", "AQ", "BQ")},
        script=str(script),
        views=[
            dict(
                id="channels",
                layers=layers,
                limits=dict(x=[0, 12], y=[-1, 16]),
                container=dict(
                    frame_sides=dict.fromkeys(["left", "right", "top", "bottom"], False)
                ),
                axis_layout=dict(x=hide, y=hide),
            )
        ],
    )


CASES = (
    "G1-distribution",
    "G2-flows",
    "G3-heatmap",
    "G4-ternary",
    "G5a-polar",
    "G5b-radar",
    "G6a-raster",
    "G6b-vector",
)


# Independent physical acceptance targets. Do not infer these from the requests.
SIZES_MM = dict(
    zip(CASES, [(60, 55), (90, 55), (120, 85), (110, 80), *[(120, 55)] * 4], strict=True)
)
SIZES_MM["G6-plate"] = (120, 112.5)


def check_sheet(case, page, svg, preview):
    size = SIZES_MM[case]
    assert math.dist([pt * 25.4 / 72 for pt in page.rect[2:]], size) < 0.001
    assert [svg.get(k) for k in ("width", "height")] == [f"{mm:g}mm" for mm in size]
    if preview:
        # 20 px/mm, including a whole number of pixels for the 2.5 mm gutter.
        path = preview / (case + ".png")
        page.get_pixmap(dpi=508).save(path)
        with Image.open(path) as image:
            assert image.size == tuple(mm * 20 for mm in size)
            for pixels, dpi, mm in zip(image.size, image.info["dpi"], size, strict=True):
                assert math.isclose(pixels * 25.4 / dpi, mm, abs_tol=0.001)


def check_text_boxes(labels):
    boxes = []
    for label in labels:
        x, y, w, h = label["bounds_mm"]
        boxes.append((label["text"], pymupdf.Rect(x, y, x + w, y + h)))
    for (a, first), (b, second) in combinations(boxes, 2):
        assert not first.intersects(second), (a, b, first, second)


def check_distribution(ir, contract, marks):
    # Verify actual quantiles and require the full marker (including its pen)
    # to clear both box edges even when printed at 300 dpi.
    dots = [m["style"] for m in marks if m["type"] == "point"]
    lines = [m["style"] for m in marks if m["type"] == "line"]
    assert len(dots) == len(lines) == 3
    (panel,) = ir["layout"]["panels"]
    (scale,) = [s for s in ir["scales"] if s["dimension"] == "y"]
    lo, hi = scale["domain"]
    factor = panel["plot_mm"][3] / (hi - lo)
    for index, (dot, line) in enumerate(zip(dots, lines, strict=True), 1):

        def values(name, index=index):
            return ir["datasets"][f"group{index}{name}"]["columns"]["y"]["values"]

        raw = sorted(values("raw"))
        (median,) = values("median")
        assert len(raw) == 29 and median == raw[14] and len(values("KDE")) == 178
        assert values("quantiles")[:5] == [raw[7], raw[7], raw[21], raw[21], raw[7]]
        assert dot["marker_fill_color"] == "#ffffff"
        diameter = 2 * dot["marker_size_pt"] + dot["marker_line_width_pt"]
        assert diameter == contract_value("marker.diameter_pt", contract)
        assert line["line_width_pt"] == contract_value("line.width_pt", contract)
        gap = (
            factor * min(median - raw[7], raw[21] - median)
            - (diameter + line["line_width_pt"]) * 25.4 / 144
        )
        assert gap > 25.4 / 300


def check_appearance(case, doc, fig, ir, page, svg):
    contract = ir["rendering_contract"]
    assert contract_value("palette.id", contract) == "refined_bright_8"
    colors = [c.lower() for c in contract_value("palette.colors", contract)]
    assert colors[:3] == ["#1f242b", "#2b5c8f", "#c83e4d"]
    assert (ir["layout"]["width_mm"], ir["layout"]["height_mm"]) == SIZES_MM[case]
    # Check physical text in the exported PDF, including coordinate guides.
    spans = [
        s
        for b in page.get_text("dict")["blocks"]
        for line in b.get("lines", [])
        for s in line["spans"]
    ]
    assert spans
    for span in spans:
        size = (
            contract_value("legend.font_size_pt", contract)
            if span["text"] in ("Control", "Treated")
            else 7
        )
        assert abs(span["size"] - size) < 0.01
    marks = [
        m
        for view in ir["views"]
        for layer in view["layers"]
        if layer.get("visible", True)
        for m in layer["marks"]
    ]
    channels = {row["mark_id"]: row["channels"] for row in color_review.review(fig, doc)["colors"]}
    for mark in marks:
        if mark["type"] in ("line", "point", "polygon"):
            channel = {"line": "line_color", "point": "marker_color", "polygon": "fill_color"}[
                mark["type"]
            ]
            assert channels[mark["id"]][channel]["source"] == "palette.colors"
            assert mark["style"][channel] in colors
    areas = [m for m in marks if m["type"] == "polygon"]
    indices = {
        "G1-distribution": [0, 1, 2],
        "G2-flows": [0, 1, 2, 0, 2, 0, 1],
        "G5b-radar": [0, 1],
    }.get(case, [])
    paths = {
        g.get("data-mark"): g.find(".//{*}path")
        for g in svg.iter()
        if ":polygon:" in g.get("data-mark", "")
    }
    assert len(paths) == len(areas) == len(indices)
    for mark, index in zip(areas, indices, strict=True):
        style = mark["style"]
        path = paths[mark["id"]]
        assert style["fill_color"] == style["border_color"] == path.get("fill") == colors[index]
        assert style["fill_opacity"] == float(path.get("fill-opacity")) == 0.34
        assert (
            ir["style_provenance"][mark["id"]]["fill_opacity"]["contract_property"]
            == "fill.opacity"
        )
        if style["border_width_pt"]:
            assert path.get("stroke") == colors[index]
            assert float(path.get("stroke-width")) == contract_value(
                "guide.line_width_pt", contract
            )
        else:
            assert case == "G2-flows" and path.get("stroke") == "none"
    if areas:
        # PDF uses 8-bit alpha. Audit the actual painted faces as well as the styles.
        paints = [
            p for p in page.get_drawings() if p["fill"] and abs(p["fill_opacity"] - 0.34) < 1 / 255
        ]
        assert sorted(tuple(round(c * 255) for c in p["fill"]) for p in paints) == sorted(
            tuple(bytes.fromhex(colors[i][1:])) for i in indices
        )
    if case == "G1-distribution":
        assert sum(s["text"] == "Strength (MPa)" for s in spans) == 1
        check_distribution(ir, contract, marks)
    if case == "G3-heatmap":
        (grid,) = ir["scalar_grids"].values()
        assert grid["colormap_name"] == "viridis"
    if case.startswith("G6"):
        assert any(
            abs(p["rect"].width * 25.4 / 72 - 10) < 0.01 and p["rect"].height < 0.01
            for p in page.get_drawings()
        )


def declarations(root):
    requests = []
    for i, name in enumerate(CASES):
        folder = root / name
        folder.mkdir(parents=True)
        kind = name.split("-")[-1]
        if i < 3:
            req = (distribution, flows, field)[i](folder)
        elif i < 6:
            req = coordinate(folder, kind)
        else:
            req = media(folder, "PNG" if i == 6 else "SVG")
        requests.append(dict(req, name=f"Fig{i + 1}a"))
    return requests


def check_vector_key(page):
    document = page.parent
    # The current contract draws the key as an axial gradient inside a vector frame.
    # get_image_info also synthesizes pixel-aligned previews of gradients.
    operators = [kind for kind, *_ in page.get_bboxlog()]
    assert not page.get_images(full=True) and "fill-image" not in operators
    assert operators.count("fill-shade") == 1
    assert any(
        "/ShadingType 2" in document.xref_object(i) for i in range(1, document.xref_length())
    )
    (frame,) = [
        obj["rect"]
        for obj in page.get_drawings()
        if obj["type"] == "s" and len(obj["items"]) == 1 and obj["items"][0][0] == "re"
    ]
    for dpi in (300, 720):
        image = page.get_pixmap(clip=frame, dpi=dpi)
        assert len({image.pixel(image.width // 2, y) for y in range(4, image.height - 4)}) > 200
    return frame


def check_field_axes(ir, pdf):
    # Read physical stroke endpoints from the published PDF independently of the plan.
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        page = document[0]
        lines = [
            [v * 25.4 / 72 for v in obj["rect"]]
            for obj in page.get_drawings()
            if obj["type"] == "s"
        ]
        frame = check_vector_key(page)
    boxes = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}

    def axis(name, dim):
        x, y, w, h = boxes["view:" + name]
        expected = (x, y + h, x + w, y + h) if dim == 0 else (x, y, x, y + h)
        (match,) = [r for r in lines if math.dist(expected, r) < 0.01]
        return match[dim::2]

    assert math.dist(axis("field", 0), axis("top", 0)) < 0.01
    assert math.dist(axis("field", 1), axis("right", 1)) < 0.01
    left, _, right, _ = [v * 25.4 / 72 for v in frame]
    assert abs(right - left - 2.4) < 0.01 and abs(left - axis("field", 0)[1] - 2) < 0.01


def verify_document(out, *, cold=False, preview=None):
    path = out / "Paper.sciplot"
    doc, generation = project.read(path)
    assert generation == project.generation(doc)
    summary = []
    vectors = {}
    pdfs = {}
    with publication.worker() as worker:
        for i, (case, fig) in enumerate(zip(CASES, doc["figures"], strict=True), 1):
            ir = figure.compile_plot(fig)
            report, svg, pdf = render(fig, worker)
            assert report["scientific_audit"] == report["publication_qa"] == "passed"
            assert (out / f"{i:02}.pdf").read_bytes() == pdf
            page = ET.fromstring(svg)
            targets = [g.get("id") for g in page.findall(".//{*}g") if g.get("id")]
            assert targets and len(targets) == len(set(targets))
            rows = list(source_data.rows(fig))
            if i == 1:
                assert len(rows) == 31 and rows[1] == ["Reference", "Cycle 1", "Cycle 2"]
                assert sum(map(len, rows[2:])) == 87
                assert {
                    m["type"] for v in ir["views"] for layer in v["layers"] for m in layer["marks"]
                } == {"line", "point", "polygon"}
            if i == 2:
                assert rows[2:] == [[1, 4], [2, 2], [3, 4]]
                assert fig["bindings"]["band0"]["input"]["derived"]["params"]["source"] == 9
                assert all(t in "".join(page.itertext()) for t in ("A", "B", "Q", "P"))
            if i == 3:
                check_field_axes(ir, pdf)
            assert not report["warnings"]
            with pymupdf.open(stream=pdf, filetype="pdf") as d:
                check_sheet(case, d[0], page, preview)
                check_appearance(case, doc, fig, ir, d[0], page)
            measurement = report["measurement"]
            check_text_boxes(measurement["labels"])
            if i == 3:
                # Distance from the full colour key envelope to the first right tick.
                gap = next(
                    p["gap_mm"]
                    for p in measurement["pairs"]
                    if {p["semantic_id"], p["other_id"]} == {"view:field", "view:right"}
                )
                assert 1 < gap < 7
            if i == 4:
                boxes = {p["view_id"]: p for p in ir["layout"]["panels"]}
                assert boxes["view:main"]["plot_mm"][2] >= 75
                assert boxes["view:bar"]["plot_mm"][2:] == [21, 20]
                assert any(
                    p["other_id"] == "view:main:domain" and p["gap_mm"] >= p["threshold_mm"]
                    for p in measurement["pairs"]
                )
            if i >= 7:
                (media_fact,) = report["media"]
                assert math.isclose(media_fact["scale_length_mm"], 10)
                if i == 7:
                    assert math.isclose(media_fact["effective_dpi"], 508)
            data = dict(ir=ir, token=figure.token(fig), targets=targets, source=rows, report=report)
            check = out / (case + ".json")
            vector = out / (case + ".svg")
            if cold:
                assert check.read_bytes() == project.encode(data)
                assert vector.read_bytes() == svg
            else:
                check.write_bytes(project.encode(data))
                vector.write_bytes(svg)
            summary.append(
                dict(
                    case=case,
                    size_mm=SIZES_MM[case],
                    palette=contract_value("palette.id", ir["rendering_contract"]),
                    rows=len(rows) - 1,
                    views=len(ir["views"]),
                    minimum_mm=report["measurement"]["minimum_mm"],
                    labels=len(report["measurement"]["labels"]),
                    warnings=report["warnings"],
                    media=report.get("media", []),
                )
            )
            vectors[fig["name"]] = svg
            pdfs[fig["name"]] = pdf
        if cold:
            assert worker.cache_hits == 0
    tracks = dict(columns_mm=[120], rows_mm=[55, 55])
    cells = [
        dict(kind="panel", row=i, col=0, panel=fig["name"])
        for i, fig in enumerate(doc["figures"][-2:])
    ]
    items = composer.labeled(composer.layout(cells, composer.sizes(doc), tracks), tracks)
    style = plate_labels.style(doc)
    plate = plates.pdf(items, pdfs, style)
    vector = plates.svg(items, vectors, style)
    assert len(ET.fromstring(vector).findall(".//{*}image")) == 1
    with pymupdf.open(stream=plate, filetype="pdf") as d:
        assert len(d[0].get_images()) >= 1
        assert (
            sum(
                abs(obj["rect"].width * 25.4 / 72 - 10) < 0.01 and obj["rect"].height < 0.01
                for obj in d[0].get_drawings()
            )
            >= 2
        )
        check_sheet("G6-plate", d[0], ET.fromstring(vector), preview)
    if cold:
        assert vector == (out / "plate.svg").read_bytes()
    else:
        (out / "plate.pdf").write_bytes(plate)
        (out / "plate.svg").write_bytes(vector)
        (out / "metrics.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))


def gallery(root, preview=None):
    sources = root / "input"
    out = root / "draw"
    requests = declarations(sources)
    with publication.worker() as worker:
        plan = handle("-", dict(op="plan", figures=requests), renderer=worker)
        assert plan["ready"], plan.get("issues")
        result = handle(
            "-", dict(op="draw", out=str(out), figures=requests, plan=plan["plan"]), renderer=worker
        )
        for before, after in zip(plan["figures"], result["figures"], strict=True):
            assert before["soft_warnings"] == after["soft_warnings"] == []
            assert before["measurement"]["ir_hash"] == after["measurement"]["ir_hash"]
            assert before["measurement"]["pairs"] == after["measurement"]["pairs"]
            assert all(not pair["deficit_mm"] for pair in after["measurement"]["pairs"])
    verify_document(out, preview=preview)
    sources.rename(root / "offline")
    subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), str(out.absolute())],
        check=True,
        timeout=180,
    )


def test_public_matrix(tmp_path):
    gallery(tmp_path, preview=tmp_path)


def test_workbench_matrix(tmp_path, study_home):
    """Exercise actual nested source paths, proposals and the verified submission workbook."""
    from sciplot_core.study import handle as study, Study
    from sciplot_core.current import public_data, workbook
    from openpyxl import load_workbook

    study(tmp_path, dict(op="init"))
    figures = declarations(tmp_path / "prepared")

    def localize(value):
        if isinstance(value, list):
            for row in value:
                localize(row)
        if isinstance(value, dict):
            for k, v in value.items():
                if k == "source" and isinstance(v, str):
                    value[k] = Path(v).relative_to(tmp_path).as_posix()
                elif k != "derived":
                    localize(v)

    for req in figures:
        if "script" in req:
            script = Path(req["script"])
            stored = script.rename(tmp_path / "scripts" / script.name)
            req["script"] = stored.relative_to(tmp_path).as_posix()
        localize(req)
    figures[1]["bindings"]["band1"]["derived"]["params"]["source"] = "A"
    q = study(tmp_path, dict(op="propose", kind="create", figures=figures))
    study(tmp_path, dict(op="accept", proposal_id=q["proposal_id"]))
    doc, _ = Study(tmp_path).document()
    assert doc["figures"][1]["bindings"]["band1"]["input"]["derived"]["params"]["source"] == "A"
    assert [sum(1 for _ in workbook.reference_rows(fig)) - 1 for fig in doc["figures"]] == [
        87,
        3,
        424,
        24,
        152,
        18,
        50,
        50,
    ]
    export = study(tmp_path, dict(op="export", formats=["pdf"]))
    result = study(tmp_path, dict(op="deliver"))
    public = Path(export["path"]) / "Source Data.xlsx"
    assert public.read_bytes() == (Path(result["delivery"]) / public_data.PUBLIC).read_bytes()
    data = load_workbook(public)
    try:
        assert len(data.worksheets) == 8
        assert data["Fig 5a"]["A3"].value == "Angle (°)"
        assert data["Fig 6a"]["A3"].value == "Yield (%)"
        for page in data:
            start = page[page.freeze_panes].row
            for col in page.columns:
                if all(cell.value is None for cell in col[start - 1 :]):
                    assert all(cell.value is None for cell in col)
                    assert page.column_dimensions[col[0].column_letter].width == 3
            assert all(cell.data_type != "f" and not cell.hyperlink for row in page for cell in row)
    finally:
        data.close()
    assert result["verified"] == 8 and study(tmp_path, dict(op="deliver"))["reused"]
    book = load_workbook(Path(result["delivery"]) / public_data.INTERNAL, read_only=True)
    try:
        media = [row for row in book["Trace"].values if str(row[3]).startswith("Media /")]
        assert {row[10] for row in media} == {
            "prepared/G6a-raster/map.png",
            "prepared/G6b-vector/map.svg",
        }
        assert all(row[6] == 0 and len(row[12]) == 64 for row in media)
    finally:
        book.close()


if __name__ == "__main__":
    verify_document(Path(sys.argv[1]), cold=True)
