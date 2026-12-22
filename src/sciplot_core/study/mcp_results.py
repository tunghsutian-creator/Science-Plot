"""Bound complete MCP responses by wire size, never by a character offset."""

from hashlib import sha256
import json

from sciplot_core.foundation.strict_json import encode_json_line

BUDGET = 2**20 - 512


def answer(data, text=None):
    if text is None:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return dict(content=[dict(type="text", text=text)], structuredContent=data, isError=False)


def entries(value, path=()):
    """Split oversized containers at field or record boundaries."""
    entry = dict(path=path, value=value)
    if len(encode_json_line(entry)) < BUDGET // 5:
        yield entry
    elif isinstance(value, (list, dict)):
        rows = enumerate(value) if isinstance(value, list) else value.items()
        for k, child in rows:
            yield from entries(child, (*path, k))
    elif isinstance(value, str):
        # Only an individual oversized string needs chunk offsets.
        size = BUDGET // 32
        for start in range(0, len(value), size):
            yield dict(path=path, offset=start, value=value[start : start + size])
    else:
        yield entry


def bounded(result, op, cursor, *, paper):
    encoded = encode_json_line(result)
    if not cursor and len(encoded) < BUDGET:
        return result
    if op == "crop":
        raise ValueError("Choose a smaller crop to fit the 1 MiB image limit.")
    data = result["structuredContent"]
    if op in (
        "register",
        "rebuild",
        "propose",
        "init",
        "switch",
        "accept",
        "reject",
        "plate",
        "context",
    ):
        # Never request a second mutation to fetch the rest of a receipt.
        scope = "registry" if op == "register" else "full"
        summary = {
            k: data[k] for k in ("proposal_id", "status", "app", "locked_panels") if k in data
        }
        summary.update(
            read=dict(tool="sciplot_study_brief", scope=scope, paper=paper), completed=True
        )
        if op == "register":
            summary.update(registered={k: len(data[k]) for k in ("raw_files", "scripts")})
        if len(encode_json_line(answer(summary))) >= BUDGET:
            summary.pop("locked_panels", None)
        return answer(summary)
    if op not in ("catalog", "list", "inspect", "impact", "brief"):
        raise ValueError("Response exceeds 1 MiB. Request a smaller selection.")
    version = sha256(encoded).hexdigest()
    start = 0
    if cursor:
        token, offset = cursor.split(":")
        if token != version:
            raise ValueError("Result changed. Restart without cursor.")
        start = int(offset)
    rows = list(entries(data))
    if not (0 <= start < len(rows)):
        raise ValueError("Invalid cursor.")
    page = dict(total=len(rows), start=start, entries=[])
    size = 0
    for row in rows[start:]:
        size += len(encode_json_line(row))
        if size > BUDGET // 4 and page["entries"]:
            break
        page["entries"].append(row)
    end = start + len(page["entries"])
    if end < len(rows):
        page["next_cursor"] = f"{version}:{end}"
    reply = answer(page)
    if len(encode_json_line(reply)) >= BUDGET:
        raise ValueError("Individual field path exceeds response budget.")
    return reply
