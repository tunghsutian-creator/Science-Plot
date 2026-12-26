"""Review exact candidate PDFs through the managed process and both MCP paths."""

from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from random import Random

from PIL import Image
import pymupdf
import pytest

from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import Study, handle, mcp, mcp_results, proposals
from sciplot_core.foundation.strict_json import encode_json_line


def pdf(w, h, color=(1, 0, 0), pages=1):
    with pymupdf.open() as doc:
        for _ in range(pages):
            page = doc.new_page(width=w * 72 / 25.4, height=h * 72 / 25.4)
            page.draw_rect((0, 0, page.rect.width, page.rect.height), color=None, fill=color)
        return doc.tobytes()


def check_png(raw, info):
    image = Image.open(BytesIO(raw))
    assert image.format == "PNG"
    assert image.size == (info["width_px"], info["height_px"])
    assert max(image.size) <= 1024
    assert info["dpi"] == 150 and image.info["dpi"] == pytest.approx((150, 150), abs=0.02)
    assert 0 < info["scale"] <= 1
    return image.convert("RGB")


def test_managed_contact_sheet_physical_content_and_frame():
    red, blue = pdf(60, 55), pdf(90, 55, color=(0, 0, 1))
    with Renderer() as worker:
        raw, info = worker.contact_sheet([("Small", red, 60, 55), ("Wide", blue, 90, 55)])
    image = check_png(raw, info)
    assert info["scale"] == 1 and info["panels"] == ["Small", "Wide"]
    assert len(raw) < 45000
    for i, (label, expected, color) in enumerate(
        [("Small", [354, 325], (255, 0, 0)), ("Wide", [531, 325], (0, 0, 255))]
    ):
        x, y, w, h = info["boxes_px"][label]
        assert [w, h] == expected and x >= 2 and y >= 12
        assert image.getpixel((x + w // 2, y + h // 2)) == color
        assert image.getpixel((x, y)) == color and image.getpixel((x + w - 1, y + h - 1)) == color
        assert (
            image.getpixel((x - 1, y + h // 2))
            == image.getpixel((x - 2, y + h // 2))
            != (255, 255, 255)
        )
        assert image.crop((x, 0, x + w, y - 2)).convert("L").getextrema()[0] < 170
        if i:
            assert x >= 354 + 4


def test_common_reduction_for_six_mixed_pages_and_overwide_single():
    with Renderer() as worker:
        for widths, mm in (([195], 85), ([120, 90, 120, 90, 60, 120], 85), ([90] * 4, 112.5)):
            items = [(f"Fig{i}", pdf(w, mm), w, mm) for i, w in enumerate(widths)]
            raw, info = worker.contact_sheet(items)
            image = check_png(raw, info)
            assert 1018 <= max(image.size) <= 1024 and info["scale"] < 1
            seen = []
            for name, _, width, height in items:
                x, y, w, h = info["boxes_px"][name]
                assert 0 <= x < x + w <= image.width and 0 <= y < y + h <= image.height
                assert w == round(width * 150 / 25.4 * info["scale"])
                assert h == round(height * 150 / 25.4 * info["scale"])
                assert all(
                    x + w <= left or x >= right or y + h <= top or y >= bottom
                    for left, top, right, bottom in seen
                )
                seen.append((x, y, x + w, y + h))


def test_dense_contact_sheet_fits_mcp_wire_budget():
    # Deterministic high entropy, even where zlib has nothing to compress.
    with pymupdf.open() as doc:
        page = doc.new_page(width=172 * 72 / 25.4, height=172 * 72 / 25.4)
        pixels = Random(170).randbytes(3 * 1024 * 1024)
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, 1024, 1024, pixels, False)
        page.insert_image(page.rect, pixmap=pixmap)
        candidate = doc.tobytes()
    with Renderer() as worker:
        raw, info = worker.contact_sheet([("Dense", candidate, 172, 172)])
    check_png(raw, info)
    assert info["palette_colors"] == 16
    assert len(raw) * 4 / 3 < mcp_results.BUDGET - 4096


def test_oversized_proposal_summary_preserves_preview_and_completion():
    info = dict(panels=["A"], scale=0.75, total_panels=7)
    result = mcp_results.answer(
        dict(proposal_id="f" * 32, status="pending", preview=info, locked_panels=["z" * 520_000])
    )
    block = dict(type="image", mimeType="image/png", data="A" * 50_000)
    result["content"].append(block)
    assert len(encode_json_line(result)) >= mcp_results.BUDGET
    reply = mcp_results.bounded(result, "propose", None, paper="paper")
    assert len(encode_json_line(reply)) < mcp_results.BUDGET
    assert reply["content"][-1] == block
    data = reply["structuredContent"]
    assert data["completed"] and data["proposal_id"] == "f" * 32 and data["preview"] == info


def test_reject_wrong_pdf_size_multipage_and_bad_counts():
    item = ("A", pdf(60, 55), 60, 55)
    with Renderer() as worker:
        for items in (
            [],
            [item, item],
            [(str(i), *item[1:]) for i in range(7)],
            [("X", item[1], 90, 55)],
            [("X", pdf(60, 55, pages=2), 60, 55)],
        ):
            with pytest.raises(ValueError):
                worker.contact_sheet(items)


def snapshot(root):
    return {
        str(f.relative_to(root)): (f.stat().st_mtime_ns, sha256(f.read_bytes()).digest())
        for f in root.rglob("*")
        if f.is_file()
    }


def call(root, worker, tool, **args):
    return mcp.call(
        None, worker, dict(name="sciplot_" + tool, arguments=dict(paper=str(root), **args))
    )


def figures(root, count=2):
    handle(root, dict(op="init"))
    (root / "prepared/in.csv").write_text("Time (s),Signal (mV)\n0,1\n1,4\n2,3\n3,6\n4,5\n")
    return [
        dict(
            name=f"Fig{i + 1}",
            rule_id="ordinary_xy",
            source="prepared/in.csv",
            x=0,
            y=1,
            marks="line",
            panel_size="90x55" if i % 2 else "60x55",
        )
        for i in range(count)
    ]


def decode(result):
    assert not result["isError"], result
    assert len(encode_json_line(result)) < 2**20
    assert [c["type"] for c in result["content"]] == ["text", "image"]
    image = result["content"][-1]
    assert image["mimeType"] == "image/png"
    info = result["structuredContent"]["preview"]
    raw = b64decode(image["data"], validate=True)
    check_png(raw, info)
    return raw, info


@pytest.mark.usefixtures("study_home")
def test_contract_default_zero_work_and_repeatable_read_only_preview(tmp_path, monkeypatch):
    tools = {t["name"]: t for t in mcp.TOOLS}
    assert tools["sciplot_proposal_preview"]["annotations"]["readOnlyHint"]
    prop = tools["sciplot_study_propose"]["inputSchema"]["properties"]["return_preview"]
    assert prop["type"] == "boolean" and prop["default"] is False
    rows = figures(tmp_path)
    jobs = []
    with Renderer() as worker:
        submit = worker.pdf_job

        def trace(op, *args, **kwargs):
            jobs.append(op)
            return submit(op, *args, **kwargs)

        monkeypatch.setattr(worker, "pdf_job", trace)

        def propose(**kw):
            return call(tmp_path, worker, "study_propose", kind="create", figures=rows, **kw)

        for result in (propose(), propose(return_preview=False)):
            assert not result["isError"] and [b["type"] for b in result["content"]] == ["text"]
            assert (
                "preview" not in result["structuredContent"]
                and "preview" not in result["content"][0]["text"]
            )
            assert "contact_sheet" not in jobs
        result = propose(return_preview=True)
        image, info = decode(result)
        assert jobs.count("contact_sheet") == 1
        assert info["panels"] == ["Fig1", "Fig2"] and info["scale"] == 1
        assert len(image) < 45000
        key = result["structuredContent"]["proposal_id"]
        study = Study(tmp_path)
        record = proposals.load(study, key)
        assert "return_preview" not in record and "preview" not in record
        assert not study.file.exists() and record["status"] == "pending"
        (tmp_path / "prepared/in.csv").unlink()  # No replot or rescan.
        before = snapshot(tmp_path), snapshot(Path.home())

        def fetch(**args):
            return call(tmp_path, worker, "proposal_preview", proposal_id=key, **args)

        assert decode(fetch()) == (image, info)
        assert decode(fetch(panels=None)) == (image, info)
        single, meta = decode(fetch(panels=["Fig2"]))
        assert meta["panels"] == ["Fig2"] and meta["boxes_px"]["Fig2"][2:] == [531, 325]
        assert single != image
        assert decode(fetch(panels=["Fig2", "Fig1"]))[1]["panels"] == ["Fig2", "Fig1"]
        for bad in (["Unknown"], ["../Fig1"]):
            assert fetch(panels=bad)["isError"]
        assert before == (snapshot(tmp_path), snapshot(Path.home()))
        target = (
            study.proposals
            / key
            / "figures"
            / (Path(record["panels"]["Fig1"]["after_png"]).stem + ".pdf")
        )
        target.write_bytes(target.read_bytes() + b"changed")
        assert fetch()["isError"] and decode(fetch(panels=["Fig2"]))[0] == single


@pytest.mark.usefixtures("study_home")
def test_first_six_and_selection_guards(tmp_path):
    rows = figures(tmp_path, 7)
    with Renderer() as worker:
        result = call(
            tmp_path, worker, "study_propose", kind="create", figures=rows, return_preview=True
        )
        _, info = decode(result)
        assert info["panels"] == [r["name"] for r in rows[:6]] and info["total_panels"] == 7
        assert '"total_panels":7' in result["content"][0]["text"]
        key = result["structuredContent"]["proposal_id"]
        args = dict(proposal_id=key)
        assert decode(call(tmp_path, worker, "proposal_preview", **args, panels=["Fig7"]))[1][
            "panels"
        ] == ["Fig7"]
        for bad in ([], ["Fig1"] * 2, ["X"] * 7, "Fig1", [1]):
            with pytest.raises(ValueError):
                call(tmp_path, worker, "proposal_preview", **args, panels=bad)
        handle(tmp_path, dict(op="reject", proposal_id=key, reason="test"))
        assert call(tmp_path, worker, "proposal_preview", **args)["isError"]


@pytest.mark.usefixtures("study_home")
def test_no_candidate_pdf_has_a_useful_receipt(tmp_path):
    rows = figures(tmp_path, 1)
    with Renderer() as worker:
        result = call(tmp_path, worker, "study_propose", kind="create", figures=rows)
        key = result["structuredContent"]["proposal_id"]
        handle(tmp_path, dict(op="accept", proposal_id=key), renderer=worker)
        assert call(tmp_path, worker, "proposal_preview", proposal_id=key)["isError"]
        removal = call(
            tmp_path, worker, "study_propose", kind="remove", panels=["Fig1"], return_preview=True
        )
        data = removal["structuredContent"]
        assert not removal["isError"] and data["status"] == "pending"
        assert "no candidate" in data["preview_error"] and len(removal["content"]) == 1
        assert call(tmp_path, worker, "proposal_preview", proposal_id=data["proposal_id"])[
            "isError"
        ]


@pytest.mark.usefixtures("study_home")
def test_failed_optional_render_keeps_the_pending_proposal(tmp_path, monkeypatch):
    rows = figures(tmp_path, 1)

    def fail(*args, **kwargs):
        raise ValueError("Preview unavailable")

    with Renderer() as worker:
        monkeypatch.setattr(worker, "contact_sheet", fail)
        result = call(
            tmp_path, worker, "study_propose", kind="create", figures=rows, return_preview=True
        )
        assert not result["isError"] and len(result["content"]) == 1
        data = result["structuredContent"]
        assert data["status"] == "pending" and "preview_error" in data
        assert [data["proposal_id"]] == [
            p["proposal_id"] for p in proposals.listing(Study(tmp_path), pending=True)
        ]
