"""Host administration shared by the canonical CLI and local module entry."""
import json
from pathlib import Path
from typing import Any

from .models import SourceScope
from .registry import HostRegistry


def administer(args: Any) -> dict[str, Any]:
    store = HostRegistry(args.registry) if args.registry is not None else HostRegistry.default()
    if args.host_action == "grant":
        sources = []
        for value in args.source:
            identifier, separator, path = value.partition("=")
            if not separator:
                raise ValueError("--source requires SOURCE_ID=/absolute/file")
            sources.append(SourceScope.local_file(identifier, Path(path)))
        store.grant(args.id, json.loads(args.registration.read_text()), sources, action=args.action)
    elif args.host_action == "revoke":
        store.revoke(args.id)
    return {"kind": "sciplot_host_executor_grants", "registry": str(store.path), "grants": store.registrations(),
            "execution_boundary": "explicit_host_authorization_without_OS_or_network_isolation"}
