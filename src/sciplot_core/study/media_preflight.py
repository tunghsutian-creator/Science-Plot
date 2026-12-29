"""File headers first, then exact v4 capacity once the candidate has been assembled."""

from collections import defaultdict
from pathlib import Path

from sciplot_core.current import project
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.media import header


def capacity(doc, existing=0):
    result = project.archive_size(doc)
    return dict(
        result,
        limit_bytes=project.MAX_BYTES,
        existing_bytes=existing,
        remaining_bytes=project.MAX_BYTES - result["archive_bytes"],
    )


def overflow(report, names, info):
    report.capacity = info
    report.add(
        None,
        "project_capacity",
        "Project exceeds the 256 MiB uncompressed limit.",
        field="archive_bytes",
        actual=info.get("archive_bytes", info.get("minimum_bytes")),
        expected=project.MAX_BYTES,
        panels=names,
        repair="Use separate studies for the listed groups or choose fewer assets. "
        "Multiple proposals in the same study share one cumulative limit.",
    )


def scan(doc, rows, report, *, intermediate=False):
    """Resolve references once per path. Only a proven lower bound may reject early."""
    files = {}
    owners = defaultdict(list)
    for row in rows:
        name = row.get("name")
        if not isinstance(row.get("assets", {}), dict):
            raise ValueError("Supply assets as an object.")
        for key, asset in row.get("assets", {}).items():
            field = f"assets.{key}.source"
            try:
                path = Path(asset["source"])
                if path not in files:
                    size = path.stat().st_size
                    try:
                        meta = header(path)
                    except (ValueError, OSError, SyntaxError) as exc:
                        meta = exc
                    files[path] = size, meta
                size, meta = files[path]
                if isinstance(meta, Exception):
                    raise meta
                owners[path].append(name)
                report.assets.setdefault(name, {})[key] = dict(meta, file_bytes=size)
            except (ValueError, KeyError, TypeError, OSError, SyntaxError) as exc:
                report.problem(
                    name,
                    exc,
                    field=field,
                    expected="one supported still image",
                    repair="Check the file or provide a single verified still in prepared/.",
                )
    if not owners or intermediate:
        return
    previous = {
        k: len(v) for fig in doc["figures"] for k, v in fig["spec"].get("resources", {}).items()
    }
    existing = project.archive_size(doc)["archive_bytes"]
    retained = sum(previous.values())
    # Replacing a panel can release an asset. The caller passes the retained figures only.
    sizes = {p: 4 * ((files[p][0] + 2) // 3) for p in owners}
    upper = sum(sizes.values())
    keys = set(previous.values())
    minimum = sum(set(sizes.values()) - keys)
    inspect_duplicates = existing + upper > project.MAX_BYTES
    identities = {}
    if inspect_duplicates and retained + minimum <= project.MAX_BYTES:
        # Same-sized files are not necessarily distinct. Do not trust caller-supplied hashes.
        counts = defaultdict(int)
        for length in sizes.values():
            counts[length] += 1
        for p, length in sizes.items():
            if counts[length] > 1 or length in keys:
                identities[p] = file_sha256(p)
        minimum = sum(
            {
                identities.get(p, p): length
                for p, length in sizes.items()
                if identities.get(p) not in previous
            }.values()
        )
        upper = minimum
    info = dict(
        existing_bytes=existing,
        limit_bytes=project.MAX_BYTES,
        remaining_bytes=project.MAX_BYTES - existing,
        minimum_bytes=retained + minimum,
        min_new_asset_bytes=minimum,
        max_new_asset_bytes=upper,
    )
    report.capacity = info
    # Existing metadata may shrink when replacing or regrouping panels. Only the
    # retained and new asset payloads are an unconditional lower bound.
    if retained + minimum > project.MAX_BYTES:
        overflow(report, list(report.assets), info)
