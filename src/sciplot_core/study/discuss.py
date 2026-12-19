"""Figure-scoped discussion. A proposed layout never changes the canvas by itself."""

import hashlib
import json
import secrets

from . import board, canvas, inventory as inv, paper

FIELDS = {"number", "generation", "action", "labels", "text", "id", "moves"}
_ACTIONS = {
    "ask": {"labels", "text"},
    "reply": {"id", "text", "moves"},
    "accept": {"id"},
    "dismiss": {"id"},
}
_OPEN = {"pending", "proposed"}
_HISTORY = 3


def _check(req):
    action = req.get("action")
    if not isinstance(action, str) or action not in _ACTIONS:
        raise ValueError("未知的画布讨论操作")
    inv.fields(req, {"op", "number", "generation", "action"} | _ACTIONS[action])
    return action


def references(req, config):
    if req["op"] == "discuss" and _check(req) == "dismiss":
        return set()
    number = paper._number(req.get("number"))
    keys = set(canvas._figure(config, number)["pins"])
    keys.update(config.get("canvases", {}).get(number, {}).get("pins", {}))
    return {k for k in keys if not k.startswith("成果/")}


def _basis(config, number):
    """Bind to this figure's actual sources, crops, placements and outline only."""
    figure = canvas._figure(config, number)
    draft = config.get("canvases", {}).get(number)
    data = json.dumps(
        [figure, draft], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(data.encode()).hexdigest()


def invalidate(config):
    # Restoring coordinates after another edit must not revive an old proposal.
    for number, item in config.get("discussions", {}).items():
        if item["status"] in _OPEN and item["basis"] != _basis(config, number):
            item["stale"] = True


def state(config, number, files):
    """Public snapshot for the browser and event stream, excluding internal pins."""
    item = config.get("discussions", {}).get(number)
    if not item:
        return None
    stale = bool(
        item.get("stale")
        or item["basis"] != _basis(config, number)
        or canvas.state(config, number, files)["outdated"]
    )
    result = {k: v for k, v in item.items() if k != "basis"}
    result["stale"] = stale
    return result


def _check_id(item, req):
    if not item or req.get("id") != item["id"]:
        raise board.Conflict("讨论已更新，请重新选择当前问题")


def _scope(config, number, files, req):
    previous = state(config, number, files)
    if previous and previous["status"] in _OPEN:
        raise board.Conflict("还有问题或建议待处理，请先处理或撤回")
    layout = canvas.state(config, number, files)
    if layout["outdated"]:
        raise ValueError("请先复核提纲和素材")
    labels = req.get("labels")
    available = {t["label"] for t in layout["tiles"]}
    if (
        not isinstance(labels, list)
        or not 1 <= len(labels) <= len(available)
        or not all(isinstance(k, str) and k in available for k in labels)
        or len(labels) != len(set(labels))
    ):
        raise ValueError("请选择画布中已有的分图，每个编号只能选一次")
    return previous, labels, layout


def _question(config, number, files, req):
    previous, labels, _ = _scope(config, number, files, req)
    item = dict(
        id=secrets.token_hex(8),
        labels=list(labels),
        text=inv.text(req.get("text"), 500).strip(),
        status="pending",
        basis=_basis(config, number),
    )
    if previous:
        history = previous.pop("history", [])
        item["history"] = [previous, *history[: _HISTORY - 1]]
    return item


def _moves(config, number, files, labels, moves):
    # Apply all coordinates to an in-memory copy first. Swapping panels is valid
    # even though an intermediate, sequential implementation would overlap.
    _, _, tiles = canvas._moved(config, number, files, moves)
    if any(m["label"] not in labels for m in moves):
        raise ValueError("只能调整选中的分图")
    canvas.check_overlap(tiles)
    placed = {t["label"]: t for t in tiles}
    return [{k: placed[m["label"]][k] for k in m} for m in moves]


def selection(config, req, files):
    """Validate a transient suggestion against this exact canvas, without storing it."""
    number = paper._number(req.get("number"))
    _, labels, layout = _scope(config, number, files, req)
    moves = _moves(config, number, files, labels, req.get("moves"))
    current = {t["label"]: t for t in layout["tiles"]}
    if not any(
        value != round(current[m["label"]][key], 7)
        for m in moves
        for key, value in m.items()
        if key != "label"
    ):
        raise ValueError("建议没有实际改变分图位置或尺寸")
    return number, moves


def write(config, req, files, records):
    number = paper._number(req.get("number"))
    action = _check(req)
    if action == "ask":
        item = _question(config, number, files, req)
    else:
        current = config.get("discussions", {}).get(number)
        _check_id(current, req)
        item = dict(current)
        if item["status"] not in _OPEN:
            raise board.Conflict("这条讨论已结束，请另发问题")
        if action == "dismiss":
            item["status"] = "dismissed"
        elif state(config, number, files)["stale"]:
            raise board.Conflict("提纲、素材或布局已变化，请撤回并重新提问")
        elif action == "reply":
            if item["status"] != "pending":
                raise board.Conflict("已经有建议待确认")
            item["reply"] = inv.text(req.get("text"), 1000).strip()
            item["status"] = "answered"
            if "moves" in req:
                item["moves"] = _moves(
                    config, number, files, item["labels"], req["moves"]
                )
                item["status"] = "proposed"
        else:
            if item["status"] != "proposed":
                raise board.Conflict("当前没有可采纳的排布建议")
            moves = _moves(config, number, files, item["labels"], item["moves"])
            canvas.write(config, dict(number=number, moves=moves), files, records)
            item.update(status="accepted", basis=_basis(config, number))
    config.setdefault("discussions", {})[number] = item


def _brief(item):
    # Earlier exchanges inform a follow-up. Their coordinates cannot be replayed.
    if item.get("history"):
        history = []
        for older in item["history"][:2]:
            row = {k: older[k] for k in ("status", "labels", "stale")}
            for k in ("text", "reply"):
                if k in older:
                    row[k] = older[k] if len(older[k]) <= 150 else older[k][:149] + "…"
            history.append(row)
        item = dict(item, history=history)
    return item


def read(config, req, files, *, browser=False):
    if "action" not in req:
        inv.fields(req, {"op", "number", "id"})
    number = paper._number(req.get("number"))
    figure = canvas._figure(config, number)
    item = state(config, number, files)
    if "id" in req:
        _check_id(item, req)
    if browser:
        return dict(
            number=number, discussion=item, canvas=canvas.state(config, number, files)
        )
    if req.get("action") == "reply":
        # The sender already has the exchange. Do not echo it or earlier turns.
        return dict(number=number, discussion={k: item[k] for k in ("id", "status")})
    result = dict(number=number, discussion=_brief(item) if item else None)
    if not item or item["status"] != "pending" or item["stale"]:
        return result
    compact = canvas.read(config, dict(number=number, compact=True), files)
    result.update(
        title=figure["title"],
        aspect=compact["aspect"],
        selected={
            p["label"]: p["text"]
            for p in figure["panels"] or [dict(label="", text=figure["title"])]
            if p["label"] in item["labels"]
        },
        layout={t["label"]: [t[k] for k in canvas.GEOMETRY] for t in compact["tiles"]},
        reply_format='用 discuss 带 number、generation、id、action="reply"、text。layout 为左上起算的 [x,y,w,h] 比例。可选 moves 只填选中分图的 label 与改动坐标，不重叠。只提交建议，留给研究者采纳。',
    )
    return result
