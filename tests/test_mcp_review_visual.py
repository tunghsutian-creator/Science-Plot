"""Native review occurrences and selected PDF bytes have distinct authority."""

import base64
from hashlib import sha256

import anyio
import pytest

from sciplot_core.mcp_server import server
from sciplot_core.mcp_server.resources import ResourceStore


def _pdf(path, pages=1):
    import pymupdf

    with pymupdf.open() as doc:
        for i in range(pages):
            page = doc.new_page(width=320, height=220)
            page.insert_text((20, 70), f"Native evidence {i}", fontsize=33)
        doc.save(path)
    return sha256(path.read_bytes()).hexdigest()


def test_same_pdf_bytes_cannot_replace_two_selected_occurrences(tmp_path, monkeypatch):
    path = tmp_path / "held.pdf"
    digest = _pdf(path)
    original = path.read_bytes()
    items = [
        {"label": "Measure", "kind": "panel", "policy": policy, "panel_id": f"occ-{i}",
         "expected_page": {"project_id": "original", "page_id": "p", "revision": i},
         "panel_occurrence": {"source": {"kind": "archive_figure", "binding": {"revision": i}}, "crop": None},
         "exports": [{"format": "pdf", "path": str(path), "sha256": digest}]}
        for i, policy in enumerate(("exact", "current"))
    ]
    held = {"kind": "sciplot_paper", "status": "needs_review", "review_id": "held", "items": items}
    monkeypatch.setattr(server, "invoke_owner", lambda *_: held)

    async def scenario():
        adapter = server.Adapter("daily")
        reviewed = await adapter.call("sciplot_paper_inspect", {"paper": str(tmp_path)})
        assert not reviewed.is_error
        a, b = reviewed.structured_content["preview_resources"]
        assert a["uri"] == b["uri"] and a["sha256"] == b["sha256"] == digest
        assert a["visual_uri"] != b["visual_uri"]
        path.unlink()
        proofs = []
        for item in (a, b):
            proof = await adapter.call("sciplot_read_result", {"uri": item["visual_uri"]})
            assert not proof.is_error
            assert [piece.type for piece in proof.content] == ["text", "image"]
            assert proof.structured_content["pdf_sha256"] == digest
            facts = proof.structured_content["occurrence"]
            assert (facts["panel_id"], facts["policy"]) == (item["panel_id"], item["policy"])
            assert facts["expected_page"]["revision"] == item["position"] - 1
            assert facts["source"]["binding"]["revision"] == item["position"] - 1
            assert proof.structured_content["pixel_dimensions"] == [534, 367]
            proofs.append(proof)
        assert proofs[0].structured_content["content_image_uri"] == proofs[1].structured_content["content_image_uri"]
        assert adapter.resources.get(a["uri"]).data == original
        assert proofs[0].content[1].data == proofs[1].content[1].data
        assert base64.b64decode(proofs[0].content[1].data).startswith(b"\x89PNG\r\n\x1a\n")
        raw = await adapter.call("sciplot_read_result", {"uri": a["uri"]})
        assert raw.is_error and raw.structured_content["error"]["code"] == "select_review_visual"
        cold = await server.Adapter("daily").call("sciplot_read_result", {"uri": a["visual_uri"]})
        assert cold.is_error and cold.structured_content["error"]["code"] == "unknown_resource"

    anyio.run(scenario)


@pytest.mark.parametrize("pages", [0, 2])
def test_invalid_or_ambiguous_review_page_never_returns_pixels(tmp_path, pages):
    path = tmp_path / "sealed.pdf"
    if pages == 0:
        path.write_bytes(b"%PDF-1.7\nnot a decodable PDF")
        digest = sha256(path.read_bytes()).hexdigest()
    else:
        digest = _pdf(path, pages)
    adapter = server.Adapter("daily")
    _, visual = adapter.resources.add_review_visual(path, expected_sha256=digest, occurrence={"position": 1})

    async def scenario():
        outcome = await adapter.call("sciplot_read_result", {"uri": visual.uri})
        assert outcome.is_error and outcome.structured_content["error"]["code"] == "review_visual_unavailable"
        assert all(piece.type != "image" for piece in outcome.content)

    anyio.run(scenario)


def test_visual_receipt_with_evicted_pdf_does_not_probe_paths(tmp_path):
    path = tmp_path / "sealed.pdf"
    digest = _pdf(path)
    adapter = server.Adapter("daily")
    adapter.resources = ResourceStore(byte_limit=len(path.read_bytes()) + 700)
    original, visual = adapter.resources.add_review_visual(path, expected_sha256=digest, occurrence={"position": 1})
    adapter.resources.add("unrelated", "application/json", b"0" * 720)
    assert adapter.resources.get(visual.uri) == visual
    assert visual.uri not in {entry.uri for entry in adapter.resources.list()}

    async def scenario():
        absent = await adapter.call("sciplot_read_result", {"uri": visual.uri})
        assert absent.is_error and absent.structured_content["error"]["code"] == "unknown_resource"
        assert all(piece.type != "image" for piece in absent.content)
        assert original.uri not in {entry.uri for entry in adapter.resources.list()}
        assert path.is_file()

    anyio.run(scenario)


def test_last_rows_are_not_returned_with_dead_links(tmp_path, monkeypatch):
    pdfs = [tmp_path / f'preview-{i}.pdf' for i in range(2)]
    import pymupdf

    for p in pdfs:
        with pymupdf.open() as d:
            page = d.new_page(width=320, height=220)
            page.insert_text((20, 70), p.stem, fontsize=33)
            d.save(p)
    items = [{"label": p.stem, "kind": "panel", "policy": "exact", "panel_id": p.stem,
              "expected_page": {"page_id": "p"}, "exports": [
                  {"format": "pdf", "path": str(p), "sha256": sha256(p.read_bytes()).hexdigest()}]}
             for p in pdfs]
    held = {"kind": "sciplot_paper", "status": "needs_review", "review_id": "held", "items": items}
    monkeypatch.setattr(server, "invoke_owner", lambda *_: held)

    async def scenario():
        adapter = server.Adapter("daily")
        adapter.resources = ResourceStore(byte_limit=max(p.stat().st_size for p in pdfs) + 800)
        reviewed = await adapter.call("sciplot_paper_inspect", {"paper": str(tmp_path)})
        a, b = reviewed.structured_content["preview_resources"]
        assert "uri" not in a and "visual_uri" not in a
        assert a["visual_unavailable"]["code"] == "review_preview_capacity"
        assert {str(i.uri) for i in reviewed.content if i.type == "resource_link"} == {b["uri"]}
        for _ in range(2):
            pixels = await adapter.call("sciplot_read_result", {"uri": b["visual_uri"]})
            assert not pixels.is_error and any(p.type == "image" for p in pixels.content)
            assert pixels.structured_content["content_image_unavailable"] == "review_derivative_capacity"
            assert "content_image_uri" not in pixels.structured_content
            assert adapter.resources.get(b["uri"]).data == pdfs[-1].read_bytes()

    anyio.run(scenario)


def test_pdf_at_exact_capacity_remains_addressable_without_advertising_visual(tmp_path, monkeypatch):
    import pymupdf

    path = tmp_path / "near-limit.pdf"
    limit = 32 * 1024 * 1024
    with pymupdf.open() as doc:
        page = doc.new_page(width=250, height=180)
        page.insert_text((12, 38), "Selected review")
        xref = page.get_contents()[0]
        text = doc.xref_stream(xref)
        filler = limit - 2000
        doc.update_stream(xref, text + b"\n%" + b"x" * filler + b"\n", compress=False)
        filler += limit - len(doc.tobytes(deflate=False)) - 85
        doc.update_stream(xref, text + b"\n%" + b"x" * filler + b"\n", compress=False)
        raw = doc.tobytes(deflate=False)
    assert limit - 100 < len(raw) <= limit
    path.write_bytes(raw)
    digest = sha256(raw).hexdigest()
    item = {"label": "Exact size", "kind": "panel", "policy": "exact", "panel_id": "large",
            "expected_page": {"page_id": "p"}, "exports": [
                {"format": "pdf", "path": str(path), "sha256": digest}]}
    monkeypatch.setattr(server, "invoke_owner", lambda *_: {
        "kind": "sciplot_paper", "status": "needs_review", "review_id": "held", "items": [item]})

    async def scenario():
        adapter = server.Adapter("daily")
        for _ in range(2):
            result = await adapter.call("sciplot_paper_inspect", {"paper": str(tmp_path)})
            [preview] = result.structured_content["preview_resources"]
            assert not result.is_error and adapter.resources.get(preview["uri"]).data == raw
            assert "visual_uri" not in preview and preview["visual_unavailable"]["code"] == "review_preview_capacity"
            assert len(adapter.resources.list()) == 1

    anyio.run(scenario)
