"""Exercise compact requests on ordinary projects without a running session."""

from pathlib import Path
import pytest

from sciplot_core.current import service
from sciplot_core.current.dialogue import handle
from sciplot_core.foundation.strict_json import encode_json_line


def test_text_payload_scales_with_the_selection(tmp_path):
    """An offline size guard. Avoid a tokenizer dependency in the runtime."""

    def size(n):
        table = tmp_path / "series.csv"
        path = tmp_path / f"{n}.sciplot"
        table.write_text(
            "Strain,Tensile stress\n"
            + "".join(f"{i / n},{8 * i / n}\n" for i in range(n + 1))
        )
        figure = dict(name="F", rule_id="tensile_curve", source=str(table), x=0, y=1)
        created = handle(path, dict(op="create", figures=[figure]))
        opened = handle(path, dict(op="open", panel="F"))
        points = handle(
            path, dict(op="get", ref=created["ref"], watch={"s1": [0, 0.5, 1]})
        )
        assert opened["layers"]["s1"][1] == n + 1
        assert points["samples"]["s1"] == [[0, 0, 0], [n // 2, 0.5, 4], [n, 1, 8]]
        return sum(
            len(encode_json_line(dict(ok=True, **r))) for r in (created, opened, points)
        )

    small, large = size(32), size(32000)
    assert large < 1024 and large - small < 64


@pytest.fixture
def source(tmp_path):
    table = tmp_path / "run.csv"
    table.write_text(
        "Temperature (°C),Storage modulus (MPa)\n1,1\n1.01,1.01\n2,2\n2,3\n5,5\n"
    )
    path = tmp_path / "work.sciplot"
    service.create(
        dict(
            project_file=path,
            figures=[
                dict(
                    name="F",
                    source=str(table),
                    rule_id="dma_temperature_sweep",
                    x=0,
                    y=1,
                )
            ],
        )
    )
    return path


def test_minimum_and_explicit_selection(source):
    assert handle(source, {"op": "open"}) == {"panels": ["F"]}
    info = handle(source, dict(op="open", panel="F"))
    assert "datasets" not in str(info) and info["layers"]["s1"][1] == 5
    request = dict(op="get", ref=info["ref"])
    for watch in (
        {"s1": [2]},
        {"s1": [0]},
        {"s1": [{"i": True}]},
        {"s1": [{"i": 5}]},
        {"s2": [1]},
        {"s1": [1, {"i": 0}]},
    ):
        with pytest.raises(ValueError):
            handle(source, dict(request, watch=watch))
    reply = handle(
        source, dict(request, watch={"s1": [{"i": 3}]}, fields=["*.every", "s1.size"])
    )
    assert reply["samples"] == {"s1": [[3, 2, 3]]}
    assert reply["fields"]["s1.size"] > 0
    assert reply["fields"]["s1.every"] == "auto"


def test_from_table_and_named_regions(tmp_path):
    table = tmp_path / "line.csv"
    table.write_text("Strain,Tensile stress\n0,0\n1,8\n2,6\n")
    path = tmp_path / "new.sciplot"
    request = dict(
        op="create",
        figures=[dict(name="F", source=str(table), rule_id="tensile_curve", x=0, y=1)],
    )
    opened = handle(path, request)
    with pytest.raises(ValueError):
        handle(path, request)
    assert opened["panels"] == ["F"]
    assert opened["ref"] == handle(path, dict(op="open", panel="F"))["ref"]
    folder = str(tmp_path / "test")
    r = handle(
        path,
        dict(op="try", ref=opened["ref"], out=folder, variants={"A": {"x.max": 1}}),
    )
    assert r["options"]["A"]["domains"]["x"][1] == 1
    choice = dict(dir=folder, proof=r["proof"])
    detail = handle(path, dict(op="detail", **choice, pick="A"))
    assert detail["layout"]["text_mm"]["axis:x"][2] > 1
    for axis in ("x", "y"):
        assert (
            handle(
                path,
                dict(
                    op="view", **choice, pick=["A"], box=axis, out=str(tmp_path / axis)
                ),
            )["width"]
            == 720
        )


def test_round_trip(source, tmp_path):
    old = source.read_bytes()
    ref = handle(source, dict(op="open", panel="F"))["ref"]
    first, second, zoom, final = (
        str(tmp_path / n) for n in ("first", "second", "zoom", "final")
    )
    options = {"A": {}, "B": {"*.size": 1.45}, "invalid": {"s1.size": 2, "*.size": 3}}
    r = handle(
        source,
        dict(op="try", ref=ref, out=first, watch={"s1": [1, 1.01]}, variants=options),
    )
    assert r["options"]["invalid"]["error"]
    assert r["options"]["A"]["points"] == {"s1": ["drawn", "thinned"]}
    r = handle(
        source,
        dict(
            op="refine",
            dir=first,
            pick="B",
            proof=r["proof"],
            out=second,
            variants={"C": {"s1.every": 1}, "D": {"s1.every": 1, "x.max": 2}},
        ),
    )
    assert r["options"]["C"]["points"] == {"s1": ["drawn", "drawn"]}
    assert r["options"]["C"]["symbols"] == 5
    assert r["options"]["D"]["warnings"] == [
        ["geometry_outside_current_domain", "s1", 1]
    ]
    pick = dict(dir=second, proof=r["proof"])
    detail = handle(source, dict(op="detail", **pick, pick="C"))
    assert detail["samples"] == {"s1": [[0, 1, 1], [1, 1.01, 1.01]]}
    assert len(detail["edits"]) == 2
    assert (
        handle(source, dict(op="view", **pick, pick=["C", "D"], box="watch", out=zoom))[
            "width"
        ]
        == 720
    )
    assert Path(zoom, "view.png").read_bytes().startswith(b"\x89PNG")
    saved = handle(source, dict(op="commit", **pick, pick="C", out=final))
    assert source.read_bytes() == old
    assert Path(final, "figure.pdf").read_bytes() == Path(second, "C.pdf").read_bytes()
    state = handle(
        Path(final, saved["project"]),
        dict(op="get", ref=saved["ref"], fields=["s1.size", "s1.every"]),
    )
    assert state["fields"] == {"s1.size": 1.45, "s1.every": 1}
