"""Project tasks and journal. Completing a task never changes a research decision."""

from itertools import islice
import secrets
import unicodedata


_FIELDS = {
    "add": {"text", "topic"},
    "edit": {"id", "text", "topic"},
    "complete": {"id"},
    "reopen": {"id"},
    "remove": {"id"},
    "journal": {"text"},
}
FIELDS = {"generation", "action", "id", "text", "topic"}


class Conflict(ValueError):
    """The client edited an older study snapshot."""


def read(config):
    # A study without a board stays byte-for-byte unchanged on a board read.
    saved = config.get("board", {})
    return dict(todos=saved.get("todos", []), journal=saved.get("journal", ""))


def pending(config, topic=None):
    items = (
        item
        for item in read(config)["todos"]
        if not item["done"] and (topic is None or item["topic"] == topic)
    )
    return list(islice(items, 3))


def _text(raw, limit, label):
    if not isinstance(raw, str) or not raw.isprintable() or len(raw) > limit:
        raise ValueError(f"{label}须为不超过 {limit} 字的单行文本")
    return raw.strip()


def _task(req, topics, todos, old=None):
    text = _text(req.get("text"), 240, "待办")
    if not text:
        raise ValueError("请输入待办内容")
    topic = req.get("topic", old["topic"] if old else "")
    if not isinstance(topic, str) or (topic and topic not in topics):
        raise ValueError("请选择已有主题或留空")

    def key(value):
        # Preserve case: mPa and MPa, for example, are different units.
        return unicodedata.normalize("NFC", " ".join(value.split()))

    for item in todos:
        if (
            item is not old
            and item["topic"] == topic
            and key(item["text"]) == key(text)
        ):
            if item["done"]:
                raise ValueError("这项待办已完成，需要继续时请重新打开")
            raise ValueError("这项待办已存在")
    row = old or dict(id=secrets.token_hex(8), done=False)
    return dict(row, text=text, topic=topic)


def write(config, req, generation):
    """Apply one validated change under the study's existing exclusive lock."""
    if req.get("generation") != generation:
        raise Conflict("课题已在别处更新，请刷新后再保存")
    action = req["action"]
    if not isinstance(action, str) or action not in _FIELDS:
        raise ValueError("未知的待办操作")
    if req.keys() - {"op", "generation", "action"} - _FIELDS[action]:
        raise ValueError("请检查待办操作的字段")

    saved = read(config)
    todos = saved["todos"].copy()
    journal = saved["journal"]
    if action == "journal":
        journal = _text(req.get("text"), 160, "目标期刊")
    elif action == "add":
        todos.append(_task(req, config["topics"], todos))
    else:
        for index, item in enumerate(todos):
            if item["id"] != req.get("id"):
                continue
            if action == "remove":
                todos.pop(index)
            elif action == "edit":
                todos[index] = _task(req, config["topics"], todos, item)
            else:
                todos[index] = dict(item, done=action == "complete")
            break
        else:
            raise ValueError("找不到这项待办，请刷新后重试")

    if todos != saved["todos"] or journal != saved["journal"]:
        # Complete then reopen must not make the original generation current again.
        revision = config.get("board", {}).get("revision", 0) + 1
        config["board"] = dict(todos=todos, journal=journal, revision=revision)
