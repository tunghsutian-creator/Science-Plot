"""Explicit local host administration; absent from remote tool schemas."""
import argparse
from pathlib import Path
from typing import Any

from sciplot_core.host_grant_action import EXECUTE_TRANSFORM


def register_host_commands(subparsers: Any) -> None:
    parser = subparsers.add_parser("host", help="Manage trusted local scientific executor grants; not available through RPC/MCP.")
    configure_parser(parser)


def configure_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="host_action", required=True)
    grant = actions.add_parser("grant", help="Explicitly authorize fixed code; this does not sandbox its OS/network access.")
    grant.add_argument("--id", required=True)
    grant.add_argument("--registration", type=Path, required=True)
    grant.add_argument("--action", choices=[EXECUTE_TRANSFORM], required=True)
    grant.add_argument("--source", action="append", required=True, help="SOURCE_ID=/absolute/original/file; repeat for all allowed sources")
    revoke = actions.add_parser("revoke")
    revoke.add_argument("--id", required=True)
    listing = actions.add_parser("list")
    for command in (grant, revoke, listing):
        command.add_argument("--registry", type=Path, help="Explicit local host administration/deployment path; not a plot request field.")
        command.add_argument("--json", action="store_true")
