"""Preview reuse must preserve full validation even for warm, identical content."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import sys
from threading import Event
from urllib.parse import quote

from PIL import Image
import pytest

from sciplot_core.study import handle, local, preview
from test_local_study import call, running


@pytest.fixture
def study(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    path = source / "figure.png"
    Image.new("RGB", (40, 20), "red").save(path)
    (source / "copy.png").write_bytes(path.read_bytes())
    (source / "mismatch.pdf").write_bytes(path.read_bytes())
    folder = tmp_path / "project"
    handle(
        folder,
        dict(
            op="init",
            title="Preview",
            roots={"A": str(source)},
            topics={"测试": {"summary": "合成图片"}},
        ),
    )
    return folder, path


def thumb(server, key="A/figure.png"):
    return call(server, "preview/" + quote(key, safe=""))


def test_reuse_verified_content_only_within_server(study, monkeypatch):
    folder, path = study
    original = preview.render
    expected = original(path.read_bytes(), ".png")
    calls = []

    def count(raw, suffix):
        calls.append(suffix)
        return original(raw, suffix)

    monkeypatch.setattr(preview, "render", count)
    with running(folder) as server:
        for key in ("A/figure.png", "A/copy.png", "A/figure.png"):
            status, headers, result = thumb(server, key)
            assert status == 200 and headers.get_content_type() == "image/png"
            assert result == expected
        assert calls == [".png"]
        for _ in range(2):
            assert thumb(server, "A/mismatch.pdf")[0] == 400
        assert calls == [".png", ".pdf", ".pdf"]
        assert call(server, "file/source/A%2Ffigure.png")[2] == path.read_bytes()
    assert not server.previews._items and not server.previews._size
    with running(folder) as other:
        assert thumb(other)[2] == expected
    assert calls == [".png", ".pdf", ".pdf", ".png"]


def test_stale_or_unsafe_source_cannot_use_warm_preview(study):
    folder, path = study
    with running(folder) as server:
        red = thumb(server)[2]
        Image.new("RGB", (40, 20), "blue").save(path)
        assert thumb(server)[0] == 400
        handle(folder, {"op": "sync"})
        assert thumb(server)[2] == preview.render(path.read_bytes(), ".png") != red
        assert thumb(server, "A/copy.png")[2] == red
        path.unlink()
        assert thumb(server)[0] == 404
        path.symlink_to(path.with_name("copy.png"))
        assert thumb(server)[0] >= 400


def test_archive_is_reverified_even_after_cache_hit(study):
    folder, path = study
    receipt = handle(
        folder,
        dict(
            op="archive",
            generation=handle(folder, dict(op="sync"))["generation"],
            topic="测试",
            summary="预览",
            files=[str(path)],
        ),
    )["receipt"]
    key = receipt["files"][0]["path"]
    with running(folder) as server:
        original = thumb(server)[2]
        assert thumb(server, key)[2] == original
        (folder / key).write_bytes(b"changed")
        assert thumb(server, key)[0] >= 400


@pytest.mark.skipif(sys.platform != "darwin", reason="CoreGraphics renderer")
def test_pdf_reopens_match_original_render(study, monkeypatch):
    import pymupdf

    folder, path = study
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=120)
        page.draw_rect((10, 20, 40, 80), fill=(0, 0, 1))
        raw = doc.tobytes()
    path.with_suffix(".pdf").write_bytes(raw)
    handle(folder, dict(op="sync"))
    expected = preview.render(raw, ".pdf")
    with running(folder) as server:
        assert thumb(server, "A/figure.pdf")[2] == expected
        monkeypatch.setattr(
            preview, "render", lambda *_: pytest.fail("PDF rendered twice")
        )
        assert thumb(server, "A/figure.pdf")[2] == expected
        assert Image.open(BytesIO(expected)).size == (2000, 1000)


@pytest.mark.parametrize("limits", [dict(max_bytes=4), dict(max_entries=2)])
def test_lru_memory_and_count_limits(limits, monkeypatch):
    cache = local._PreviewCache(**limits)
    calls = []

    def render(raw, suffix):
        calls.append(raw)
        return raw * 2

    monkeypatch.setattr(preview, "render", render)
    for data in (b"a", b"b", b"a", b"c", b"a", b"b"):
        assert cache.render(data, ".png") == data * 2
    assert calls == [b"a", b"b", b"c", b"b"]
    with pytest.raises(ValueError, match="已变动"):
        cache.render(b"b", ".png", expected="0" * 64)
    if "max_bytes" in limits:
        for _ in range(2):
            assert cache.render(b"huge", ".png") == b"hugehuge"
        assert calls[-2:] == [b"huge"] * 2
        assert cache._size == 4


def test_concurrent_requests_share_work_without_delaying_unrelated_hits(monkeypatch):
    cache = local._PreviewCache()
    active, finish = Event(), Event()
    calls = []

    def render(raw, suffix):
        calls.append(raw)
        if raw == b"cold":
            active.set()
            assert finish.wait(4)
        return raw * 2

    monkeypatch.setattr(preview, "render", render)
    cache.render(b"warm", ".png")
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(cache.render, b"cold", ".png")
        try:
            assert active.wait(2)
            second = pool.submit(cache.render, b"cold", ".png")
            warm = pool.submit(cache.render, b"warm", ".png")
            assert warm.result(timeout=2) == b"warmwarm"
        finally:
            finish.set()
        assert first.result() == second.result() == b"coldcold"
    assert calls == [b"warm", b"cold"]


def test_close_during_render_never_repopulates_cache(monkeypatch):
    cache = local._PreviewCache()
    active, finish = Event(), Event()

    def render(raw, suffix):
        active.set()
        assert finish.wait(4)
        return b"png"

    monkeypatch.setattr(preview, "render", render)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(cache.render, b"cold", ".png")
        try:
            assert active.wait(2)
            cache.close()
        finally:
            finish.set()
        assert pending.result() == b"png"
    assert not cache._items and not cache._size
