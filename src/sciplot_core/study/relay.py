"""Topic-scoped decisions and resumable work. Reads never execute or adopt a draft."""

import hashlib
import json
from pathlib import Path
import secrets

from . import archive, inventory as inv, plotdata

WRITE = {"begin", "finish", "decide"}
OPS = {
    "begin": {"topic", "generation", "goal"},
    "finish": {
        "manifest_sha256",
        "generation",
        "summary",
        "next",
        "status",
        "decisions",
        "plot_data",
        "topic_summary",
    },
    "decide": {"topic", "generation", "decisions"},
    "resume": {"topic", "offset", "limit"},
    "decisions": {"topic", "history", "offset", "limit"},
    "history": {"topic", "offset", "limit"},
}


def context(config, name):
    """Invalidate decisions even after a topic has been re-reviewed and its pins reset."""
    card = config["topics"][name]
    links = config["links"]
    linked = {k: links[k] for k in card["sources"] if k in links}
    value = json.dumps([card, linked], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()


def changes(items):
    if not isinstance(items, list) or len(items) > 12:
        raise ValueError("Expected up to 12 decision changes.")
    seen = set()
    for item in items:
        inv.fields(item, {"key", "text", "state", "reason", "basis"})
        key = inv.name(item.get("key"))
        if key in seen:
            raise ValueError("Duplicate decision key.")
        seen.add(key)
        inv.text(item.get("text"), 360)
        inv.text(item.get("reason"), 240)
        if item.get("state") not in ("open", "working", "confirmed", "retired"):
            raise ValueError(
                "Decision state must be open, working, confirmed or retired."
            )
        if item["state"] in ("confirmed", "retired") or "basis" in item:
            inv.text(item.get("basis"), 240)
    return items


def current(record, config, topics):
    topic = record["topic"]
    return (
        topic in topics
        and not topics[topic]["stale"]
        and record["relay"]["context"] == context(config, topic)
    )


def decisions(records, config, topics, topic, history=False):
    seen = set()
    for rec in records:
        if rec["topic"] != topic or "relay" not in rec:
            continue
        for item in rec["relay"]["decisions"]:
            if not history and item["key"] in seen:
                continue
            seen.add(item["key"])
            if not history and item["state"] == "retired":
                continue
            if current(rec, config, topics) or history:
                row = dict(item)
            else:
                row = dict(key=item["key"], state="review")
            if history:
                row.update(
                    receipt=rec["path"],
                    at=rec["at"],
                    current_source=current(rec, config, topics),
                )
            yield row


def concise(records, config, topics, topic):
    items = list(decisions(records, config, topics, topic))
    items.sort(key=lambda d: d["state"] not in ("review", "open"))
    return (
        {
            "decisions": items[:4],
            **({"more_decisions": len(items) - 4} if len(items) > 4 else {}),
        }
        if items
        else {}
    )


def last(records, topic=None):
    return next(
        (
            r
            for r in records
            if r.get("relay", {}).get("workdir")
            and (topic is None or topic == r["topic"])
        ),
        None,
    )


def recover(config, records):
    # A receipt may have been atomically committed just before a process died.
    active = config.get("active")
    if active and any(
        r.get("relay", {}).get("workdir") == active["workdir"] for r in records
    ):
        config.pop("active")


def _topic(req, topics):
    topic = inv.name(req.get("topic"))
    if topic not in topics:
        raise ValueError("Unknown topic.")
    return topic


def _begin(folder, req, config, topics, records):
    if "active" in config:
        raise ValueError("Work already in progress. Use resume.")
    topic = _topic(req, topics)
    if topics[topic]["stale"]:
        raise ValueError("Review the topic sources before starting.")
    previous = last(records, topic)
    goal = req.get("goal")
    if (
        "goal" not in req
        and previous
        and current(previous, config, topics)
        and previous["relay"]["status"] == "paused"
    ):
        goal = previous["relay"]["goal"]
    inv.text(goal, 240)
    archive.check_topic(folder, topic)
    # Projects with external roots only retain their original workspace contract.
    root = folder / (archive.WORKSPACE if config.get("inbox") else "工作区")
    if root.is_symlink():
        raise ValueError("Unsafe working directory.")
    root.mkdir(mode=0o700, exist_ok=True)
    path = root / secrets.token_hex(8)
    path.mkdir(mode=0o700)
    config["active"] = dict(
        topic=topic,
        workdir=str(path.relative_to(folder)),
        goal=goal,
        context=context(config, topic),
    )
    if (
        previous
        and current(previous, config, topics)
        and previous["relay"]["status"] == "paused"
    ):
        config["active"]["previous"] = previous["path"]
    return {"topic": topic, "workdir": str(path)}


def write(folder, req, config, topics, records):
    op = req["op"]
    if op == "begin":
        return _begin(folder, req, config, topics, records)
    notes = changes(req.get("decisions", []))
    drafts = None
    if op == "decide":
        topic = _topic(req, topics)
        if topics[topic]["stale"] or not notes:
            raise ValueError("Specify decisions and verify the topic sources first.")
        meta = dict(
            status="done",
            goal="更新决策",
            context=context(config, topic),
            decisions=notes,
        )
        summary = "决策记录 · " + "、".join(n["key"] for n in notes)
        todo = ""
        files = []
    else:
        if "active" not in config:
            raise ValueError("No active work. Use resume before starting.")
        active = config["active"]
        topic = active["topic"]
        summary = inv.text(req.get("summary"), 800)
        todo = req.get("next", "")
        status = req.get("status", "paused")
        if status not in ("paused", "done", "abandoned"):
            raise ValueError("Expected paused, done or abandoned.")
        if status == "paused" or todo != "":
            inv.text(todo, 500)
        if status == "abandoned":
            if notes or todo:
                raise ValueError(
                    "Abandoning keeps drafts only. Omit decisions and next."
                )
            files = []
        else:
            if topics[topic]["stale"] or active["context"] != context(config, topic):
                raise ValueError(
                    "Review sources. Abandon the outdated draft before restarting."
                )
            files = archive.collect(folder, active["workdir"])
            if Path(active["workdir"]).parent == Path(archive.WORKSPACE):
                drafts = {Path(f): Path(f).lstat() for f in files}
        meta = dict(
            status=status,
            goal=active["goal"],
            workdir=active["workdir"],
            context=active["context"],
            decisions=notes,
        )
        if "manifest_sha256" in req:
            pin = req["manifest_sha256"]
            if status == "abandoned" or not isinstance(pin, str) or len(pin) != 64:
                raise ValueError("请提供交接时保存的整页清单 SHA-256。")
            meta["manifest_sha256"] = pin
        if "previous" in active:
            meta["previous"] = active["previous"]
    if "topic_summary" in req:
        if meta["status"] != "done":
            raise ValueError("只在完成时更新主题摘要")
        meta["topic_summary"] = inv.text(req["topic_summary"], 4000)
    with plotdata.publish(
        folder, meta, files, req.get("plot_data", []), records, topic
    ) as ordinary:
        record = archive.write(
            folder,
            dict(
                topic=topic,
                generation=req["generation"],
                summary=summary,
                next=todo,
                files=ordinary,
                relay=meta,
            ),
        )
    kept = archive.release(folder, record, drafts) if drafts is not None else []
    if op == "finish":
        config.pop("active")
    return dict(
        topic=topic,
        status=meta["status"],
        receipt=record["path"],
        archived=len(files),
        recorded=len(notes),
        **({"preserved_drafts": kept} if kept else {}),
    )


def _files(record, req, page):
    base = Path(record["path"]).parent
    files = [str(Path(f["path"]).relative_to(base)) for f in record["files"]]
    result = dict(folder=str(base), files=page(req, files))
    if str(Path(archive.PAGE_DIR) / "manifest.json") in files:
        info = dict(directory=archive.PAGE_DIR)
        pin = record["relay"].get("manifest_sha256")
        if pin:
            info["manifest_sha256"] = pin
        else:
            info["manifest_pinned"] = False
        result["manuscript"] = info
    return result


def _replacement(folder, config, records, topic, tables):
    """A pending task may be current even when its old output is not."""
    if not tables or config.get("active"):
        return None
    latest = next((r for r in records if r["topic"] == topic), None)
    meta = latest.get("relay", {}) if latest else {}
    if meta.get("status") != "paused" or meta["context"] != context(config, topic):
        return None
    # A damaged table, including a second one outside the first page, always wins.
    # With current inputs and intact files, outdated can only mean old context.
    if not all(plotdata.intact(folder, row) for row in tables):
        return None
    return dict(goal=meta["goal"], next=latest["next"], receipt=latest["path"])


def read(folder, req, config, topics, records, page, flag):
    topic = _topic(req, topics) if "topic" in req else None
    op = req["op"]
    if op == "decisions":
        if topic is None:
            raise ValueError("Specify a decision topic.")
        return page(
            req, list(decisions(records, config, topics, topic, flag(req, "history")))
        )
    if op == "history":
        return page(
            req,
            [
                dict(
                    topic=r["topic"],
                    at=r["at"],
                    receipt=r["path"],
                    status=r.get("relay", {}).get("status", "archive"),
                )
                for r in records
                if topic is None or topic == r["topic"]
            ],
        )
    active = config.get("active")
    pending = active and (not topic or active["topic"] == topic)
    if pending:
        topic = active["topic"]
    previous = last(records, topic)
    if not topic and previous:
        topic = previous["topic"]
    if not topic:
        return dict(state="empty", topics=list(topics))
    body = dict(topic=topic)
    if topics[topic]["stale"]:
        task = _replacement(
            folder, config, records, topic, topics[topic].get("_table_review")
        )
        if task:
            body["replacement"] = task
        return dict(
            **body,
            state="review",
            sources=page(req, topics[topic]["stale"]),
            **({"draft": active["workdir"]} if pending else {}),
        )
    if pending:
        if active["context"] != context(config, topic):
            return dict(**body, state="review", draft=active["workdir"])
        working = folder / active["workdir"]
        drafts = archive.collect(folder, active["workdir"])
        body.update(
            state="draft",
            goal=active["goal"],
            workdir=str(working),
            unarchived=page(req, [str(Path(d).relative_to(working)) for d in drafts]),
        )
    if (
        previous
        and (not pending or active.get("previous") == previous["path"])
        and current(previous, config, topics)
    ):
        meta = previous["relay"]
        if not pending:
            body.update(state=meta["status"], goal=meta["goal"])
            if "previous" in meta:
                body["previous"] = meta["previous"]
        if meta["status"] != "abandoned":
            body.update(
                summary=previous["summary"],
                next=previous["next"],
                **_files(previous, req, page),
            )
    elif not pending:
        body.update(state="review" if previous else "empty")
    body.update(concise(records, config, topics, topic))
    return body


WORKFLOW = {
    "begin": {"op": "begin", "generation": "G", "topic": "主题", "goal": "目标"},
    "finish": {
        "op": "finish",
        "generation": "G",
        "summary": "进展",
        "status": "paused",
        "next": "下一步",
        "decisions": [
            {"key": "短标识", "state": "open", "text": "未决问题", "reason": "原因"}
        ],
    },
    "rules": [
        "G 用最近一次核对的 generation，冲突先 resume。每次只开一项工作。draft 沿用 workdir，无须 begin。只把本轮成果写入 workdir，同类相同内容只留一份。",
        "finish 自动归档。隐藏工作区中已校验且未变的成果归档后只保留在成果目录。接续时用 resume 返回的 folder 和 files 查阅。preserved_drafts 列出需核对的保留文件。",
        "paused 必填 next，完成用 done 可省略 next。abandoned 放弃并保留草稿。decisions 可省略。同一主题同 key 会更新，旧版可追溯。",
        "open 未决，working 暂用。confirmed 研究者确认或 retired 撤销必须另给 basis 写明确依据。仅记录决策用 decide 加 topic、generation、decisions。",
        "decisions 加 topic 查看当前决定，加 history=true 追溯。history 查回执。find 支持 query 或 where 精确字段、path=true。",
    ],
}
