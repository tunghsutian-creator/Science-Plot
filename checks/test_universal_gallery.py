"""Public v3 acceptance matrix. Build fresh fixtures, retire sources and cold-replay."""

import inspect
import json
import math
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import pymupdf

from sciplot_core.current import project, publication, figure
from sciplot_core.current.dialogue import handle
from sciplot_core.study import source_data, composer, plates, plate_labels
from test_coordinate_views import field, coordinate, table
from test_media_views import media
from test_view_graph import render


def density(x, values, bw):
    grid = [i * 0.1 for i in range(11, 100)]
    freq = [sum(math.exp(-0.5 * ((v - y) / bw) ** 2) for v in values) for y in grid]
    edge = [0.36 * f / max(freq) for f in freq]
    return [(x - r, y) for r, y in zip(edge, grid, strict=True)] + [
        (x + r, y) for r, y in reversed(list(zip(edge, grid, strict=True)))
    ]


def distribution(root):
    script = root / "compute.py"
    script.write_text("import math\n" + inspect.getsource(density))
    bindings, layers, samples = {}, [], {}
    for i, color in enumerate(["#316992", "#bb4d33", "#197568"], 1):
        key = f"group{i}"
        samples[key] = dict(legend_label=("Reference", "Cycle 1", "Cycle 2")[i - 1], color=color)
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
        add("KDE", density(i, raw, 0.62), [dict(type="polygon", style=dict(fill_opacity=0.8))])
        q1, median, q3 = raw[7], raw[14], raw[21]
        box = [
            (i - 0.08, q1, 1),
            (i + 0.08, q1, 1),
            (i + 0.08, q3, 1),
            (i - 0.08, q3, 1),
            (i - 0.08, q1, 1),
        ]
        for j, y in enumerate((raw[0], raw[-1], median)):
            box.extend([(i - 0.08, y, 2 + j), (i + 0.08, y, 2 + j)])
        box.extend([(i, raw[0], 5), (i, q1, 5), (i, q3, 6), (i, raw[-1], 6)])
        add(
            "quantiles",
            box,
            [dict(type="line", style=dict(line_style="solid", line_width_pt=0.85))],
            overlay_of=key + "KDE",
        )
        add(
            "median",
            [(i, median)],
            [
                dict(
                    type="point",
                    style=dict(marker="circle", marker_size_pt=2.7, marker_fill_color="#ffffff"),
                )
            ],
            overlay_of=key + "KDE",
        )
    return dict(
        name="Fig1a",
        panel_size="105x72",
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

    def poly(name, rows, color, opacity, params):
        b[name] = dict(
            source=table(root, name, "X,Y", rows),
            space="layout",
            derived=dict(inputs=["flow"], method="routing", params=params),
        )
        layers.append(
            dict(
                binding_id=name,
                mappings=dict(x=0, y=1),
                marks=[
                    dict(
                        type="polygon",
                        style=dict(fill_color=color, border_width_pt=0, fill_opacity=opacity),
                    )
                ],
            )
        )

    bands = []
    for i, (a, d, c) in enumerate([(9, 11, "#3a7798"), (7, 4, "#289581"), (0, 0, "#bd663d")]):
        height = flux[i][1]
        points = ribbon(a, d, height)
        bands.append(points)
        assert all(
            math.isclose(points[-1 - n][1] - v, height) for n, (_, v) in enumerate(points[:49])
        )
        poly(f"band{i}", points, c, 0.69, dict(flow_id=i + 1, source=a, target=d))
    # Check both ends and every linear interval between consecutive route vertices.
    for n in range(49):
        assert all(math.isclose(p[n][0], bands[0][n][0]) for p in bands)
        assert all(u[n][1] >= v[-1 - n][1] - 1e-10 for u, v in zip(bands, bands[1:], strict=False))
    for i, (x, y, h, c) in enumerate(
        [
            (2, 7, 6, "#226089"),
            (2, 0, 4, "#ac542e"),
            (9.6, 11, 4, "#226089"),
            (9.6, 0, 6, "#1e786c"),
        ]
    ):
        n = 0 if x == 2 else 48
        attached = [(p[n][1], p[-1 - n][1]) for p in bands if y <= p[n][1] < y + h]
        assert min(a for a, _ in attached) == y and max(b for _, b in attached) == y + h
        assert sum(b - a for a, b in attached) == h
        poly(
            f"node{i}",
            [(x, y), (x + 0.4, y), (x + 0.4, y + h), (x, y + h)],
            c,
            1,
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
        panel_size="105x72",
        bindings=b,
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


def check_field_axes(ir, pdf):
    # Read physical stroke endpoints from the published PDF independently of the plan.
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        page = document[0]
        lines = [
            [v * 25.4 / 72 for v in obj["rect"]]
            for obj in page.get_drawings()
            if obj["type"] == "s"
        ]
        images = [[v * 25.4 / 72 for v in obj["bbox"]] for obj in page.get_image_info()]
    boxes = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}

    def axis(name, dim):
        x, y, w, h = boxes["view:" + name]
        expected = (x, y + h, x + w, y + h) if dim == 0 else (x, y, x, y + h)
        (match,) = [r for r in lines if math.dist(expected, r) < 0.01]
        return match[dim::2]

    assert math.dist(axis("field", 0), axis("top", 0)) < 0.01
    assert math.dist(axis("field", 1), axis("right", 1)) < 0.01
    ((left, _, right, _),) = images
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
                assert len(rows) == 88
                assert {
                    m["type"] for v in ir["views"] for layer in v["layers"] for m in layer["marks"]
                } == {"line", "point", "polygon"}
            if i == 2:
                assert rows[1:] and len(rows) == 4
                assert fig["bindings"]["band0"]["input"]["derived"]["params"]["source"] == 9
                assert all(t in "".join(page.itertext()) for t in ("A", "B", "Q", "P"))
            if i == 3:
                check_field_axes(ir, pdf)
            assert not report["warnings"]
            if preview:
                with pymupdf.open(stream=pdf, filetype="pdf") as d:
                    d[0].get_pixmap(dpi=200).save(preview / (case + ".png"))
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
    tracks = dict(columns_mm=[155], rows_mm=[77, 77])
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
        if preview:
            d[0].get_pixmap(dpi=200).save(preview / "G6-plate.png")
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
    gallery(tmp_path)


def test_workbench_matrix(tmp_path, study_home):
    """Exercise actual nested source paths, proposals and the verified submission workbook."""
    from sciplot_core.study import handle as study, Study
    from sciplot_core.current import journal, submission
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
    assert [sum(1 for _ in submission.block(fig)) - 1 for fig in doc["figures"]] == [
        87,
        3,
        424,
        24,
        152,
        18,
        50,
        50,
    ]
    result = study(tmp_path, dict(op="deliver"))
    assert result["verified"] == 8 and study(tmp_path, dict(op="deliver"))["reused"]
    book = load_workbook(Path(result["delivery"]) / journal.INTERNAL, read_only=True)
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
