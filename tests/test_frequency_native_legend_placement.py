"""The native key uses the authored packing without changing measured frequency layers."""

from pathlib import Path
import json

import pymupdf
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.house_guides import legend_nodes
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_engine.managed_state import resolved_ir
from sciplot_core.plot_ir.figure_document import figure_spec, store_spec
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.veusz_worker.managed import render_panel_pdf
from test_frequency_selected_handoff import _cli, frequency_contributor_originals


def _originals(root: Path) -> None:
    first, _ = frequency_contributor_originals(root)
    header, rest = first.read_text(encoding="utf-16").split("Test:\tSample\n\n", 1)
    block = rest.split("\nResult:", 1)[0].replace("210", "160")
    for old in root.glob("*.csv"):
        old.unlink()
    for i, key in enumerate("ABCDEFGH"):
        lines = block.splitlines()
        for index, row in enumerate(lines):
            cells = row.split("\t")
            if len(cells) == 12 and cells[1].isdigit():
                index0 = int(cells[1]) - 1
                storage, loss = (500 + index0) * (i + 1), 30 + index0
                cells[4:7] = map(str, (storage, loss, loss / storage))
                lines[index] = "\t".join(cells)
        source = root / f"run-{key}.csv"
        source.write_text(header + f"Test:\tSpecimen {key}\n\n" + "\n".join(lines) + "\n", encoding="utf-16")


def _labels(pdf, names, frame):
    mm_to_pt = 72 / 25.4
    x, y, w, h = frame
    allowed = pymupdf.Rect(x * mm_to_pt, y * mm_to_pt, (x + w) * mm_to_pt, (y + h) * mm_to_pt)
    with pymupdf.open(pdf) as doc:
        page, = doc
        assert page.get_drawings() and not page.get_images()
        spans = [s for block in page.get_text("dict")["blocks"] for line in block.get("lines", ())
                 for s in line["spans"] if s["text"].strip() in names]
        assert sorted(s["text"].strip() for s in spans) == sorted(names)
        assert all(allowed.contains(pymupdf.Rect(s["bbox"])) for s in spans)
        return spans


@pytest.mark.comprehensive
def test_frequency_key_uses_the_existing_native_corner_only_when_needed(tmp_path, capsys):
    raw = tmp_path / "scientific originals"
    _originals(raw)
    archive = tmp_path / "study.sciplot"
    suite = _cli(capsys, "task", "create", raw, "--rule", "rheology_frequency_sweep", "--project-file",
                 archive, "--task-dir", tmp_path / "task", "--full")["result"]
    figure, = [item["plot_id"] for item in suite["figures"] if item["figure_id"] == "loss_factor_vs_frequency"]
    raw.rename(tmp_path / "offline originals")
    seal = file_sha256(archive)
    with project_file_figure(archive, figure, logical=True) as (_, owner, observed):
        root = owner.attachment.root
        with repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES), owner.query_scope(root):
            baseline = resolved_ir(root, observed)

            def resolve(count, *, width, columns, location="inside-best", labels=()):
                spec = figure_spec(observed)
                spec["layout"]["width_mm"] = width
                spec["guides"][0].update(columns=columns, location=location)
                layers = spec["views"][0]["layers"]
                for i, layer in enumerate(layers):
                    layer["legend"]["visible"] = i < count
                    if labels and i < count:
                        layer["legend"]["label"] = labels[i]
                return resolved_ir(root, store_spec(observed, spec))

            def paint(tag, ir):
                guide, = ir["guides"]
                key, *providers = legend_nodes(guide, ir)
                names = [entry["label"] for entry in guide["entries"]]
                settings = key["settings"]
                assert settings["columns"] == guide["columns"]
                assert [p["settings"]["key"] for p in providers] == names
                assert all(p["settings"]["xData"] == p["settings"]["yData"] == [] and
                           not p["settings"]["PlotLine/hide"] and p["settings"]["marker"] != "none" for p in providers)
                assert ir["datasets"] == baseline["datasets"] and ir["scientific_hash"] == baseline["scientific_hash"]
                path, pdf = tmp_path / f"{tag}.plotir.json", tmp_path / f"{tag}.pdf"
                path.write_text(json.dumps(ir), encoding="utf-8")
                receipt = render_panel_pdf(path, pdf)
                assert receipt["pdf_sha256"] == file_sha256(pdf) and receipt["scientific_hash"] == baseline["scientific_hash"]
                assert receipt["scientific_audit"]["status"] == receipt["publication_qa"]["status"] == "passed"
                spans = _labels(pdf, names, ir["layout"]["panels"][0]["plot_mm"])
                return settings, spans

            guide, = baseline["guides"]
            # Current log plots use the measured frame for an overflowing
            # eight-entry key. V1 archives keep their original anchor.
            assert len(guide["entries"]) == 8 and "position_fraction" not in guide
            legacy = figure_spec(observed)
            legacy["domain_semantics"] = "current_view_v1"
            old = resolved_ir(root, store_spec(observed, legacy))
            assert "position_fraction" in old["guides"][0]
            settings, _ = paint("default-eight", baseline)
            assert settings["horzPosn"] == ("left" if guide["location"].endswith("left") else "right")
            assert settings["vertPosn"] == ("top" if guide["location"].startswith("top") else "bottom")
            observed_manual = []
            for n, width, columns in ((1, 60, 1), (2, 68, 1), (3, 86, 2), (4, 114, 2)):
                ir = resolve(n, width=width, columns=columns)
                settings, spans = paint(f"fit-{n}", ir)
                assert len(spans) == n
                if settings["horzPosn"] == "manual":
                    assert [settings["horzManual"], settings["vertManual"]] == ir["guides"][0]["position_fraction"]
                    observed_manual.append(n)
            assert observed_manual, "A valid automatic manual anchor must not be replaced universally."

            long_names = tuple(f"Condition {key} " + "W" * 13 for key in "ABCD")
            corners = resolve(4, width=165, columns=2, location="top-left", labels=long_names)
            settings, spans = paint("authored-corner", corners)
            assert "position_fraction" not in corners["guides"][0]
            assert (settings["horzPosn"], settings["vertPosn"]) == ("left", "top")
            assert {s["text"].strip() for s in spans} == set(long_names)
            assert len({round(s["bbox"][1], 2) for s in spans}) == 2

            unfit = resolve(4, width=97, columns=2, labels=long_names)
            window = tmp_path / "unfit.json"
            window.write_text(json.dumps(unfit), encoding="utf-8")
            unpublished = tmp_path / "must-not-appear.pdf"
            with pytest.raises(DocumentError) as rejected:
                render_panel_pdf(window, unpublished)
            assert rejected.value.reason_code == "publication_qa_failed"
            facts = rejected.value.repair
            assert facts["native_stage"] == "publication_qa" and facts["scientific_audit_status"] == "passed"
            assert not facts["canonical_document_published"] and not unpublished.exists()
            # A glyph that leaves both the plot frame and the page has two
            # independent QA findings. Compare their actual geometry.
            issues = facts["issues"]
            legend = [issue for issue in issues if issue["code"] == "legend_outside_allowed_bounds"]
            canvas = [issue for issue in issues if issue["code"] == "text_outside_canvas"]
            assert legend and len(legend) + len(canvas) == len(issues)
            assert {issue["semantic_id"] for issue in issues} == {unfit["guides"][0]["id"]}
            frame = unfit["layout"]["panels"][0]["plot_mm"]
            assert frame[2] == 78.5
            assert all(issue["allowed_bounds_mm"] == frame for issue in legend)
            # This top-right key overflows to the left. Both comparisons use
            # publication QA's 0.30 mm tolerance at the two physical edges.
            assert all(issue["bounds_mm"][0] < frame[0] - 0.30 for issue in legend)
            assert sorted(issue["bounds_mm"] for issue in canvas) == sorted(
                issue["bounds_mm"] for issue in legend if issue["bounds_mm"][0] < -0.30)
    assert file_sha256(archive) == seal
