"""Private loopback redraw sessions using only disposable synthetic data."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from threading import Barrier
from urllib.parse import quote

from PIL import Image
import pytest

from sciplot_core.study import archive, handle, local, panelart
from test_study_live import next_frame, request, running
from test_study_local_selection import fingerprint, post
from test_study_plotdata import FULL, SPEC, commit, run, start
from test_study_view import payload as page_data


def _png(color):
    with BytesIO() as stream:
        Image.new("RGB", (5, 4), color).save(stream, format="PNG")
        return stream.getvalue()


def _project(root, *, original=False, note="", second=None):
    handle(root, dict(op="init", title="Test"))
    (root / "收件箱/raw.csv").write_text("synthetic")
    key = "收件箱/picture.png"
    if original:
        (root / key).write_bytes(_png("white"))
    run(root, "update", topic="拉伸", summary="测试", sources=["收件箱/raw.csv"])
    table = start(root)
    if second:
        table.with_name("other.csv").write_text(second)
        specs = [SPEC, dict(SPEC, file="other.csv", series="B")]
        run(root, "finish", status="done", summary="测试", plot_data=specs)
    else:
        commit(root)
    figure = dict(
        kind="figure",
        number="5",
        title="Synthetic",
        layout=["bc"],
        note=note,
        panels=[dict(label="b", text="Unchanged"), dict(label="c", text="Strength")],
    )
    saved = run(root, "paper", entries=[figure])
    if original:
        saved = run(
            root,
            "canvas",
            number="5",
            aspect=1.6,
            reference=key,
            tiles=[
                dict(label=label, asset=key, crop=[x, 0, 0.5, 1], x=x, y=0, w=0.5, h=1)
                for label, x in [("b", 0), ("c", 0.5)]
            ],
        )
    return dict(
        action="preview",
        generation=saved["generation"],
        number="5",
        label="c",
        style="mean-sd",
    )


@pytest.fixture(autouse=True)
def renderer(monkeypatch):
    # Only rasterization is substituted. The server must archive this exact
    # valid PNG on accept, without re-rendering either variant.
    calls = []

    def render(data, style, label, aspect):
        calls.append((data, style, label, aspect))
        return _png((len(calls), 15, 37))

    monkeypatch.setattr(panelart, "render", render)
    return calls


@pytest.fixture
def session(tmp_path):
    folder = tmp_path.resolve() / "test"
    payload = _project(folder)
    with running(folder) as server:
        yield folder, server, payload


def _post(server, payload, **headers):
    return post(server, payload, "redraw", **headers)


def _proposal(server, payload):
    status, body = _post(server, payload)
    assert status == 200, body
    return body, dict(payload, action="accept", digest=body["digest"])


def _image(server, preview, status=200):
    with request(server, "preview/" + quote(preview["asset"], safe="")) as response:
        assert response.status == status
        if status == 200:
            assert response.headers.get_content_type() == "image/png"
            return response.read()


def test_preview_no_writes_accept_archives_exact_render_and_only_changes_target(
    tmp_path, renderer
):
    folder = tmp_path.resolve() / "preview"
    payload = _project(
        folder,
        original=True,
        note="c 共 2 组，每组 2 点",
        second=FULL.replace("22", "24"),
    )
    before = fingerprint(folder)
    with running(folder) as server, request(server, "live/5") as stream:
        first = next_frame(stream)
        preview, accept = _proposal(server, payload)
        assert preview["canAccept"] and not preview["warning"]
        assert preview["groups"] == [dict(name="A", n=2), dict(name="B", n=2)]
        assert preview["heading"] == "Strength (MPa)"
        assert preview["asset"] == "@redraw/" + preview["digest"] + ".png"
        assert not any(
            k in json.dumps(preview, ensure_ascii=False)
            for k in ("values", "specimens", "绘图数据/", "raw.csv", str(folder))
        )
        png = _image(server, preview)
        assert png == _png((1, 15, 37))
        assert _image(server, preview) == png
        assert fingerprint(folder) == before
        status, saved = _post(server, accept)
        assert status == 200, saved
        assert saved["generation"] != first["generation"]
        changed = next_frame(stream)
        assert changed["canvas"] == saved["canvas"]
        assert changed["generation"] == saved["generation"]
        assert changed["discussion"] is None
        original = first["canvas"]
        left, right = original["tiles"]
        asset = saved["canvas"]["tiles"][1]["asset"]
        assert saved["canvas"] == original | {
            "tiles": [left, dict(right, asset=asset, crop=[0, 0, 1, 1])]
        }
        assert (folder / asset).read_bytes() == png
        assert asset.startswith("成果/") and asset.endswith(".png")
        with request(server, "file/archive/" + quote(asset, safe="")) as response:
            assert response.status == 200 and response.read() == png
        _image(server, preview, 409)
        assert _post(server, accept)[0] == 409
        assert [call[1] for call in renderer] == ["mean-sd", "points"]
    records = archive.history(folder)
    [record] = [r for r in records if r["path"] == saved["receipt"]]
    [meta] = [f for f in record["files"] if f["path"].endswith(".json")]
    recipe = json.loads((folder / meta["path"]).read_bytes())
    assert recipe["original"] == right and recipe["data"] == renderer[0][0]
    assert [g["values"] for g in recipe["data"]["groups"]] == [[22, 32], [24, 32]]
    entry = local._index(folder)["config"]["redraws"][asset]
    assert entry["target"] == "5c" and entry["groups"] == ["A", "B"]
    assert entry["tables"] == {
        g["path"]: sha256((folder / g["path"]).read_bytes()).hexdigest()
        for g in recipe["data"]["groups"]
    }
    assert (
        handle(folder, dict(op="canvas", number="5"))["tiles"]
        == saved["canvas"]["tiles"]
    )
    after = fingerprint(folder)
    for name in (
        "收件箱/picture.png",
        "收件箱/raw.csv",
        "绘图数据/5c.csv",
        "绘图数据/other.csv",
    ):
        assert after[name] == before[name]


def _switch(accept, preview):
    other = preview["alternate"]
    return dict(accept, style=other["style"], digest=other["digest"])


@pytest.mark.parametrize(
    ("initial", "switched"), [("points", "mean-sd"), ("mean-sd", "points")]
)
def test_both_tickets_share_data_but_save_only_the_selected_style(
    session, renderer, initial, switched
):
    folder, server, payload = session
    before = fingerprint(folder)
    preview, accept = _proposal(server, dict(payload, style=initial))
    alt = preview["alternate"]
    assert alt.keys() == {"style", "asset", "digest"}
    assert alt["style"] == switched and preview["style"] == initial
    assert alt["digest"] != preview["digest"]
    assert alt["asset"] == "@redraw/" + alt["digest"] + ".png"
    assert [call[1] for call in renderer] == [initial, switched]
    assert renderer[0][0] is renderer[1][0]
    assert renderer[0][2:] == renderer[1][2:]
    assert _image(server, preview) == _png((1, 15, 37))
    png = _image(server, alt)
    assert png == _png((2, 15, 37))
    # Neither a mismatched style nor a mismatched ticket may change the draft.
    assert _post(server, dict(accept, digest=alt["digest"]))[0] == 409
    assert _post(server, dict(accept, style=switched))[0] == 409
    assert fingerprint(folder) == before
    switched_accept = _switch(accept, preview)
    status, saved = _post(server, switched_accept)
    assert status == 200
    selected_asset = saved["canvas"]["tiles"][1]["asset"]
    assert (folder / selected_asset).read_bytes() == png
    [receipt] = [r for r in archive.history(folder) if r["path"] == saved["receipt"]]
    [record] = [f for f in receipt["files"] if f["path"].endswith(".json")]
    recipe = json.loads((folder / record["path"]).read_bytes())
    assert recipe["style"] == switched and recipe["data"] == renderer[1][0]
    assert len(renderer) == 2
    for ticket in (preview, alt):
        _image(server, ticket, 409)
    for action in (accept, switched_accept):
        assert _post(server, action)[0] == 409


@pytest.mark.parametrize("error", ["invalid", "oversize"])
def test_unavailable_alternate_preserves_requested_preview(session, monkeypatch, error):
    folder, server, payload = session
    before = fingerprint(folder)

    def only_primary(data, style, label, aspect):
        if style == payload["style"]:
            return _png("red")
        if error == "invalid":
            raise ValueError("unsupported alternative")
        return b"x" * (3 * 1024 * 1024 + 1)

    monkeypatch.setattr(panelart, "render", only_primary)
    preview, accept = _proposal(server, payload)
    assert "alternate" not in preview
    assert _image(server, preview) == _png("red")
    assert fingerprint(folder) == before
    status, saved = _post(server, accept)
    assert status == 200
    assert (folder / saved["canvas"]["tiles"][1]["asset"]).read_bytes() == _png("red")


def test_web_only_same_origin_payload_size_and_private_paths(session):
    folder, server, payload = session
    before = fingerprint(folder)
    for kwargs in (
        {},
        {"browser": True},
        {"redraws": server.redraws},
        {"browser": True, "redraws": True},
    ):
        with pytest.raises(ValueError, match="Unknown study"):
            handle(folder, dict(payload, op="redraw"), **kwargs)
    with request(server, "redraw") as response:
        assert response.status == 404
    assert post(server, payload, "/redraw")[0] == 403
    assert _post(server, payload, Origin="https://other.example")[0] == 403
    assert _post(server, payload, Host="other.example")[0] == 403
    assert _post(server, payload, **{"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert _post(server, payload, **{"Content-Type": "text/plain"})[0] == 400
    assert _post(server, b"x" * 1025)[0] == 413
    assert fingerprint(folder) == before


def test_no_untrusted_paths_geometry_or_values(session):
    folder, server, payload = session
    before = fingerprint(folder)
    preview, accept = _proposal(server, payload)
    for base in [payload, accept]:
        for extra in (
            dict(op="canvas"),
            dict(tiles=[]),
            dict(labels=["c"]),
            dict(label=["c"]),
            dict(label="C"),
            dict(label="d"),
            dict(style="other"),
            dict(style=["points"]),
            dict(action=["preview"]),
            dict(action="save"),
            dict(number=5),
            dict(generation=None),
            dict(asset=preview["asset"]),
            dict(path="/other.csv"),
            dict(groups=[]),
            dict(values=[1, 2]),
            dict(sha256="0" * 64),
            dict(x=0),
            dict(browser=True),
        ):
            assert _post(server, base | extra)[0] == 400, extra
        for key in base:
            assert (
                _post(server, {k: v for k, v in base.items() if k != key})[0] == 400
            ), key
    for bad in (
        [],
        None,
        b'{"action":"accept","action":"preview"}',
        dict(payload, digest=preview["digest"]),
        dict(accept, digest="a" * 63),
        dict(accept, digest=True),
    ):
        assert _post(server, bad)[0] == 400
    assert _post(server, dict(accept, digest="0" * 64))[0] == 409
    assert _post(server, dict(accept, style="points"))[0] == 409
    assert fingerprint(folder) == before


def test_another_server_cannot_read_or_save_a_ticket_for_the_same_study(session):
    folder, server, payload = session
    before = fingerprint(folder)
    preview, accept = _proposal(server, payload)
    with running(folder) as other:
        another, _ = _proposal(other, payload)
        assert another["digest"] != preview["digest"]
        _image(other, preview, 409)
        _image(other, preview["alternate"], 409)
        assert _post(other, _switch(accept, preview))[0] == 409
        assert _post(other, accept)[0] == 409
        _image(server, another, 409)
    assert fingerprint(folder) == before
    assert _image(server, preview)
    assert _post(server, accept)[0] == 200


def test_two_windows_only_one_archive(session):
    folder, server, payload = session
    gate = Barrier(2)
    with running(folder) as other:

        def click(s, accept):
            gate.wait(timeout=4)
            return _post(s, accept)[0]

        requests = [(s, _proposal(s, payload)[1]) for s in (server, other)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(click, *r) for r in requests]
            assert sorted(job.result(timeout=6) for job in jobs) == [200, 409]
    assert len(list((folder / "成果").rglob("*.png"))) == 1
    assert len(local._index(folder)["config"]["redraws"]) == 1


def test_generation_change_invalidates_image_and_accept(session):
    folder, server, payload = session
    preview, accept = _proposal(server, payload)
    result = run(folder, "canvas", number="5", moves=[dict(label="b", w=0.4)])
    before = fingerprint(folder)
    _image(server, preview, 409)
    assert _post(server, payload)[0] == 409
    assert _post(server, accept)[0] == 409
    assert _post(server, dict(accept, generation=result["generation"]))[0] == 409
    _image(server, preview["alternate"], 409)
    assert _post(server, _switch(accept, preview))[0] == 409
    assert fingerprint(folder) == before


@pytest.mark.parametrize("key", ["绘图数据/5c.csv", "收件箱/raw.csv"])
def test_recheck_sources_at_accept(session, key):
    folder, server, payload = session
    preview, accept = _proposal(server, payload)
    (folder / key).write_text("changed")
    before = fingerprint(folder)
    for base in (payload, accept, _switch(accept, preview)):
        assert _post(server, base)[0] in (400, 409)
    assert fingerprint(folder) == before


def test_do_not_replace_existent_picture_with_incomplete_table(tmp_path):
    folder = tmp_path.resolve() / "partial"
    payload = _project(folder, original=True)
    before = fingerprint(folder)
    with running(folder) as server:
        preview, accept = _proposal(server, payload)
        assert not preview["canAccept"] and preview["warning"]
        assert _image(server, preview)
        assert _image(server, preview["alternate"])
        assert _post(server, _switch(accept, preview))[0] == 400
        assert _post(server, accept)[0] == 400
    assert fingerprint(folder) == before


@pytest.mark.parametrize(
    ("note", "other"),
    [
        ("c 共 2 组，每组 2 点", None),
        ("c 共 1 组，每组 3 点", None),
        ("", FULL.replace("MPa", "kPa")),
    ],
)
def test_never_silently_drop_a_mismatched_group(tmp_path, note, other, renderer):
    folder = tmp_path.resolve() / "mismatch"
    payload = _project(folder, original=True, note=note, second=other)
    before = fingerprint(folder)
    with running(folder) as server:
        assert _post(server, payload)[0] == 400
    assert not renderer and fingerprint(folder) == before


def test_cannot_overwrite_pending_discussion(session):
    folder, server, payload = session
    saved = run(folder, "discuss", action="ask", number="5", labels=["c"], text="复核")
    before = fingerprint(folder)
    assert _post(server, dict(payload, generation=saved["generation"]))[0] == 409
    assert fingerprint(folder) == before


def test_ticket_can_only_be_fetched_as_a_preview_and_expires(session):
    folder, server, payload = session
    before = fingerprint(folder)
    preview, accept = _proposal(server, payload)
    encoded = quote(preview["asset"], safe="")
    with request(
        server, "preview/" + encoded, headers={"Origin": "https://other.example"}
    ) as response:
        assert response.status == 403
    for route in ("file/source/", "file/archive/"):
        with request(server, route + encoded) as response:
            assert response.status in (400, 404)
    # Session storage is bounded. An evicted key must not reference a new image.
    for _ in range(5):
        _proposal(server, dict(payload, style="points"))
    assert _image(server, preview)
    assert _image(server, preview["alternate"])
    latest, _ = _proposal(server, dict(payload, style="points"))
    assert _image(server, latest)
    assert _image(server, latest["alternate"])
    _image(server, preview, 409)
    _image(server, preview["alternate"], 409)
    assert _post(server, _switch(accept, preview))[0] == 409
    assert _post(server, accept)[0] == 409
    assert fingerprint(folder) == before


def test_oversize_preview_cannot_create_an_archive(session, monkeypatch):
    folder, server, payload = session
    before = fingerprint(folder)
    monkeypatch.setattr(panelart, "render", lambda *args: b"x" * (3 * 1024 * 1024 + 1))
    status, body = _post(server, payload)
    assert status == 400 and "digest" not in body
    assert fingerprint(folder) == before


@pytest.mark.parametrize(
    "change", ["edited_table", "superseded_table", "changed_source", "duplicate_group"]
)
def test_refresh_marks_only_the_redrawn_panel_when_its_inputs_change(session, change):
    folder, server, payload = session
    _, accept = _proposal(server, payload)
    status, saved = _post(server, accept)
    assert status == 200
    assert "reviewPanels" not in saved["canvas"]
    original = saved["canvas"]["tiles"]
    image = folder / original[1]["asset"]
    before = image.read_bytes()
    replacement = FULL.replace("22", "24")
    if change == "edited_table":
        # This edit does not necessarily change the overall study generation.
        (folder / "绘图数据/5c.csv").write_text(replacement)
    elif change == "superseded_table":
        # The old table is still intact. Its newer version takes precedence.
        start(folder, replacement)
        commit(folder)
        assert (folder / "绘图数据/5c.csv").read_text() == FULL
    elif change == "duplicate_group":
        # Content de-duplication may give both active groups the same path.
        start(folder, FULL)
        commit(folder, dict(SPEC, series="B"))
        groups = handle(folder, dict(op="plot_data", figure="5c"))["items"]
        assert {r["series"] for r in groups if r["current"]} == {"A", "B"}
        assert len({r["path"] for r in groups}) == 1
    else:
        (folder / "收件箱/raw.csv").write_text("updated")
    status, refreshed = post(server, b"", "refresh")
    assert status == 200
    with request(server, "live/5") as stream:
        frame = next_frame(stream)
    assert frame["generation"] == refreshed["generation"]
    assert frame["canvas"].get("reviewPanels") == ["c"]
    with request(server, "") as response:
        assert response.status == 200
        [figure] = page_data(response.read().decode("utf-8"))["paper"]
    assert figure["canvas"] == frame["canvas"]
    assert frame["canvas"]["tiles"] == original
    assert image.read_bytes() == before

    if change == "duplicate_group":
        assert _post(server, dict(payload, generation=frame["generation"]))[0] == 400

    # The review warning must not make a fresh, validated replacement impossible.
    if change == "superseded_table":
        updated = dict(payload, generation=frame["generation"])
        preview, accept = _proposal(server, updated)
        assert preview["canAccept"]
        status, renewed = _post(server, accept)
        assert status == 200 and "reviewPanels" not in renewed["canvas"]
        assert renewed["canvas"]["tiles"][0] == original[0]
        assert renewed["canvas"]["tiles"][1]["asset"] != original[1]["asset"]
        assert image.read_bytes() == before


def test_a_linked_reference_picture_is_still_redrawable(tmp_path):
    folder = tmp_path.resolve() / "linked"
    payload = _project(folder, original=True, note="c 共 1 组，每组 2 点")
    key = "收件箱/picture.png"
    linked = run(folder, "link", links={key: {"figure": "5c"}})
    before = fingerprint(folder)
    with running(folder) as server:
        preview, accept = _proposal(
            server, dict(payload, generation=linked["generation"])
        )
        assert preview["canAccept"] and _image(server, preview)
        assert fingerprint(folder) == before
        status, saved = _post(server, accept)
        assert status == 200, saved
        assert saved["canvas"]["reference"] == key
        left, right = saved["canvas"]["tiles"]
        assert left["asset"] == key and right["asset"].startswith("成果/")
        assert "reviewPanels" not in saved["canvas"]
    assert fingerprint(folder)[key] == before[key]


def test_verified_pixels_reused_with_fresh_tickets_and_live_source_checks(
    session, renderer
):
    folder, server, payload = session
    before = fingerprint(folder)
    first, _ = _proposal(server, dict(payload, style="auto"))
    second, _ = _proposal(server, dict(payload, style="points"))
    assert [call[1] for call in renderer] == ["mean-sd", "points"]
    assert (
        len(
            {
                p["digest"]
                for p in (first, first["alternate"], second, second["alternate"])
            }
        )
        == 4
    )
    assert _image(server, first) == _image(server, second["alternate"])
    assert _image(server, second) == _image(server, first["alternate"])
    assert fingerprint(folder) == before
    (folder / "绘图数据/5c.csv").write_text(FULL.replace("22", "24"))
    status, body = _post(server, dict(payload, style="auto"))
    assert status in (400, 409) and "digest" not in body
    assert len(renderer) == 2


def test_pixel_reuse_checks_the_entire_verified_recipe(renderer):
    from copy import deepcopy
    from sciplot_core.study import redraw

    session = redraw.Session()
    recipe = dict(
        number="5",
        label="c",
        generation="same",
        style="points",
        aspect=1.25,
        canAccept=True,
        source="登记绘图表",
        original={"asset": "one"},
        data=dict(heading="Force (N)", groups=[dict(name="A", values=[1.0, 2.0])]),
    )
    session.preview(recipe)
    session.preview(deepcopy(recipe))
    assert len(renderer) == 2
    change = deepcopy(recipe)
    change["data"]["groups"][0]["values"].reverse()
    for other in (
        change,
        dict(recipe, generation="new"),
        dict(recipe, original={"asset": "two"}),
        dict(recipe, aspect=1.35),
        dict(recipe, label="a"),
    ):
        prior = len(renderer)
        session.preview(other)
        assert len(renderer) == prior + 2
    session.close()
    session.preview(recipe)
    assert len(renderer) == 14
