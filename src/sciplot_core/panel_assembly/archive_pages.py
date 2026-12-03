"""Names and persisted envelopes for the archive's independent layouts."""

import json
import re
from typing import Any

from sciplot_core.project_lifecycle.attachment_index import encode

from .document import new_document, validate_and_resolve
from .operations import update_grid
from .errors import AssemblyError
from .schema import ARCHIVE_LAYOUT_MEMBER, ARCHIVE_PAGE_PREFIX, PAGE_ID, PAGE_NAME


def page_member(page_id: str) -> str:
    return ARCHIVE_LAYOUT_MEMBER if page_id == "default" else f"{ARCHIVE_PAGE_PREFIX}{page_id}.json"


def page_members(files: dict[str, Any]) -> dict[str, str]:
    result = {"default": ARCHIVE_LAYOUT_MEMBER} if ARCHIVE_LAYOUT_MEMBER in files else {}
    for member in sorted(files):
        if member.startswith(ARCHIVE_PAGE_PREFIX) and member.endswith(".json"):
            page_id = member.removeprefix(ARCHIVE_PAGE_PREFIX).removesuffix(".json")
            if page_id == "default" or not re.fullmatch(PAGE_ID["pattern"], page_id):
                raise AssemblyError("assembly_archive_layout_invalid", "A saved page has an invalid identity.")
            result[page_id] = member
    return result


def decode_page(raw: bytes, page_id: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    try:
        payload = json.loads(raw)
        if page_id == "default":
            name, document = "Default", payload
        else:
            if not isinstance(payload, dict) or set(payload) != {"name", "document"}:
                raise ValueError("Invalid page envelope.")
            name, document = payload["name"], payload["document"]
            if (not isinstance(name, str) or not name.strip() or len(name) > PAGE_NAME["maxLength"]
                    or not re.fullmatch(PAGE_NAME["pattern"], name)):
                raise ValueError("Invalid page name.")
        document, solved = validate_and_resolve(document, archive=True)
    except (ValueError, TypeError) as exc:
        raise AssemblyError("assembly_archive_layout_invalid", "The project’s saved layout is not valid.") from exc
    return name, document, solved


def encode_page(page_id: str, name: str, document: dict[str, Any]) -> bytes:
    return encode(document if page_id == "default" else {"name": name, "document": document})


PANEL_DEFAULTS = {"row_span": 1, "column_span": 1, "label": None, "crop": None}


def new_archive_layout(grid: dict[str, Any], *, current: dict[str, Any] | None = None) -> dict[str, Any]:
    document = new_document(**{key: grid[key] for key in ("rows", "columns", "width_mm", "height_mm")})
    document["layout"].update({key: grid[key] for key in ("gap_x_mm", "gap_y_mm") if key in grid})
    update_grid(document["layout"], grid, previous=current)
    return document
