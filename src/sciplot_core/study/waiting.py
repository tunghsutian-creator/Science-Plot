"""Wait for a replyable figure question without holding the study lock."""

import os
from pathlib import Path
from time import monotonic, sleep

from . import INDEX, archive, board, canvas, discuss, handle, local, paper


def _pending(item):
    return item and item["status"] == "pending" and not item["stale"]


def _query(folder, number):
    state = local._index(folder)
    config = state["config"]
    canvas._figure(config, number)
    item = discuss.state(config, number, state["files"])
    if not _pending(item):
        return None
    # Only an actual candidate merits a full source check. The user may have
    # withdrawn it or another reader may have replied since the index was read.
    try:
        result = handle(folder, dict(op="discuss", number=number, id=item["id"]))
    except board.Conflict:
        return None
    return result if _pending(result["discussion"]) else None


def wait_for_discussion(path, request):
    if request.get("op") != "discuss" or request.keys() != {"op", "number", "wait"}:
        raise ValueError("wait 仅用于按图号查询讨论，只需提供 op、number、wait")
    number = paper._number(request["number"])
    seconds = request["wait"]
    if type(seconds) is not int or not 1 <= seconds <= 120:
        raise ValueError("wait 应为 1 到 120 之间的整数秒")
    folder = Path(path).expanduser()
    archive._check_links(folder)
    folder = folder.resolve(strict=True)
    original = folder.lstat()
    deadline = monotonic() + seconds
    stamp = None
    while True:
        if not os.path.samestat(original, folder.lstat()):
            raise ValueError("课题目录已更换，请重新打开")
        # The writer replaces the index atomically. Stamp it before reading so a
        # concurrent update is never mistaken for one we already checked.
        current = local._stamp(folder / INDEX)
        if current != stamp:
            stamp = current
            if result := _query(folder, number):
                return result
        remaining = deadline - monotonic()
        if remaining <= 0:
            return dict(number=number, waiting=False, timeout=True)
        sleep(min(local._LIVE_INTERVAL, remaining))
