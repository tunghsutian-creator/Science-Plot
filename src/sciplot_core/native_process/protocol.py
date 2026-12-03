"""Bounded internal framing for stateless native document operations."""

import json
from typing import Any

MAX_REQUEST_BYTES = 65536
MAX_STDOUT_BYTES = 16 * 1024 * 1024
MAX_STDERR_BYTES = 1024 * 1024
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
ALLOWED_COMMANDS = frozenset({"inspect-document-state", "audit-documents", "audit-spec-data",
                              "preview-document", "edit-document", "edit-annotations", "export-document", "validate-document-settings",
                              "compile-plot-ir", "inspect-plot-ir", "render-panel-pdf", "font-families", "portable-snapshot"})


def decode(raw: bytes) -> dict[str, Any]:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate internal protocol key.")
            value[key] = item
        return value

    def constant(_value: str) -> None:
        raise ValueError("Non-finite internal protocol value.")

    value = json.loads(raw, object_pairs_hook=unique, parse_constant=constant)
    if not isinstance(value, dict):
        raise ValueError("Internal protocol messages must be objects.")
    return value


def encode(value: dict[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode() + b"\n"


def validate_request(value: dict[str, Any]) -> tuple[str, list[str]]:
    if set(value) not in ({"id", "argv"}, {"id", "argv", "project_runtime"}) or not isinstance(value["id"], str) or not 1 <= len(value["id"]) <= 64:
        raise ValueError("Invalid internal request identity.")
    if "project_runtime" in value:
        from sciplot_core.project_store.worker_binding import validate_binding_reference

        validate_binding_reference(value["project_runtime"])
    argv = value["argv"]
    if (not isinstance(argv, list) or not 1 <= len(argv) <= 128
            or not all(isinstance(arg, str) and len(arg) <= 8192 and "\x00" not in arg for arg in argv)
            or argv[0] not in ALLOWED_COMMANDS):
        raise ValueError("Unsupported internal native command or argument shape.")
    if argv[0] == "portable-snapshot":
        # Snapshots use selected physical files, never an inherited project binding.
        if ("project_runtime" in value or not (
                len(argv) >= 8 and argv[1] == "save" and argv[4] == "--imports" and argv[6] == "--expected-sha256"
                and argv[8:] in ([], ["--independent"])
                or len(argv) == 5 and argv[1] == "inspect" and argv[3] == "--expected-sha256")):
            raise ValueError("Portable snapshots require one explicit sealed native operation.")
    if argv[0] == "render-panel-pdf" and (len(argv) not in {3, 5, 7} or argv[3::2] not in
            ([], ["--tiff-300"], ["--document"], ["--tiff-300", "--document"])):
        raise ValueError("An audited display accepts exactly one IR and one PDF, with optional TIFF and exact native source.")
    if argv[0] == "font-families" and len(argv) != 1:
        raise ValueError("The native font catalog command accepts no arguments.")
    if argv[0] == "validate-document-settings" and (len(argv) != 5 or argv[3] != "--changes"):
        raise ValueError("Read-only native validation requires exactly document, spec and one changes input.")
    return value["id"], argv


def validate_response(value: dict[str, Any], request_id: str) -> dict[str, Any]:
    if (set(value) != {"id", "returncode", "stdout", "stderr", "pid"} or value.get("id") != request_id
            or type(value.get("returncode")) is not int or type(value.get("pid")) is not int
            or not isinstance(value.get("stdout"), str) or not isinstance(value.get("stderr"), str)
            or len(value["stdout"].encode()) > MAX_STDOUT_BYTES or len(value["stderr"].encode()) > MAX_STDERR_BYTES):
        raise ValueError("Invalid or mismatched internal native response.")
    return value
