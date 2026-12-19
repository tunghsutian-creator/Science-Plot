"""Use macOS SHA-256 for bounded inputs when the bundled Python lacks OpenSSL."""

import hashlib
import sys


_LIMIT = 16 * 1024 * 1024


def _native():
    if sys.platform != "darwin" or hashlib.sha256.__module__ != "_sha2":
        return None
    try:
        import ctypes as c

        # CommonDigest.h declares CC_LONG as uint32_t. Use only the one-shot
        # interface, with an explicit byte length and caller-owned output.
        digest = c.CDLL("/usr/lib/libSystem.B.dylib").CC_SHA256
        digest.argtypes = [c.c_char_p, c.c_uint32, c.c_void_p]
        digest.restype = c.c_void_p
    except (ImportError, AttributeError, OSError):
        return None

    def compute(data):
        output = c.create_string_buffer(32)
        if digest(data, len(data), output) != c.addressof(output):
            raise OSError("CommonCrypto SHA-256 failed")
        return output.raw.hex()

    return compute


_SHA256 = _native()


def sha256_hex(data: bytes) -> str:
    if _SHA256 is not None and len(data) <= _LIMIT:
        return _SHA256(data)
    return hashlib.sha256(data).hexdigest()


def file_sha256(stream, size: int) -> str:
    """Hash the already opened regular file. Never allocate for an unbounded size."""
    if _SHA256 is None or not 0 <= size <= _LIMIT:
        return hashlib.file_digest(stream, "sha256").hexdigest()
    data = stream.read(size + 1)
    if len(data) != size:
        raise ValueError("Source changed during hashing. Retry sync.")
    return sha256_hex(data)
