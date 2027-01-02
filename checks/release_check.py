"""End-to-end release check for the exact unpacked Mac package. No application imports."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import json
import os
import re
import subprocess
import sys
import traceback
import time

import pymupdf
from PIL import Image, ImageChops, ImageStat

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "checks/data"
APP = (
    Path(os.environ["SCIPLOT_TEST_COMMAND"]).resolve().parents[2]
    if "SCIPLOT_TEST_COMMAND" in os.environ
    else ROOT / "dist/mac"
)
CLI = APP / "skill/scripts/sciplot"
CHECK = ROOT / ".tmp_verify/release"
ENV = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR") if k in os.environ}
ENV.update(SCIPLOT_NO_DAEMON="1", SCIPLOT_NO_BROWSER="1")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def run(folder, *args, request=None, ok=True):
    command = [str(CLI), *map(str, args)]
    if request is not None:
        command += ["--request", "-"]
    child = subprocess.run(
        command + ["--json"],
        cwd=folder,
        env=dict(ENV, HOME=str(folder)),
        timeout=40,
        text=True,
        capture_output=True,
        input=json.dumps(request, allow_nan=False),
    )
    if not child.stdout:
        raise RuntimeError(child.stderr[-900:])
    result = json.loads(child.stdout)
    assert child.returncode == int(not ok) and result["ok"] is ok, (
        args,
        child.stdout[-1300:],
    )
    return result


def verify_data(case, opened, rows):
    axes = opened["axes"]
    fig = case["figure"]
    assert opened["rule_id"] == (
        "geometry" if fig["rule_id"] == "composite_plot" else fig["rule_id"]
    )
    if fig["rule_id"] == "composite_plot":
        assert opened["rule_id"] == "geometry"
        (view,) = opened["figure_spec"]["views"]
        assert view["rule_id"] == "geometry" and view["axis_break"] == fig["axis_break"]
    assert [a["label"] for a in axes] == case["axes"], axes
    assert [a["scale"]["transform"] for a in axes] == case["scales"]
    assert (axes[0]["scale"]["direction"] == "descending") == (
        fig["rule_id"] in {"ftir_spectrum", "xps_spectrum", "nmr_spectrum"}
    )
    if fig["rule_id"] == "performance_radar":
        from math import isclose, sin, cos, tau

        for i, (row, src, series) in enumerate(
            zip(rows, opened["sources"], opened["series"], strict=True)
        ):
            assert src["link"]["axes"] == fig["axes"] and row["Sample"] == src["sample_id"]
            data = opened["datasets"][f"source:{i}"]["columns"]
            points = []
            for j, (axis, raw) in enumerate(zip(fig["axes"], src["radar_values"], strict=True)):
                value = row[f"{axis['name']} ({axis['unit']})"]
                if value == "":
                    assert raw is None and src["link"]["role"] == "reference"
                    continue
                assert raw == float(value)
                lo, hi = axis["scale_min"], axis["scale_max"]
                r = (raw - lo) / (hi - lo)
                if axis["direction"] == "lower_is_better":
                    r = 1 - r
                angle = tau * j / len(fig["axes"])
                points.append((-sin(angle) * r, cos(angle) * r))
            assert series["n"] == len(points)
            assert [m["type"] for m in series["marks"]] == case["marks"]
            for k, dim in enumerate("xy"):
                assert all(
                    isclose(v, p[k], abs_tol=1e-12)
                    for v, p in zip(data[dim]["values"], points, strict=True)
                )
        return
    assert len(opened["series"]) == len(fig.get("series", [{}]))
    for i, (item, extra) in enumerate(zip(opened["series"], fig.get("series", [{}]), strict=True)):
        cols = opened["datasets"][f"source:{i}"]["columns"]
        assert item["n"] == len(rows)
        assert [m["type"] for m in item["marks"]] == case["marks"]
        opts = {**fig, **extra, **case.get("channels", {})}
        for role, channel in cols.items():
            field = opts[{"y_low": "low", "y_high": "high"}.get(role, role)]
            series = [row[field] for row in rows]
            if field == "Sample":
                labels = list(dict.fromkeys(series))
                assert axes[int(role == "y")]["tick_labels"] == labels
                values = [labels.index(k) + 1 for k in series]
            else:
                values = [float(value) for value in series]
            assert channel["values"] == values, (role, field)
            if role == "z" or fig["rule_id"] == "ftir_spectrum" and role == "y":
                continue
            scale = axes[int(role != "x")]["scale"]
            a, b = scale["domain"]
            assert a <= min(values) and max(values) <= b, (
                a,
                b,
                min(values),
                max(values),
            )
            if role == "x" and case["scales"][0] == "log":
                assert 0 < a < min(values) and max(values) < b
                assert all(v["mode"] == "auto" for v in scale["domain_rule"].values())
                assert 2 <= len(axes[0]["ticks"]) <= 6
        if case["marks"] == ["line", "point"]:
            assert item["marks"][1]["style"]["marker_density"] == "physical"
    if fig["rule_id"] == "rheology_tts":
        assert any(r.get("subscript") and r["text"] == "T" for r in axes[0]["label_runs"])


def exercise(case, root):
    folder = root / case["id"]
    folder.mkdir()
    req = case["figure"]
    if "paper" in req:
        source = DATA / "prepared" / req["paper"]["tables"][req["table"]]["source"]
    else:
        source = DATA / "prepared" / req["source"]

    def op(action, **values):
        return run(folder, "study", folder, request=dict(op=action, **values))

    op("init")
    local = folder / "prepared" / source.name
    local.write_bytes(source.read_bytes())
    with local.open(encoding="utf8") as stream:
        rows = list(csv.DictReader(stream))
    payload = dict(req, name="Fig1a")
    paper = payload.pop("paper", None)
    if paper:
        for opts in paper["tables"].values():
            opts["source"] = "prepared/" + opts["source"]
    else:
        payload["source"] = "prepared/" + source.name
    project = folder / "Paper.sciplot"
    start = time.monotonic()
    entry = op("propose", kind="create", figures=[payload], **({"paper": paper} if paper else {}))
    assert entry["layout_ok"]
    accepted = op("accept", proposal_id=entry["proposal_id"])
    before = sha(project)
    local.unlink()
    created = op("inspect", panel="Fig1a", full=True)
    assert created["generation"] == accepted["generation"] and created["revision"] == 0
    assert created["declaration"]["schema_version"] == created["figure_spec"]["schema_version"] == 4
    verify_data(case, created, rows)
    mid = time.monotonic()
    local.write_bytes(source.read_bytes())
    exported = op("deliver", tiff=True)
    assert exported["verified"] == 1
    root = Path(exported["delivery"])
    assert sha(root / "manifest.json") == exported["manifest_sha256"]
    result = json.loads((root / "manifest.json").read_bytes())["panels"]["Fig1a"]["evidence"]
    assert result["publication_qa"] == result["scientific_audit"] == "passed"
    assert result["scientific_hash"] == created["scientific_hash"]
    assert not result["warnings"], result["warnings"]
    assert sha(project) == before and sha(source) == sha(local)
    for key, digest in [("pdf", "pdf_sha256"), ("tiff", "tiff_300_sha256")]:
        assert sha(root / "figures" / ("Fig1a." + key)) == result[digest]
    return {
        "id": case["id"],
        "rule": req["rule_id"],
        "observations": sum(item["n"] for item in created["series"]),
        "input_sha256": sha(source),
        "domain": created["axes"][0]["scale"]["domain"],
        "axes": case["axes"],
        "pdf_sha256": result["pdf_sha256"],
        "tiff_sha256": result["tiff_300_sha256"],
        "width": created["width_mm"],
        "warnings": result["warnings"],
        "create_open_s": round(mid - start, 3),
        "render_s": round(time.monotonic() - mid, 3),
    }


def inspect_type(page, record):
    """Read embedded font programs, painted glyphs and physical baselines."""
    regular, italic = "ArialMT", "Arial-ItalicMT"
    fonts = page.get_fonts()
    assert fonts and all(page.parent.extract_font(f[0])[3] for f in fonts), fonts
    # PDF subset font names may carry a six-letter uppercase prefix (ISO 32000).
    assert all(re.sub(r"^[A-Z]{6}\+", "", f[3]) in {regular, italic} for f in fonts), fonts
    for trace in page.get_texttrace():
        for code, glyph, *_ in trace["chars"]:
            assert glyph > 0 or chr(code).isspace(), (code, glyph, trace["font"])
    text = page.get_text()
    assert not any(x in text for x in ("\ufffd", "\x00", "□", "⁻", r"\eta", "^{", "_{")), text
    spans = [
        (s, line["dir"])
        for block in page.get_text("dict")["blocks"]
        for line in block.get("lines", ())
        for s in line["spans"]
    ]
    evidence = record["typography"] = {"fonts": sorted({f[3] for f in fonts})}

    def find(fragment, font, *, script=False, direction=None):
        for s, vec in spans:
            match = s["text"] == fragment if script or font == italic else fragment in s["text"]
            if (
                match
                and s["font"] == font
                and (s["size"] < 5) == script
                and (direction is None or vec == direction)
            ):
                return s, vec
        raise AssertionError((fragment, font, direction, text))

    def check(base, child, base_font=regular, *, down=False, child_font=regular):
        parent, vec = find(base, base_font)
        mark, _ = find(child, child_font, script=True, direction=vec)
        # Use the normal of the local text baseline. Left axis and right
        # colour scale face in opposite directions.
        dx, dy = (v - u for u, v in zip(parent["origin"], mark["origin"], strict=True))
        height = dx * vec[1] - dy * vec[0]
        assert 0 < dx * vec[0] + dy * vec[1] <= 105
        assert height < -0.4 if down else height > 1.5, (height, parent, mark)
        assert 0.45 < mark["size"] / parent["size"] < 0.8
        evidence.setdefault("scripts", []).append(
            {
                "base": base,
                "mark": child,
                "offset_pt": round(height, 2),
                "base_pt": round(parent["size"], 2),
                "script_pt": round(mark["size"], 2),
            }
        )

    name = record["id"]
    if name in {"eta_tex", "freq_eta", "tts_eta"}:
        check("η", "*", italic)
        find("(Pa s)", regular)
        find("ω", italic)
        check("rad s", "−1")
    if name in {"slope_label", "slope_colorbar", "slope_profile", "slope_map"}:
        _, direction = find("S", italic)
        assert direction == (0, 1 if name in {"slope_colorbar", "slope_map"} else -1)
        check("decades mm", "−1")
    if name == "gradient_label":
        check("K mm", "−1")
    if name == "toughness":
        check("MJ m", "−3")
    if name == "subscript_label":
        check("T", "m", italic, down=True)
    if name in {"rheology_stress_relaxation", "relax_group"}:
        check("σ", "0", italic, down=True)
    if name in {"rheology_tts", "tts_eta"}:
        check("a", "T", italic, down=True, child_font=italic)
        find("ω", italic)
    if name == "crystal_fraction":
        assert find("Crystal mass fraction (%)", regular)[0]["text"] == "Crystal mass fraction (%)"
    if record["axes"][1].startswith(("E′", "E″", "G′", "G″")):
        find(record["axes"][1][0], italic)


def inspect_exports(root, record, sheets, index):
    folder = root / record["id"] / "delivery/figures"
    with pymupdf.open(folder / "Fig1a.pdf") as doc:
        assert len(doc) == 1
        page = doc[0]
        assert abs(page.rect.width * 25.4 / 72 - record["width"]) < 0.6
        raster = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY)
        image = Image.frombytes("L", (raster.width, raster.height), raster.samples)
        assert image.getextrema()[0] < 100 and image.getextrema()[1] == 255
        assert ImageStat.Stat(image).stddev[0] > 9
        inspect_type(page, record)
        if index % 12 == 0:
            sheets.new_page(width=4 * 290, height=3 * 252)
        target = sheets[-1]
        x, y = (index % 4) * 290, ((index % 12) // 4) * 252
        target.insert_text((x + 10, y + 13), record["id"], fontsize=10)
        target.show_pdf_page(pymupdf.Rect(x + 6, y + 20, x + 284, y + 247), doc, 0)
    with Image.open(folder / "Fig1a.tiff") as tif:
        assert tif.format == "TIFF" and all(abs(dpi - 300) < 1 for dpi in tif.info["dpi"])
        assert abs(tif.width - 2 * image.width) <= 6 and abs(tif.height - 2 * image.height) <= 6
        compare = tif.convert("L").resize(image.size, Image.Resampling.LANCZOS)
        assert ImageStat.Stat(compare).stddev[0] > 9
        # Native rasterization uses slightly different hinting than the PDF.
        delta = ImageStat.Stat(ImageChops.difference(image, compare)).mean[0]
        record["gray_delta"] = round(delta, 3)
        assert delta < 16, delta


def boundaries(root):
    directory = root / "concurrency"
    directory.mkdir()

    def op(action, ok=True, **values):
        return run(directory, "study", directory, request=dict(op=action, **values), ok=ok)

    op("init")
    sample = directory / "prepared/原始.tsv"
    sample.write_text("X\tY\n0\t0\n5\t2\n10\t3\n")
    p = directory / "Paper.sciplot"
    req = dict(rule_id="tensile_curve", source="prepared/原始.tsv", x="X", y="Y")

    def accept(entry, ok=True):
        return op("accept", ok, proposal_id=entry["proposal_id"])

    (directory / "prepared/b.tsv").write_bytes(sample.read_bytes())
    accept(
        op(
            "propose",
            kind="create",
            figures=[dict(req, name="Fig1a"), dict(req, name="Fig1b", source="prepared/b.tsv")],
        )
    )
    before = p.read_bytes()

    def inspect(name="Fig1a"):
        return op("inspect", panel=name, full=True)

    a, b = inspect(), inspect("Fig1b")
    entries = [
        op(
            "propose",
            kind="adjust",
            base_generation=a["generation"],
            edits={"Fig1a": {"panel.size": size}},
        )
        for size in ("90x55", "120x55")
    ]
    assert p.read_bytes() == before

    def race(entry):
        child = subprocess.run(
            [
                CLI,
                "study",
                directory,
                "--request",
                json.dumps(dict(op="accept", proposal_id=entry["proposal_id"])),
                "--json",
            ],
            cwd=directory,
            capture_output=True,
            env=dict(ENV, HOME=str(directory)),
            timeout=40,
        )
        reply = json.loads(child.stdout)
        assert reply["ok"] or reply["reason_code"] == "project_conflict", reply
        return reply["ok"]

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(race, entries)) == 1
    changed = inspect()
    assert changed["revision"] == 1 and changed["scientific_hash"] == a["scientific_hash"]
    sample.write_text("X\tY\n0\t0\n100\t12\n200\t15\n")
    revised = op(
        "propose",
        kind="revise",
        base_generation=changed["generation"],
        panel="Fig1a",
        prepared=dict(source=req["source"], x="X", y="Y"),
    )
    sample.write_text("X\tY\n0\t0\n100\t12\n200\t18\n")
    saved = p.read_bytes()
    accept(revised, False)
    assert p.read_bytes() == saved
    sample.write_text("X\tY\n0\t0\n100\t12\n200\t15\n")
    accept(revised)
    updated = inspect()
    assert updated["axes"][0]["scale"]["domain"][1] > 200
    assert updated["scientific_hash"] != changed["scientific_hash"]
    assert updated["series"][0]["marks"] == changed["series"][0]["marks"]
    sibling = inspect("Fig1b")
    assert dict(b, generation=sibling["generation"]) == sibling
    op("export", False, base_generation=a["generation"])
    old = p.read_bytes()
    for blob in (before[:-1], b'{"legacy":true}', before + b"x"):
        p.write_bytes(blob)
        op("brief", False)
        assert p.read_bytes() == blob
    p.write_bytes(old)
    for table in (
        "X,Y\n0,1\n-1,3\n",
        "X,Y\n0.1,2\n7,NaN\n",
        "X,Y\n1,2\n3,\n",
        "X (Hz),Y\n1,2\n3,5\n",
    ):
        (directory / "prepared/invalid.csv").write_text(table)
        op(
            "propose",
            False,
            kind="create",
            figures=[
                dict(req, name="Fig2a"),
                dict(
                    name="Fig2b",
                    source="prepared/invalid.csv",
                    rule_id="rheology_frequency_sweep",
                    x="X",
                    y="Y",
                    x_unit="rad/s",
                ),
            ],
        )
        assert p.read_bytes() == old
    assert inspect()["revision_token"] == updated["revision_token"]
    return {
        "concurrent_winners": 1,
        "unrelated_unchanged": True,
        "revision": updated["revision"],
        "repeat_presentation": updated["presentation_hash"],
        "invalid_tables_rejected": 4,
        "rejected_corrupt_or_old": 3,
    }


def main():
    if not __debug__:
        raise RuntimeError("Assertions must be enabled.")
    start = time.monotonic()
    cases = json.loads((DATA / "cases.json").read_bytes())
    CHECK.mkdir(parents=True, exist_ok=True)
    (CHECK / "result.json").unlink(missing_ok=True)
    installed = (APP / "INSTALL.json").exists()
    identity = (
        json.loads((APP / "INSTALL.json").read_bytes())
        if installed
        else dict(version=run(CHECK, "doctor")["version"], mode="development")
    )
    report = {"package": identity, "cases": [], "failures": []}
    with (
        TemporaryDirectory(prefix="sp-", dir=CHECK) as scratch,
        pymupdf.open() as sheets,
    ):
        work = Path(scratch)
        linked = work / "AI 技能链接"
        linked.symlink_to(APP / "skill", target_is_directory=True)
        probe = subprocess.run(
            [str(linked / "scripts/sciplot"), "doctor", "--json"],
            cwd=work,
            env={
                **ENV,
                "PYTHONPATH": str(work),
                "SCIPLOT_SOURCE_ROOT": str(work),
                "SCIPLOT_RUNTIME_REPO": str(work if installed else APP),
                "SCIPLOT_VEUSZ_ROOT": str(work if installed else APP / "third_party/veusz"),
            },
            capture_output=True,
            text=True,
            check=True,
            timeout=12,
        )
        report["linked_cli"] = json.loads(probe.stdout)
        info = run(work, "doctor")
        assert info == report["linked_cli"]
        assert info["status"] == "ready" and info["version"] == identity["version"]
        assert (
            Path(info["source"]) == APP / "src" and Path(info["veusz"]) == APP / "third_party/veusz"
        )
        rules = set(run(work, "rules")["rules"])
        assert rules == {case["figure"]["rule_id"] for case in cases}
        assert len(set(case["id"] for case in cases)) == len(cases)
        report["rules"] = len(rules)
        with ThreadPoolExecutor(3) as pool:
            futures = [pool.submit(exercise, case, work) for case in cases]
            for i, (case, future) in enumerate(zip(cases, futures, strict=True), 1):
                try:
                    row = future.result()
                    inspect_exports(work, row, sheets, len(report["cases"]))
                    report["cases"].append(row)
                except Exception as exc:
                    failure = {
                        "id": case["id"],
                        "error": repr(exc)[-1300:],
                        "line": traceback.extract_tb(exc.__traceback__)[-1].lineno,
                    }
                    print(failure, flush=True)
                    report["failures"].append(failure)
                if i % 10 == 0:
                    print(f"{i}/{len(cases)} checked", flush=True)
        if sheets.page_count:
            for n, sheet in enumerate(sheets, 1):
                sheet.get_pixmap(dpi=90).save(CHECK / f"sheet-{n}.png")
        try:
            report["safety"] = boundaries(work)
        except Exception as e:
            traceback.print_exc()
            report["failures"].append({"id": "safety", "error": repr(e)})
    report["seconds"] = round(time.monotonic() - start, 2)
    report["passed"] = len(report["cases"]) == len(cases) and not report["failures"]
    (CHECK / "result.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(
        "passed",
        len(report["cases"]),
        "of",
        len(cases),
        "failures",
        len(report["failures"]),
        report["seconds"],
        "s",
    )
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())
