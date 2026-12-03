"""Bind only exact staged local source copies for an independent new project."""

from sciplot_core.project_commands import ProjectCommand
from . import state
from .errors import ProjectConflict
from .repository import FileProjectStore

SAVE_AS_ADAPTER = "managed_save_as_v1"
FILE_SAVE_AS_ADAPTER = "project_file_save_as_v1"
FILE_MANAGED_GROUP_ADAPTER = "project_file_managed_group_v1"
FILE_TRANSFER_ADAPTER = "project_file_selected_transfer_v1"
_ARCHIVE_COPY_CONTEXTS = {FILE_SAVE_AS_ADAPTER: "save_as", FILE_MANAGED_GROUP_ADAPTER: "managed_group",
                          FILE_TRANSFER_ADAPTER: "transfer"}


def bind_staged_source_copies(store: FileProjectStore, command: ProjectCommand) -> None:
    """Install local source provenance before accepting the matching new head.

    The copied bytes are already sealed by the normal prepared Store command.
    This is only the host locator binding; source IDs, versions and bytes still
    enter the new Store's canonical generation through the existing publisher.
    """
    request = command.to_payload()["request"]
    adapter = request.get("adapter")
    context = _ARCHIVE_COPY_CONTEXTS.get(adapter, "save_as")
    with store._locked(allow_pending=True, writer=True) as (io, current):
        record = state.command(io, command.key, command.command_digest)
        if (record is None or record["phase"] not in {"needs_review", "accepted"}
                or record.get("metadata") != command.to_payload()
                or adapter not in {SAVE_AS_ADAPTER, *_ARCHIVE_COPY_CONTEXTS}
                or request.get(context, {}).get("destination") != str(store.root)
                or record["project_id"] != current["project_id"]
                or record["generation"] != current["generation"]):
            raise ProjectConflict("Only the exact prepared project creation can bind its local source copies.")
        frozen = state.sealed_draft(io, record)
        record_sources = frozen.get("sources")
        transferring = adapter == FILE_TRANSFER_ADAPTER
        if (not isinstance(record_sources, dict) or not record_sources
                or (transferring and set(record_sources) & set(current["sources"]))
                or (not transferring and (current["sources"] or current["commands"]
                    or adapter in _ARCHIVE_COPY_CONTEXTS and current["files"]))):
            raise ProjectConflict("Copied originals belong only to this new empty project.")
        versions: dict[str, dict[str, str]] = {}
        for identity, entries in record_sources.items():
            if adapter == SAVE_AS_ADAPTER and len(entries) != 1:
                raise ProjectConflict("Save As includes one selected version per source.")
            if not entries:
                raise ProjectConflict("Each copied original needs at least one sealed version.")
            versions[identity] = {}
            for version, entry in entries.items():
                if entry["source_id"] != identity or entry["sha256"] != version:
                    raise ProjectConflict("A copied original lost its exact version identity.")
                io.get(entry)
                versions[identity][version] = entry["sha256"]
        binding = {"versions": versions}
        prior = io.read("local_sources.json")
        if transferring:
            versions = {**(prior or {}).get("versions", {}), **versions}
            io.write("local_sources.json", {"versions": versions})
            return
        if prior is not None and prior != binding:
            raise ProjectConflict("The new project already has another local source binding.")
        if prior is None:
            io.write("local_sources.json", binding)
