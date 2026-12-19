"""The study page embeds data as text and only links local passive files."""

import json
from base64 import b64encode
from hashlib import sha256
from html import escape

from sciplot_core.study.view import render


def study(root):
    return dict(
        title="合成样品",
        roots={"raw": str(root)},
        files={},
        generation="v1",
        updated="2026-01-01",
        command="sciplot study refresh",
        topics={},
        history=[],
    )


def payload(page):
    return json.loads(page.split('id="index">')[1].split("</script>")[0])


def test_view_escapes_data_and_keeps_workflow(tmp_path):
    unsafe = '</script><img src=x onerror="alert(1)"> & $command'
    root = tmp_path / "原始"
    root.mkdir()
    src = root / "A #1%.csv"
    src.touch()
    key = f"raw/{src.name}"
    receipt = tmp_path / "回执.md"
    receipt.touch()
    data = study(root)
    data.update(title=unsafe, command=f"copy '{unsafe}'")
    data["files"][key] = dict(
        size=0, mtime_ns=0, sample="待认领", category="仪器", figure="5a", note=unsafe
    )
    data["topics"]["测试"] = dict(summary=unsafe, sources=[key], stale=[key])
    data["pending"] = [key]
    data["history"].append(
        dict(
            topic="测试",
            summary=unsafe,
            next="复核",
            path=receipt.name,
            at="2026-01-01",
            files=[dict(path="原始/" + src.name), dict(path="../outside.csv")],
        )
    )
    page = render(tmp_path, data)
    assert escape(unsafe) in page and unsafe not in page
    assert str(tmp_path / "AGENTS.md") in page and escape(data["command"]) in page
    assert "innerHTML" not in page and "default-src 'none'" in page
    script = page.split("<script>")[1].split("</script>")[0]
    digest = b64encode(sha256(script.encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in page
    view = payload(page)
    assert view["topics"] == data["topics"]
    assert view["pending"] == [key] and "历史摘要（来源待核）" in page
    assert view["history"][0]["location"]["url"] == receipt.resolve().as_uri()
    attachments = view["history"][0]["files"]
    assert attachments[0]["location"]["url"] == src.resolve().as_uri()
    assert not attachments[1]["location"]
    row = view["files"][0]
    assert row["note"] == unsafe
    assert row["tags"] == dict(sample="待认领", figure="5a", category="仪器")
    assert row["location"]["url"] == src.resolve().as_uri()


def test_view_omits_unsafe_links(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    data = study(root)
    assert payload(render(tmp_path, data))["files"] == []
    other = tmp_path / "outside.csv"
    other.touch()
    (root / "link.csv").symlink_to(other)
    for name in ("bad.command", "page.html", "image.svg", "run.py", "exec.txt"):
        (root / name).touch()
        data["files"][f"raw/{name}"] = {}
    (root / "exec.txt").chmod(0o755)
    for name in ("link.csv", "../outside.csv", str(other), "missing.pdf"):
        data["files"][f"raw/{name}"] = {}
    data["history"].append(dict(path="../outside.csv"))
    view = payload(render(root, data))
    assert not any("url" in item["location"] for item in view["files"])
    assert not view["history"][0]["location"]
    assert view["files"][0]["location"]["path"] == str((root / "bad.command").resolve())
