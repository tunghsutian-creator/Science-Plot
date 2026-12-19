"""Native and portable hashing must verify the same bytes on an open descriptor."""

import ctypes
from hashlib import sha256
from io import BytesIO
import os
import sys
from types import SimpleNamespace

import pytest

from sciplot_core.study import digests, inventory


def _bundled(monkeypatch):
    # Exercise the bundled policy without changing the interpreter's hashlib.
    monkeypatch.setattr(digests, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(
        digests, "hashlib", SimpleNamespace(sha256=SimpleNamespace(__module__="_sha2"))
    )
    return digests._native()


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple CommonCrypto")
def test_commoncrypto_matches_reference_including_embedded_nuls(monkeypatch):
    with monkeypatch.context() as patch:
        native = _bundled(patch)
    assert native is not None
    monkeypatch.setattr(digests, "_SHA256", native)
    for length in (0, 1, 55, 56, 63, 64, 65, 262145, digests._LIMIT):
        data = (bytes(range(256)) * ((length + 255) // 256))[:length]
        expected = sha256(data).hexdigest()
        assert digests.sha256_hex(data) == expected
        assert digests.file_sha256(BytesIO(data), length) == expected


def test_missing_library_and_portable_paths(monkeypatch):
    def unavailable(path):
        raise OSError("missing")

    monkeypatch.setattr(ctypes, "CDLL", unavailable)
    with monkeypatch.context() as patch:
        assert _bundled(patch) is None
    monkeypatch.setattr(digests, "_SHA256", None)
    assert digests.sha256_hex(b"xyz") == sha256(b"xyz").hexdigest()
    assert digests.file_sha256(BytesIO(b"xyz"), 3) == sha256(b"xyz").hexdigest()


def test_native_failure_cannot_return_empty_or_partial_digest(monkeypatch):
    lib = SimpleNamespace(CC_SHA256=lambda *_: None)
    monkeypatch.setattr(ctypes, "CDLL", lambda _: lib)
    with monkeypatch.context() as patch:
        native = _bundled(patch)
    monkeypatch.setattr(digests, "_SHA256", native)
    with pytest.raises(OSError, match="SHA-256"):
        digests.file_sha256(BytesIO(b"x"), 1)


def test_large_file_streams_on_original_descriptor(monkeypatch, tmp_path):
    path = tmp_path / "large.bin"
    data = b"x" * digests._LIMIT + b"y"
    path.write_bytes(data)
    expected = sha256(data).hexdigest()

    def unexpected(data):
        pytest.fail("large input reached one-shot API")

    monkeypatch.setattr(digests, "_SHA256", unexpected)
    assert digests.sha256_hex(data) == expected
    with path.open("rb") as stream:
        assert digests.file_sha256(stream, len(data)) == expected


@pytest.mark.parametrize("length", [0, 2])
def test_bounded_read_checks_actual_length(monkeypatch, length):
    monkeypatch.setattr(digests, "_SHA256", lambda data: sha256(data).hexdigest())
    with pytest.raises(ValueError, match="changed"):
        digests.file_sha256(BytesIO(b"x"), length)


def test_replacement_during_native_hash_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "plot.csv"
    path.write_bytes(b"abc")
    other = tmp_path / "replacement.csv"
    other.write_bytes(b"def")

    def replace_and_hash(data):
        other.replace(path)
        return sha256(data).hexdigest()

    monkeypatch.setattr(digests, "_SHA256", replace_and_hash)
    fd = os.open(tmp_path, os.O_DIRECTORY)
    try:
        with pytest.raises(ValueError, match="changed"):
            inventory.hash_entry(fd, path.name, path.stat())
    finally:
        os.close(fd)
    assert path.read_bytes() == b"def"
