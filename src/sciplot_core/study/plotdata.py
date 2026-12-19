"""One physical drawing table per version, independent of instrument sources."""

from collections import defaultdict, deque
from contextlib import contextmanager
import hashlib
from itertools import count
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unicodedata

from . import archive, inventory as inv

ROOT = "绘图数据"
TYPES = {".csv", ".tsv", ".xlsx"}
FIELDS = {
    "file",
    "figure",
    "title",
    "series",
    "included",
    "excluded",
    "specimen_column",
}


def _id(value):
    return unicodedata.normalize("NFC", inv.name(value))


def _group(topic, row):
    return topic, row["figure"].casefold(), row["series"]


def _metadata(raw):
    inv.fields(raw, FIELDS)
    filename = archive._name(raw.get("file"))
    if Path(filename).suffix.lower() not in TYPES or len(filename.encode()) > 230:
        raise ValueError("绘图数据只收 CSV、TSV 或 XLSX，请使用简短的文件名")
    figure = _id(raw.get("figure")).removeprefix("图").strip()
    inv.name(figure)
    series = raw.get("series", "")
    if series != "":
        series = _id(series)
    title = inv.text(raw.get("title", Path(filename).stem), 140)
    if not title.isprintable():
        raise ValueError("请使用单行表名")
    selected = raw.get("included", [])
    rejected = raw.get("excluded", [])
    if not isinstance(selected, list) or not isinstance(rejected, list):
        raise ValueError("试样清单须为列表")
    keep = [_id(s) for s in selected]
    seen = set(keep)
    if len(seen) != len(keep):
        raise ValueError("入图清单出现重复试样")
    excluded = []
    for item in rejected:
        inv.fields(item, {"specimen", "reason"})
        specimen = _id(item.get("specimen"))
        if specimen in seen:
            raise ValueError("同一试样不能重复登记或同时纳入和排除")
        seen.add(specimen)
        excluded.append(
            dict(specimen=specimen, reason=inv.text(item.get("reason"), 240))
        )
    column = raw.get("specimen_column", "")
    if seen or column != "":
        column = inv.text(column, 100)
        if not keep:
            raise ValueError("有试样列的表须登记入图清单")
    return dict(
        figure=figure,
        series=series,
        title=title,
        draft=filename,
        included=keep,
        excluded=excluded,
        specimen_column=column,
    )


def _digest(folder, path):
    from .local import _open

    rel = Path(path)
    if rel.parent != Path(ROOT) or rel.suffix.lower() not in TYPES:
        raise ValueError("绘图表路径无效")
    archive._name(rel.name)
    with _open(folder / rel) as (stream, _):
        return hashlib.file_digest(stream, "sha256").hexdigest()


def intact(folder, row):
    try:
        return _digest(folder, row["path"]) == row["sha256"]
    except (ValueError, OSError):
        return False


def catalog(folder, records, config, topics):
    from .relay import current

    seen = set()
    for record in records:
        for item in record.get("relay", {}).get("plot_data", []):
            key = _group(record["topic"], item)
            yield dict(
                **{k: v for k, v in item.items() if k != "draft"},
                receipt=record["path"],
                topic=record["topic"],
                at=record["at"],
                current=key not in seen,
                outdated=not current(record, config, topics)
                or not intact(folder, item),
            )
            seen.add(key)


def _current_tables(folder, records, config, topics):
    # Identical files are deduplicated. A path alone need not identify its study.
    tables = defaultdict(dict)
    for row in catalog(folder, records, config, topics):
        if row["current"]:
            tables[row["path"]][row["receipt"]] = row
    return tables


def pin_references(folder, req, config, topics, records):
    """Bind a consuming topic to explicit versions published by other topics."""
    topic = inv.name(req["topic"])
    before = config["topics"].get(topic, {}).get("table_refs", {})
    refs = req.get("table_refs", [dict(path=p, receipt=r) for p, r in before.items()])
    if not isinstance(refs, list):
        raise ValueError("table_refs 应为列表。")
    if not refs:
        return {}
    tables = _current_tables(folder, records, config, topics)
    pins = {}
    for ref in refs:
        if isinstance(ref, str):
            path = ref
            choices = tables[path]
            if len(choices) > 1:
                raise ValueError(
                    "同一绘图表有多条当前记录，请同时给出 path 和 receipt。"
                )
            row = next(iter(choices.values()), None)
        elif (
            isinstance(ref, dict)
            and set(ref) == {"path", "receipt"}
            and all(isinstance(v, str) for v in ref.values())
        ):
            path = ref["path"]
            row = tables[path].get(ref["receipt"])
        else:
            raise ValueError("请用绘图表路径，或同时给出 path 和 receipt。")
        if not row or row["outdated"] or row["topic"] == topic or path in pins:
            raise ValueError("请核对所引用的其他主题的当前绘图表，勿重复引用同一路径。")
        # A receipt pins the path, bytes, group, source context and ownership.
        pins[path] = row["receipt"]
    owners = {rec["path"]: rec["topic"] for rec in records}
    pending = list(pins.values())
    seen = set()
    while pending:
        owner = owners[pending.pop()]
        if owner == topic:
            raise ValueError("绘图表不能在主题间循环引用。")
        if owner not in seen:
            seen.add(owner)
            pending.extend(config["topics"][owner].get("table_refs", {}).values())
    return {"table_refs": pins}


def project(folder, config, files, records):
    """Propagate source and version changes without rebinding existing claims."""
    topics, pending = inv.project(config, files)
    if not any(card.get("table_refs") for card in topics.values()):
        return topics, pending
    tables = _current_tables(folder, records, config, topics)
    readers = defaultdict(list)
    for name, card in topics.items():
        for path, receipt in card.get("table_refs", {}).items():
            row = tables[path].get(receipt)
            if not row or row["outdated"]:
                card["stale"].append(path)
            else:
                readers[row["topic"]].append((name, path))
    # A table can itself have been derived from another referenced table.
    queue = deque(k for k, v in topics.items() if v["stale"])
    while queue:
        for name, path in readers[queue.popleft()]:
            stale = topics[name]["stale"]
            if not stale:
                queue.append(name)
            stale.append(path)
    return topics, pending


def lookup(req, rows):
    history = req.get("history", False)
    if type(history) is not bool:
        raise ValueError("history 须为布尔值")
    filt = {k: _id(req[k]) for k in ("topic", "figure") if k in req}
    if "series" in req:
        filt["series"] = _id(req["series"]) if req["series"] != "" else ""
    if "figure" in filt:
        filt["figure"] = filt["figure"].removeprefix("图").strip().casefold()
    for row in rows:
        if (row["current"] or history) and all(
            (row[k].casefold() if k == "figure" else row[k]) == v
            for k, v in filt.items()
        ):
            yield row


def _commit_file(directory, source, original, linked):
    raw = Path(original)
    for number in count(1):
        name = original if number == 1 else f"{raw.stem} · v{number}{raw.suffix}"
        try:
            os.link(source, name, dst_dir_fd=directory, follow_symlinks=False)
        except FileExistsError:
            continue
        linked.append((name, source.lstat()))
        source.unlink()
        return f"{ROOT}/{name}"


@contextmanager
def publish(folder, meta, files, specs, records, topic):
    """Only explicit, completed tables move to the project shelf, before the receipt."""
    if not isinstance(specs, list) or len(specs) > 32:
        raise ValueError("plot_data 须为至多 32 份绘图表的列表")
    if not specs:
        yield files
        return
    if meta["status"] != "done" or Path(meta["workdir"]).parent != Path(
        archive.WORKSPACE
    ):
        raise ValueError("须在带收件箱的课题中完成本轮工作后登记绘图表")
    rows = [_metadata(raw) for raw in specs]
    selected = {r["draft"] for r in rows}
    if len(selected) != len(rows) or len({_group(topic, r) for r in rows}) != len(rows):
        raise ValueError("每轮同一图号与组别只登记一份绘图表")
    by_name = {Path(p).name: Path(p) for p in files}
    if not selected.issubset(by_name):
        raise ValueError("请提供本轮工作区中的绘图表文件名")
    remaining = [p for p in files if Path(p).name not in selected]
    other = {
        archive._digest(Path(p)) for p in remaining if Path(p).suffix.lower() in TYPES
    }
    older = [
        (rec["topic"], item)
        for rec in records
        for item in rec.get("relay", {}).get("plot_data", [])
    ]
    dest = folder / ROOT
    if dest.is_symlink():
        raise ValueError("绘图数据目录不能是链接")
    with TemporaryDirectory(dir=folder, prefix=".绘图表-") as tmp:
        for row in rows:
            src = by_name[row["draft"]]
            staged = Path(tmp) / src.name
            digest = archive._copy(src, staged)
            if not staged.stat().st_size or digest in other:
                raise ValueError("绘图表为空或存在重复副本")
            other.add(digest)
            row["sha256"] = digest
            if row["specimen_column"]:
                from .tablecheck import validate

                validate(
                    staged, row["specimen_column"], row["included"], row["excluded"]
                )
            prior = next(
                (old for t, old in older if _group(t, old) == _group(topic, row)), None
            )
            if prior and prior["specimen_column"]:
                if not row["specimen_column"]:
                    raise ValueError("新版本须保留试样清单")
                covered = set(row["included"]) | {
                    r["specimen"] for r in row["excluded"]
                }
                original = set(prior["included"]) | {
                    r["specimen"] for r in prior["excluded"]
                }
                if not original.issubset(covered):
                    raise ValueError("减少试样前请明确排除编号和理由")
            same = next(
                (
                    old
                    for _, old in older
                    if old["sha256"] == digest and intact(folder, old)
                ),
                None,
            )
            if same:
                row["path"] = same["path"]
        dest.mkdir(mode=0o700, exist_ok=True)
        with archive._directory_fd(folder, Path(ROOT)) as fd:
            linked = []
            try:
                for row in rows:
                    if "path" not in row:
                        row["path"] = _commit_file(
                            fd, Path(tmp) / row["draft"], row["draft"], linked
                        )
                    if not intact(folder, row):
                        raise ValueError("绘图表保存后校验失败")
                meta["plot_data"] = rows
                yield remaining
            except BaseException:
                # After a receipt has landed, keep its tables even when returning
                # the result failed. Recovery will close that workdir on resume.
                if any(
                    rec.get("relay", {}).get("workdir") == meta["workdir"]
                    for rec in archive.history(folder)
                ):
                    raise
                for name, initial in linked:
                    try:
                        found = os.stat(name, dir_fd=fd, follow_symlinks=False)
                        if (
                            stat.S_ISREG(found.st_mode)
                            and os.path.samestat(initial, found)
                            and initial.st_mtime_ns == found.st_mtime_ns
                        ):
                            os.unlink(name, dir_fd=fd)
                    except OSError:
                        pass
                raise
