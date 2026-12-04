"""Admit the exact opaque native origin and derived XY coordinates of one reviewed transfer."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Literal, NotRequired, TypedDict

from sciplot_core.plot_ir import validate_ir
from sciplot_core.project_store import locators, state
from sciplot_core.project_store.io import STORE

from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .legacy_conversion_lineage import coordinate_authority, saved_xy_coordinate_bytes

if TYPE_CHECKING:
    from sciplot_core.panel_assembly.archive_selection import PanelWitness
    from .attached_repository import AttachedProjectRepository
    from .attachment_index import Attachment
    from .project_file import ProjectFileSession


class _NativeMember(TypedDict):
    file_name: str
    sha256: str
    size_bytes: int
    embedded_member: str
    role: Literal["unchanged_saved_native_document"]


class _DerivedTable(TypedDict):
    file_name: str
    sha256: str
    size_bytes: int
    source_alias: str
    table_selection: dict[str, object]
    units: dict[str, str]
    rows: int
    role: Literal["saved_native_xy_coordinates_not_original_instrument_data"]
    receiver_source_id: NotRequired[str]


class _SavedCoordinateDisclosure(TypedDict):
    revision_token: dict[str, object]
    ir_hash: str
    ir_sha256: str
    original_vsz: _NativeMember
    derived_coordinates: _DerivedTable
    catalog_name: NotRequired[str]


@dataclass(frozen=True)
class SavedNativeCoordinates:
    authority: dict[str, str | None]
    data: bytes
    source_identity: str
    disclosure: _SavedCoordinateDisclosure


def _bad() -> EngineError:
    return EngineError("transfer_saved_native_coordinates_unverified",
                       "This selection cannot prove its exact converted native VSZ, saved coordinates, and Managed XY revision.")


def _admission(commands: Iterable[dict[str, Any]], token: RevisionToken, proof: Mapping[str, str],
               origin: Mapping[str, str], member: str) -> None:
    # The old approved conversion is historical custody, never write or execution authority.
    matches = [cmd for cmd in commands
               if cmd.get("metadata", {}).get("request", {}).get("adapter") == "project_file_legacy_portable_conversion"
               and cmd.get("phase") == "complete" and cmd.get("result", {}).get("plot_id") == token.plot_id]
    prior, = matches
    receipt = prior["result"]
    original = receipt["original_vsz"]
    initial = RevisionToken.from_payload(receipt["retained_revisions"][0])
    if (initial.revision != 0 or initial.plot_id != token.plot_id or initial.scientific_hash != token.scientific_hash
            or receipt["coordinate_authority"] != "embedded_saved_vsz"
            or receipt["coordinate_sha256"] != proof["coordinate_sha256"]
            or original["custody"] != "embedded_exact" or original["embedded_member"] != member
            or original["sha256"] != proof["original_vsz_sha256"] or original["path"] != origin["document"]
            or member not in prior["metadata"]["write_set"]):
        raise _bad()


def saved_native_coordinates(session: "ProjectFileSession", witness: "PanelWitness") -> SavedNativeCoordinates:
    owner, envelope = witness.owner, witness.envelope
    document, binding = envelope["document"], envelope["binding"]
    entry, token = owner.attachment.entry, RevisionToken.of(document)
    try:
        proof = entry["legacy_coordinate_authority"]
        native_hash = proof["original_vsz_sha256"]
        member = "legacy-native/" + native_hash + ".vsz"
        science = document["scientific"]
        source, = science["data_sources"]
        origin = science["provenance"]["binding"]["legacy_conversion"]
        if (set(proof) != {"kind", "source_alias", "coordinate_sha256", "original_vsz_sha256", "embedded_member"}
                or proof["kind"] != "embedded_saved_vsz" or proof["embedded_member"] != member
                or re.fullmatch(r"[a-f0-9]{64}", native_hash) is None
                or origin["data_authority"] != "embedded_saved_vsz" or origin["sha256"] != native_hash
                or not Path(origin["document"]).is_absolute() or Path(origin["document"]).suffix.casefold() != ".vsz"
                or proof["source_alias"] != source["source_id"] or proof["coordinate_sha256"] != source["sha256"]
                or science["provenance"]["managed"]["rule_id"] != "ordinary_xy" or science["transforms"]
                or binding["kind"] != "sciplot_managed_binding" or binding["canonical_sha256"] != digest(document)):
            raise _bad()
        family = entry.get("archived_derivatives", {})
        if any(re.fullmatch(r"ir/[a-f0-9]{64}\.json", rel) is None
               or logical != entry["namespace"] + "/archive/" + rel for rel, logical in family.items()):
            raise _bad()
        ir_name = "ir/" + binding["ir_hash"] + ".json"
        sealed_path = Path(binding["ir_path"])
        if sealed_path != owner.attachment.cache / "state" / ir_name:
            raise _bad()
        ir_member = family.get(ir_name, sealed_path.relative_to(session.store.root / STORE).as_posix())
        generation = binding.get("_semantic_project_generation") or session.opened_generation
        with session.store._checked_locked() as (io, current, checked):
            selected = state.reachable(io, current, generation, checked=checked)
            _admission(selected["commands"].values(), token, proof, origin, member)
            identity, version, _ = locators.source_entry(io, selected, source["path"],
                source_id=source["source_id"], expected_sha256=source["sha256"])
            _, coordinate = locators.admitted_source_view(current, selected, identity, version)
            derived = io.get(coordinate)
            original_current = current["files"][member]
            original_selected = selected["files"][member]
            if original_selected["sha256"] != native_hash or original_current["sha256"] != native_hash:
                raise _bad()
            original_bytes = io.get(original_selected)
            # For an old attached conversion this IR is already stored under
            # archive/ir. A later presentation revision may use normal storage.
            current_ir = current["files"][ir_member]
            if selected["files"][ir_member]["sha256"] != current_ir["sha256"]:
                raise _bad()
            raw_ir = io.get(current_ir)
        ir = validate_ir(json.loads(raw_ir))
        datasets = ir["datasets"]
        dataset = datasets[source["source_id"]]
        x, y = (dataset["columns"][column] for column in ("column:0", "column:1"))
        units = {"x": x["unit"], "y": y["unit"]}
        rows = len(x["values"])
        table: dict[str, object] = {"sheet": None, "header_rows": [0], "unit_row": 1, "data_start_row": 2, "data_end_row": rows + 2}
        if (len(datasets) != 1 or set(dataset["columns"]) != {"column:0", "column:1"}
                or any(ir[key] != actual for key, actual in (("ir_hash", binding["ir_hash"]),
                    ("scientific_hash", token.scientific_hash), ("presentation_hash", token.presentation_hash)))
                or source["table_selection"] != table or sha256(original_bytes).hexdigest() != native_hash
                or sha256(derived).hexdigest() != source["sha256"]
                or saved_xy_coordinate_bytes(x["values"], y["values"], x_unit=units["x"], y_unit=units["y"]) != derived):
            raise _bad()
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        raise _bad() from exc
    return SavedNativeCoordinates(dict(proof), original_bytes, identity, {
        "revision_token": token.to_payload(), "ir_hash": binding["ir_hash"], "ir_sha256": sha256(raw_ir).hexdigest(),
        "original_vsz": {"file_name": Path(origin["document"]).name, "sha256": native_hash, "size_bytes": len(original_bytes),
                         "embedded_member": member, "role": "unchanged_saved_native_document"},
        "derived_coordinates": {"file_name": Path(source["path"]).name, "sha256": source["sha256"], "size_bytes": len(derived),
                                "source_alias": source["source_id"], "table_selection": table, "units": units, "rows": rows,
                                "role": "saved_native_xy_coordinates_not_original_instrument_data"},
    })


def adopt_saved_coordinates(attachment: "Attachment", saved: SavedNativeCoordinates, snapshot: dict[str, Any],
                            writes: dict[str, bytes | None]) -> _SavedCoordinateDisclosure:
    """Stage the verified opaque bytes alongside the freshly derived editable figure."""
    native, coordinates = saved.disclosure["original_vsz"], saved.disclosure["derived_coordinates"]
    logical = native["embedded_member"]
    resident = snapshot["files"].get(logical)
    if resident is not None and resident["sha256"] != native["sha256"]:
        raise EngineError("transfer_collision", "A resident retained native VSZ differs from its approved original.")
    if resident is None:
        writes.setdefault(logical, saved.data)
    binding, = [entry for entry in attachment.entry["original_source_bindings"]
                if entry["sha256"] == coordinates["sha256"] and coordinates["source_alias"] in entry["original_aliases"]]
    attachment.entry["legacy_coordinate_authority"] = saved.authority
    return {**saved.disclosure, "derived_coordinates": {**coordinates, "receiver_source_id": binding["source_id"]}}


def verify_received_coordinates(session: "ProjectFileSession", owner: "AttachedProjectRepository",
                                envelope: dict[str, Any], retained: _SavedCoordinateDisclosure, generation: str) -> None:
    """A completed receipt still names retained local versions, not its old donor."""
    native, coordinates = retained["original_vsz"], retained["derived_coordinates"]
    proof = owner.attachment.entry.get("legacy_coordinate_authority")
    if proof != coordinate_authority(coordinates["source_alias"], coordinates["sha256"], native["sha256"],
                                     native["embedded_member"]):
        raise _bad()
    source, = envelope["document"]["scientific"]["data_sources"]
    binding = {"locator": source["path"], "sha256": coordinates["sha256"],
               "original_aliases": [coordinates["source_alias"]], "source_id": coordinates["receiver_source_id"]}
    if (binding not in owner.attachment.entry.get("original_source_bindings", [])
            or source["source_id"] != coordinates["source_alias"] or source["sha256"] != coordinates["sha256"]
            or source["table_selection"] != coordinates["table_selection"]):
        raise _bad()
    with session.store._checked_locked() as (io, current, checked):
        selected = state.reachable(io, current, generation, checked=checked)
        logical = native["embedded_member"]
        if any(head["files"].get(logical, {}).get("sha256") != native["sha256"] for head in (current, selected)):
            raise _bad()
        _, table = locators.admitted_source_view(current, selected, coordinates["receiver_source_id"], coordinates["sha256"])
        if (sha256(io.get(table)).hexdigest() != coordinates["sha256"]
                or sha256(io.get(selected["files"][logical])).hexdigest() != native["sha256"]):
            raise _bad()
