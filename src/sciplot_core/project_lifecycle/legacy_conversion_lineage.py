"""Read the authority left by the original one-plot legacy conversion."""

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from io import StringIO
import json
from pathlib import Path
import re
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.source_coverage.file_snapshots import _physical_file_snapshot

from .contracts import AuthorityMode, NormalizedCommand, RevisionToken
from .errors import EngineError
from .repository import FileProjectRepository, digest


_CHECKPOINT = "legacy-conversion.json"
_DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class CompletedLegacyConversion:
    directory: Path
    root: Path
    checkpoint_sha256: str
    request: dict[str, Any]
    request_sha256: str
    coordinate_path: Path
    coordinate_sha256: str
    coordinate_bytes: bytes
    original_vsz: dict[str, Any]
    plot_id: str
    head: dict[str, Any]
    initial: dict[str, Any]


def coordinate_authority(source_alias: str, coordinate_sha256: str, original_vsz_sha256: str,
                         embedded_member: str | None) -> dict[str, str | None]:
    """Identify the derived XY table and independently name any retained opaque native member."""
    return {"kind": "embedded_saved_vsz", "source_alias": source_alias, "coordinate_sha256": coordinate_sha256,
            "original_vsz_sha256": original_vsz_sha256, "embedded_member": embedded_member}


def saved_xy_coordinate_bytes(x: Iterable[float], y: Iterable[float], *, x_unit: str, y_unit: str) -> bytes:
    """Serialize the same pair table admission and exact portable transfer seal."""
    with StringIO(newline="") as buffer:
        writer = csv.writer(buffer)
        writer.writerow(("x", "y"))
        writer.writerow((x_unit, y_unit))
        writer.writerows(zip(x, y, strict=True))
        return buffer.getvalue().encode("utf-8")


def _directory(target: Path) -> Path:
    if (target.parent.name == "managed" and target.parent.parent.name == ".sciplot_documents"
            and _DIGEST.fullmatch(target.name)):
        return target.parents[2]
    return target


def is_legacy_conversion_candidate(target: Path) -> bool:
    """Route only an explicit directory/handle claiming this existing checkpoint."""
    target = Path(target).expanduser().absolute()
    checkpoint = _directory(target) / _CHECKPOINT
    return checkpoint.is_file() or checkpoint.is_symlink()


def _capture(path: Path, *, label: str, expected: str | None = None) -> dict[str, Any]:
    # These are exact members of a selected local source, never locator aliases.
    return _physical_file_snapshot(path, literal=path, label=label, expected_sha256=expected)


def _invalid(message: str, code: str = "legacy_conversion_lineage_unverified") -> EngineError:
    return EngineError(code, message, action="inspect_legacy_conversion")


def _object(data: bytes) -> dict[str, Any]:
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Expected a conversion JSON object.")
    return value


def read_completed_legacy_conversion(target: Path, *, expected_request: dict[str, object] | None = None) -> CompletedLegacyConversion:
    """Verify an exact v1 standalone claim without opening its old VSZ or writing.

    This establishes local stored lineage and coordinate custody, not a digital
    signature from the original instrument. The actual portable writer still
    owns the complete history copy and final currentness fence.
    """
    try:
        target = canonical_path(target)
        directory = _directory(target)
        checkpoint = _capture(directory / _CHECKPOINT, label="Legacy conversion checkpoint")
        saved = _object(checkpoint["bytes"])
        if (set(saved) != {"kind", "version", "state", "request", "plot"}
                or saved["kind"] != "sciplot_legacy_conversion_checkpoint"
                or type(saved["version"]) is not int or saved["version"] != 1 or saved["state"] != "complete"):
            raise _invalid("Only a complete original v1 legacy conversion can enter this migration.")
        request = saved["request"]
        if expected_request is not None and request != expected_request:
            raise _invalid("The selected completed conversion belongs to another exact request.",
                           "legacy_conversion_retry_conflict")
        binding = request["data_binding"]
        source, = binding["data_sources"]
        origin = binding["provenance"]["legacy_conversion"]
        coordinate = directory / "saved-coordinates.csv"
        claimed_origin = Path(origin["document"])
        vsz_sha = origin["sha256"]
        key = request["idempotency_key"]
        request_sha = digest(request)
        root = canonical_path(directory / ".sciplot_documents" / "managed" / digest(key))
        output = directory / "rendered"
        plot_id = "plot:" + digest([str(directory), key])[:24]
        if (set(request) != {"idempotency_key", "out", "template_definition", "rule_id", "data_binding"}
                or target not in {directory, root} or saved["plot"] != str(root) or request["out"] != str(output)
                or request["rule_id"] != "ordinary_xy" or binding["template_id"] != "legacy-xy-v1"
                or source["source_id"] != "saved:xy" or source["path"] != str(coordinate)
                or not isinstance(source["sha256"], str) or _DIGEST.fullmatch(source["sha256"]) is None
                or not claimed_origin.is_absolute() or claimed_origin.suffix.casefold() != ".vsz"
                or origin["data_authority"] != "embedded_saved_vsz"
                or not isinstance(vsz_sha, str) or _DIGEST.fullmatch(vsz_sha) is None
                or key != "legacy-conversion:" + vsz_sha):
            raise _invalid("The checkpoint does not own this exact saved native origin, curve data and plot handle.")
        coordinates = _capture(coordinate, label="Saved VSZ coordinates", expected=source["sha256"])
        managed_path = root / "managed-creation.json"
        managed_snapshot = _capture(managed_path, label="Committed Managed creation")
        managed = _object(managed_snapshot["bytes"])
        if (managed["phase"] != "committed" or managed["request"] != request
                or managed["request_hash"] != request_sha or managed["output"] != str(output)
                or managed["normalized_command"] != NormalizedCommand.create(
                    "create", request, authority=AuthorityMode.MANAGED).to_payload()):
            raise _invalid("The committed Managed request does not match the completed conversion.")

        repo = FileProjectRepository()
        pointer = _capture(root / "head.json", label="Standalone Managed HEAD")
        head = repo.load_head(root)
        initial = repo.load_revision(root, 0)
        initial_doc = initial["document"]
        if (initial["transaction"] != "managed_creation" or initial_doc != managed["document"]
                or initial_doc["scientific"]["provenance"]["binding"]["legacy_conversion"] != origin
                or initial_doc["scientific"]["data_sources"] != [source]):
            raise _invalid("The retained revision zero is not the curve created by the saved-VSZ conversion.")
        for envelope in (initial, head):
            document, state = envelope["document"], envelope["binding"]
            if (RevisionToken.of(document).authority != AuthorityMode.MANAGED or document["plot_id"] != plot_id
                    or state["kind"] != "sciplot_managed_binding" or state["root"] != str(root)
                    or state["output"] != str(output) or state["canonical_sha256"] != digest(document)):
                raise _invalid("The retained Managed plot does not match this standalone conversion's identity.")
        for sample, path, label in (
            (checkpoint, directory / _CHECKPOINT, "Legacy conversion checkpoint"),
            (managed_snapshot, managed_path, "Committed Managed creation"),
            (pointer, root / "head.json", "Standalone Managed HEAD"),
        ):
            _capture(path, label=label, expected=sample["sha256"])
    except EngineError as exc:
        if exc.reason_code.startswith("legacy_conversion"):
            raise
        raise _invalid("The selected conversion's exact retained Managed history cannot be verified.") from exc
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise _invalid("The selected conversion's original checkpoint, saved coordinates or retained Managed evidence cannot be verified.") from exc
    return CompletedLegacyConversion(directory, root, checkpoint["sha256"], request, request_sha, coordinate,
                                     source["sha256"], coordinates["bytes"], dict(origin), plot_id, head, initial)
