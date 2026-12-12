"""Shared serialization preserves persisted bytes and atomic failure behavior."""

import pytest

from sciplot_core.foundation import json_io


def test_stream_and_atomic_writes_keep_the_existing_json_bytes(tmp_path):
    payload = {"温度": "µ", "values": [1.2345678901234567, -0.0, True, None]}
    expected = (
        '{\n  "温度": "µ",\n  "values": [\n'
        '    1.2345678901234567,\n    -0.0,\n    true,\n    null\n  ]\n}\n'
    ).encode("utf-8")
    target, stream_target = tmp_path / "atomic.json", tmp_path / "stream.json"
    json_io.atomic_write_json(target, payload)
    with stream_target.open("w", encoding="utf-8") as handle:
        json_io.write_json_object(handle, payload)
    assert target.read_bytes() == stream_target.read_bytes() == expected


@pytest.mark.parametrize("failure", ["nonfinite", "fsync"])
def test_atomic_write_retains_original_bytes_and_cleans_stage_on_failure(tmp_path, monkeypatch, failure):
    target = tmp_path / "saved.json"
    original = b'{"previous": true}\n'
    target.write_bytes(original)
    payload = {"value": float("nan") if failure == "nonfinite" else 1}
    if failure == "fsync":
        def fail_sync(_descriptor):
            raise OSError("injected fsync failure")

        monkeypatch.setattr(json_io.os, "fsync", fail_sync)
    with pytest.raises(ValueError if failure == "nonfinite" else OSError):
        json_io.atomic_write_json(target, payload)
    assert target.read_bytes() == original
    assert list(tmp_path.iterdir()) == [target]


def test_strict_messages_reject_nested_duplicates_and_overflow_before_dispatch() -> None:
    from sciplot_core.native_process import protocol
    from sciplot_core.plot_protocol import rpc
    from sciplot_core.project_commands.read_projections import projection_digest

    for raw in (b'{"a":[{"x":1,"x":2}]}', b'{"a":[1e999]}', b'{"a":-Infinity}', b'{"a":NaN}'):
        with pytest.raises(rpc.ProtocolError) as error:
            rpc.decode(raw)
        assert error.value.reason_code == "invalid_json"
        with pytest.raises(ValueError, match="Duplicate|Nonfinite"):
            protocol.decode(raw)
        with pytest.raises(ValueError, match="Duplicate|Nonfinite"):
            projection_digest(raw, kind="studio_figure_v1", key="figure")
    value = {"单位": [1e308, 0, None]}
    assert rpc.encode(value) == protocol.encode(value) == '{"单位":[1e+308,0,null]}\n'.encode()
    assert rpc.decode(protocol.encode(value)) == protocol.decode(rpc.encode(value)) == value


def test_stream_hash_rejects_a_short_write() -> None:
    from io import BytesIO
    from sciplot_core.foundation.byte_streams import stream_sha256

    class Partial(BytesIO):
        def write(self, data):
            return super().write(data[:2])

    with pytest.raises(OSError, match="Incomplete write"):
        stream_sha256(BytesIO(b"four"), Partial())
