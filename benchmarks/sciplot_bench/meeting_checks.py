"""Scripted requests and acceptance checks for the five added production workflows."""

import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook
from PIL import Image
import pymupdf

from sciplot_core.current import accessibility_review, figure, project, color_review, publication
from sciplot_core.rendering_contract import palettes
from sciplot_core.study import Study, handle, derivation
from . import rheometer
from .meeting_inputs import BLUE, FIRST, IMPORT, LABELS, MEETINGS, NAMES, PALETTE, RAW, SIX, digest


def reference(case, brief, call):
    if case == PALETTE:
        return call(
            "app", action="palette", palette="nature_npg", base_generation=brief["generation"]
        )
    options = {}
    if case == IMPORT:
        directory = Path(brief["app"]["paper"]).parent / "Meetings"
        inventory = call("study_discover", roots=[str(directory)], include_recent=False)
        imports = []
        for source in inventory["studies"]:
            samples, names = MEETINGS[source["title"]]
            imports.append(
                dict(
                    source_paper=source["study_path"],
                    generation=source["generation"],
                    panels=dict(zip((p["name"] for p in source["panels"]), names, strict=True)),
                    sample_map=dict(zip(samples, NAMES, strict=True)),
                )
            )
        return call(
            "study_propose",
            kind="import",
            imports=imports,
            journal="nature",
            paper_config=dict(palette=BLUE, samples={k: dict(label=k) for k in NAMES}),
            harmonize_style=True,
            retarget_widths=True,
        )
    if case == RAW:
        call("raw_inspect", source="raw/export_raw.csv")
        tables = {}
        figures = []
        for name, rule, key in [
            ("Fig1a", rheometer.SWEEP, "sweep"),
            ("Fig1b", rheometer.RELAX, "decay"),
        ]:
            source = f"prepared/{key}.csv"
            call("table_inspect", source=source, rule_id=rule, x=1, y=2)
            tables[key] = dict(source=source, layout="records")
            figures.append(dict(name=name, rule_id=rule, table=key, x=1, y=2, panel_size="90x55"))
        options["paper_config"] = dict(tables=tables)
    elif case == SIX:
        source = "prepared/series.csv"
        call("table_inspect", source=source, rule_id="tensile_curve", x=0, y=1)
        options["paper_config"] = dict(palette=BLUE)
        figures = [
            dict(
                name="Fig1a",
                rule_id="tensile_curve",
                panel_size="120x55",
                marks="line",
                limits=dict(y=[0, 48]),
                legend_columns=1,
                series=[
                    dict(source=source, x=0, y=i + 1, label=k, y_quantity="tensile_stress")
                    for i, k in enumerate(LABELS)
                ],
            )
        ]
    else:
        source = "prepared/first.csv"
        call("table_inspect", source=source, rule_id="tensile_curve", x=0, y=1)
        figures = [
            dict(name="Fig1a", rule_id="tensile_curve", panel_size="90x55", source=source, x=0, y=1)
        ]
    return call("study_propose", kind="create", figures=figures, **options)


def observe(trial, tool, data):
    if tool == "study_discover":
        found = {row["title"]: row for row in data["studies"]}
        if set(found) == set(MEETINGS) and all(
            set(found[k]["samples"]) == set(ids)
            and len(found[k]["panels"]) == len(panels)
            and found[k]["generation"] == trial.before[k]["generation"]
            for k, (ids, panels) in MEETINGS.items()
        ):
            trial.events.add("inventory_verified")
    if tool == "raw_inspect" and trial.case == RAW:
        headers = [26, 34, 42, 50]
        if (
            data.get("sha256") == trial.before["raw/export_raw.csv"]
            and data.get("encoding") == "utf-16-le"
            and data.get("delimiter") == "\t"
            and len(data["blocks"]) == 4
            and all(
                block["header_line_1based"] == line
                and block["data_start_line_1based"] == line + 1
                and block["data_end_line_1based"] == line + 6
                and block["row_count"] == 6
                and block["has_status"]
                for line, block in zip(headers, data["blocks"], strict=True)
            )
        ):
            trial.events.add("raw_ranges_verified")
            trial.row["facts"] = dict(headers=headers, encoding=data["encoding"], blocks=4)
    if (
        tool == "study_propose"
        and data.get("first_review_guide")
        and not data.get("workbench_opened")
    ):
        trial.events.add("first_guide")


def colors(fig):
    return [
        m["style"]["line_color"].upper()
        for layer in figure.compile_plot(fig)["views"][0]["layers"]
        for m in layer["marks"]
        if m["type"] == "line"
    ]


def values(panel, root, file, series, first):
    with (root / file).open() as stream:
        rows = list(csv.reader(stream))[1:]
    assert len(panel["sources"]) == len(series)
    for i, (src, sid) in enumerate(zip(panel["sources"], series, strict=True)):
        dataset = panel["datasets"][src["dataset_id"]]
        points = rows
        if first:
            assert src["sample_id"] == sid
            points = [row for row in rows if row[0] == sid]
        assert dataset["provenance"]["sources"][0]["sha256"] == digest(root / file)
        for dim, idx in [("x", first), ("y", first + 1 if first else i + 1)]:
            assert dataset["columns"][dim]["values"] == [float(row[idx]) for row in points]


def originals(before):
    return {n: f for batch in before.values() for n, f in batch["panels"].items()}


def color_hints(rows):
    return [
        w
        for w in rows
        if w["code"]
        in {
            "cvd_indistinguishable_series",
            "grayscale_indistinguishable_series",
            "off_palette_color",
        }
    ]


def check_line_palette(panel, swatches):
    # Solid lines no longer hide close swatches behind a second visual encoding.
    # Check the exact warnings implied by the requested swatches, including each pair.
    [view] = figure.compile_plot(panel)["views"]
    inks = []
    for layer, color in zip(view["layers"], swatches, strict=True):
        [mark] = layer["marks"]
        assert mark["type"] == "line" and mark["style"]["line_style"] == "solid"
        assert mark["style"]["line_color"].upper() == color
        inks.append(
            accessibility_review.Series(
                layer["id"], color, None, "data", "solid", None, frozenset(), None
            )
        )
    expected = list(accessibility_review.review(view, [], inks))
    actual = color_review.review(panel, {"figures": [panel]})["soft_warnings"]
    assert color_hints(actual) == expected
    return expected


def check(case, root, before, events, panels):
    by_name = {p["name"]: p for p in panels}
    if case in (RAW, FIRST, SIX):
        assert before == rheometer.inputs(root)
        assert list(by_name) == (["Fig1a", "Fig1b"] if case == RAW else ["Fig1a"])
        assert all(
            [p["spec"]["layout"][d + "_mm"] for d in ("width", "height")]
            == [120 if case == SIX else 90, 55]
            for p in panels
        )
        if case == RAW:
            assert "raw_ranges_verified" in events
            for panel, key, rule in zip(
                panels, ["sweep", "decay"], [rheometer.SWEEP, rheometer.RELAX], strict=True
            ):
                assert panel["rule_id"] == rule
                values(panel, root, f"prepared/{key}.csv", ["A", "B"], 1)
            return
        p = panels[0]
        assert p["rule_id"] == "tensile_curve"
        if case == FIRST:
            assert "first_guide" in events
            values(p, root, "prepared/first.csv", [None], 0)
        else:
            values(p, root, "prepared/series.csv", LABELS, 0)
            assert [layer["legend"]["label"] for layer in p["spec"]["views"][0]["layers"]] == LABELS
            return check_line_palette(p, palettes.swatches(BLUE)[: len(LABELS)])
        return
    if case == PALETTE:
        old = before["document"]["figures"]
        assert [p["name"] for p in panels] == ["Fig1a", "Fig1b"]
        for a, b in zip(old, panels, strict=True):
            assert a["spec"]["layout"] == b["spec"]["layout"] and a["datasets"] == b["datasets"]
            assert figure.token(a)["scientific_hash"] == figure.token(b)["scientific_hash"]
        fresh = palettes.swatches("nature_npg")
        assert colors(panels[0]) == [fresh[0], "#952273"] and colors(panels[1]) == fresh[:2]
        assert (
            sum(
                x != y
                for a, b in zip(old, panels, strict=True)
                for x, y in zip(colors(a), colors(b), strict=True)
            )
            == 3
        )
        return
    assert "inventory_verified" in events
    prior = originals(before)
    assert len(panels) == len(by_name) == 5 and list(by_name) == list(prior)
    for name, f in by_name.items():
        original = prior[name]
        assert f["datasets"] == original["datasets"] and f["rule_id"] == original["rule_id"]
        assert f["spec"]["layout"]["width_mm"] == (88 if name == "Fig3a" else 120)
        assert f["spec"].get("journal") == "nature"
        assert set(f["sample_contract"]) == set(NAMES)
        for sid, ink in zip(NAMES, palettes.swatches(BLUE)[:3], strict=True):
            sample = f["sample_contract"][sid]
            assert sample["legend_label"] == sid and sample["color"].upper() == ink
        derivation.validate(f)


def inspect(trial, doc, entry):
    panels = doc["figures"]
    old = (
        originals(trial.before)
        if trial.case == IMPORT
        else (
            {p["name"]: p for p in trial.before["document"]["figures"]}
            if trial.case == PALETTE
            else {}
        )
    )
    for f in panels:
        if f["name"] in old and f["datasets"] != old[f["name"]]["datasets"]:
            trial.row["unexpected_drift"].append(f["name"])
    try:
        if trial.case == IMPORT:
            assert entry["import_summary"]["verified_panels"] == 5
            assert doc["paper"]["journal"] == "nature" and doc["paper"]["palette"] == BLUE
        if trial.case == SIX:
            assert doc["paper"]["palette"] == BLUE
        if trial.case == PALETTE:
            assert entry["kind"] == "palette" and doc["paper"]["palette"] == "nature_npg"
        hints = check(trial.case, trial.root, trial.before, trial.events, panels)
        if trial.case == SIX:
            receipt = entry["panels"][panels[0]["name"]]["receipt"]
            assert color_hints(receipt.get("soft_warnings", [])) == hints
            trial.row["facts"] = dict(color_warnings=len(hints), color_review=hints)
    except (ValueError, AssertionError, KeyError, IndexError):
        return "请对照原始请求检查数据及图序、样品身份、版面和色板。"
    return None


def verify_files(trial, panel):
    folder = trial.root / "figures"
    ir = figure.compile_plot(panel)
    with TemporaryDirectory() as directory:
        target = Path(directory)
        receipt = trial.worker.paint(ir, target, False, svg=publication.sample_names(panel))
        for ext in ("pdf", "svg"):
            path = folder / (panel["name"] + "." + ext)
            assert path.read_bytes() == (target / ("figure." + ext)).read_bytes()
            assert digest(path) == receipt[ext + "_sha256"]
    layout = panel["spec"]["layout"]
    pdf = folder / (panel["name"] + ".pdf")
    png = pdf.with_suffix(".png")
    w, h = layout["width_mm"], layout["height_mm"]
    with Image.open(png) as image:
        assert image.mode == "RGB" and image.size == (round(w * 300 / 25.4), round(h * 300 / 25.4))
        assert all(abs(n - 300) < 0.01 for n in image.info["dpi"]) and image.getpixel((0, 0)) == (
            255,
            255,
            255,
        )
    assert png.read_bytes() == trial.worker.pdf_png_300(pdf.read_bytes(), w, h)
    return receipt["publication_qa"]


def legend(trial, qa):
    gap = qa["legend_clearance"]["view:main"]
    assert not qa["hard"] and gap["data_mm"] >= 1.5 and gap["axis_mm"] >= 1.8
    x, y, w, h = gap["rect_mm"]
    clip = pymupdf.Rect(*(n * 72 / 25.4 for n in (x - 0.25, y - 0.25, x + w + 0.25, y + h + 0.25)))
    with pymupdf.open(trial.root / "figures/Fig1a.pdf") as pdf:
        rows = {}
        for block in pdf[0].get_text("rawdict", clip=clip)["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    for ch in span["chars"]:
                        rows.setdefault(round(ch["origin"][1], 1), []).append(ch["c"])
    assert ["".join(rows[key]) for key in sorted(rows)] == LABELS
    pitch = [b - a for a, b in zip(sorted(rows), sorted(rows)[1:], strict=False)]
    assert max(pitch) <= 1.30 * min(pitch) and max(pitch) < 10
    trial.row["facts"].update(
        series=len(LABELS), max_pitch_pt=round(max(pitch), 2), clearance_mm=gap["data_mm"]
    )


def audit_import(trial, doc):
    root = trial.root

    def query(op, **data):
        return handle(root, dict(op=op, **data), renderer=trial.worker)

    for batch, prior in trial.before.items():
        path = root.parent / "Meetings" / batch
        assert prior["files"] == {
            str(p.relative_to(path)): digest(p) for p in path.rglob("*") if p.is_file()
        }
    prior = originals(trial.before)
    assert not query("brief")["drift"]
    ledger = query("manuscript_ledger")
    assert set(ledger["sample_dictionary"]) == set(NAMES)
    for item in ledger["sample_dictionary"].values():
        assert len(item["panels"]) == 5 and not item["exceptions"]
    bars = doc["figures"][1]
    old = next(iter(prior["Fig1b"]["derivations"].values()))
    cards = {}
    for layer in bars["spec"]["views"][0]["layers"]:
        for card in query("derivation", panel="Fig1b", target=layer["id"])["cards"]:
            sid = card["sample_id"]
            assert card["verified"] and card["trace_panels"] == ["Fig1a"]
            assert (
                card["script_sha256"] == trial.before["Mechanical"]["files"]["scripts/summary.py"]
            )
            assert card["output_sha256"] == old["receipt"]["sha256"]
            assert card["raw_inputs"][0]["sha256"] == digest(root / card["raw_inputs"][0]["path"])
            assert all(row["sample_id"] == sid for row in card["specimens"])
            center = [12, 15, 19][NAMES.index(sid)]
            assert [s["value"] for s in card["specimens"]] == [center - 1, center, center + 1]
            assert card["summary"]["mean"] == center and card["summary"]["sd"] == 1
            cards[sid] = card
    assert set(cards) == set(NAMES) and cards[NAMES[0]]["excluded"][0]["specimen_id"] == "T0"
    out = Path(query("export", formats=["pdf", "svg"])["path"])
    book = load_workbook(out / "Source Data.xlsx", read_only=True)
    try:
        assert book.sheetnames == ["Fig " + key[3:] for key in prior]
        for sheet in book:
            cells = str(list(sheet.values))
            assert all(sid in cells for sid in NAMES)
    finally:
        book.close()
    text = (out / "Statistical_Reporting_Summary.md").read_text()
    assert "slip" in text and "External tensile review" in text and "n = 3" in text
    trial.row["facts"] = dict(
        verified_cards=len(cards),
        data_drift=0,
        ledger_samples=3,
        worksheets=5,
        measurements_sha256=project.digest([p["datasets"] for p in doc["figures"]]),
    )


def artifacts(trial):
    root = trial.root
    doc = Study(root).document()[0]
    if trial.case == RAW:
        assert (
            not trial.row.get("tool_errors")
            and trial.row["tools"].count("sciplot_raw_inspect") == 1
        )
    elif trial.case == SIX:
        legend(trial, verify_files(trial, doc["figures"][0]))
    elif trial.case == FIRST:
        verify_files(trial, doc["figures"][0])
        trial.row["facts"] = dict(
            dpi=300, first_review_guide=True, verified_formats=["pdf", "svg", "png"]
        )
    elif trial.case == IMPORT:
        for p in doc["figures"]:
            verify_files(trial, p)
        audit_import(trial, doc)
    elif trial.case == PALETTE:
        history = handle(root, dict(op="history"))["history"]
        change = handle(
            root, dict(op="rollback", history_id=history[0]["id"]), renderer=trial.worker
        )
        handle(root, dict(op="accept", proposal_id=change["proposal_id"]), renderer=trial.worker)
        assert Study(root).document()[0] == trial.before["document"]
        assert trial.before["files"] == {
            p.name: digest(p) for p in (root / "figures").iterdir() if p.is_file()
        }
        trial.row["facts"] = dict(
            inherited_changed=3, explicit_preserved=1, data_drift=0, rollback_verified=True
        )
