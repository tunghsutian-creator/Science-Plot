"""Resolve a study selection for an offline, editable panel or full page."""

from copy import deepcopy
from hashlib import file_digest, sha256
import json
import re
from pathlib import Path

from sciplot_core.current import project, publication, study_panel, study_page
from . import archive, board, canvas, inventory, paper, plotdata, redraw, relay


def _apply_choice(folder, config, records, recipe):
    """Apply only the archived redraw attached to this tile, never a preview.

    The table is always resolved afresh. The receipt may supply presentation
    only if it describes those same inputs, including the sample palette.
    """
    tile = recipe["original"]
    asset = tile["asset"]
    if not asset or not asset.startswith("成果/"):
        return
    record = next(
        (rec for rec in records if any(f["path"] == asset for f in rec["files"])),
        None,
    )
    linked = config.get("redraws", {}).get(asset)
    if not linked and (not record or record["topic"] != "分图草稿"):
        return
    target = recipe["number"] + recipe["label"]
    error = f"图 {target} 已采纳的分图与重绘记录不匹配，请重新核对并采纳。"
    if (
        not linked
        or linked.get("target") != target
        or not record
        or record["topic"] != "分图草稿"
        or tile["crop"] != [0, 0, 1, 1]
    ):
        raise ValueError(error)
    files = {row["path"]: row["sha256"] for row in record["files"]}
    pins = config["canvases"][recipe["number"]]["pins"]
    metadata = [path for path in files if path.endswith(".json")]
    if len(files) != 2 or len(metadata) != 1 or pins.get(asset) != files[asset]:
        raise ValueError(error)
    path = metadata[0]
    # history() checked the pair together. Pin the bytes we actually parse too.
    with archive._open(folder / path) as stream:
        raw = stream.read()
    if sha256(raw).hexdigest() != files[path]:
        raise board.Conflict("重绘记录已变化，请刷新后重试。")
    try:
        saved = json.loads(raw)
        same = (
            "number",
            "label",
            "source",
            "identifiers",
            "canAccept",
            "data",
            "corroborated",
        )
        if (
            saved["generation"] != record["generation"]
            or any(project.digest(saved[k]) != project.digest(recipe[k]) for k in same)
            or not isinstance(saved["style"], str)
        ):
            raise ValueError(error)
        recipe.update(
            style=saved["style"], aspect=saved["aspect"], accepted=files[path]
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(error) from exc


def _data_difference(stream, doc):
    """Locate the first changed column without trusting labels in a failed file."""
    from sciplot_core.current.observations import changed_cells
    from sciplot_core.foundation.strict_json import decode_json

    stream.seek(0)
    try:
        raw = decode_json(stream.read())
        panels = raw["figures"] if "study_page" in doc else [raw]
        for before, after in zip(doc["figures"], panels, strict=True):
            for name, dataset in before["datasets"].items():
                cols = dataset["columns"]
                now = after["datasets"][name]["columns"]
                where = dict(panel=before["name"], dataset=name)
                for key, column in cols.items():
                    candidate = now[key]
                    if candidate["unit"] != column["unit"]:
                        return dict(
                            where, column=key, field="unit", expected=column["unit"]
                        )
                    if not isinstance(candidate["values"], list):
                        return dict(where, column=key, field="values")
                    length = len(candidate["values"])
                    if length != len(column["values"]):
                        return dict(
                            where,
                            column=key,
                            field="count",
                            expected=len(column["values"]),
                            actual=length,
                        )
                change = next(changed_cells(cols, now), None)
                if change:
                    column, row, *_ = change
                    return dict(where, column=column, field="value", row=row)
    except (ValueError, KeyError, IndexError, TypeError, RecursionError, OverflowError):
        pass
    return {}


def _verify_delivery(req, path, generation, doc):
    """Only compare a known set of output files against the original receipt."""
    from sciplot_core.current.snapshot import DeliveryError
    from .local import _open

    receipt = req["delivery"]
    allowed = set(
        publication.panel_files("figure", True, with_data=True, csv=False).values()
    )
    if (
        not isinstance(receipt, dict)
        or set(receipt) != {"project_generation", "files"}
        or not isinstance(receipt["files"], dict)
        or not {"figure.pdf"} <= set(receipt["files"]) <= allowed
        or not all(
            isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v)
            for v in receipt["files"].values()
        )
    ):
        raise ValueError("请使用原始另存或导出回执中的 delivery。")
    if receipt["project_generation"] != generation:
        raise DeliveryError([dict(file=path.name, issue="generation_mismatch")])
    root = path.parent
    if "artifacts_dir" in req:
        if (
            not isinstance(req["artifacts_dir"], str)
            or not req["artifacts_dir"].strip()
        ):
            raise ValueError("请指定导出目录。")
        root = Path(req["artifacts_dir"]).expanduser().absolute()
        archive._check_links(root)
        root = root.resolve(strict=True)
    issues = []
    for name in sorted(allowed):
        file = root / name
        expected = receipt["files"].get(name)
        if expected is None:
            if file.is_symlink() or file.exists():
                issues.append(dict(file=name, issue="unlisted_artifact"))
            continue
        try:
            with _open(file) as (stream, stat):
                actual = file_digest(stream, "sha256").hexdigest()
                details = {}
                if (
                    actual != expected
                    and name == "figure.data.json"
                    and stat.st_size <= 8 * 1024 * 1024
                ):
                    details = _data_difference(stream, doc)
                inventory._verify(file.lstat(), stat)
        except (ValueError, OSError):
            issues.append(dict(file=name, issue="missing_or_unsafe"))
            continue
        if actual != expected:
            issues.append(dict(file=name, issue="file_mismatch", **details))
    if issues:
        raise DeliveryError(issues)


def handle(folder, req, old, files, topics, records, generation):
    whole = req["op"] == "page_project"
    common = {"op", "number", "generation"}
    if not whole:
        common.add("label")
    manuscript = whole and set(req) - {"submission"} == common | {
        "check",
        "manifest_sha256",
    }
    if not manuscript and set(req) not in (
        common | {"out"},
        common | {"check"},
        common | {"check", "delivery"},
        common | {"check", "delivery", "artifacts_dir"},
    ):
        raise ValueError("请指定图号、分图、课题版本和新目录，或指定要核验的工程。")
    if req["generation"] != generation:
        raise board.Conflict("课题或素材已变化，请刷新后再试")
    number = paper._number(req["number"])
    config = old["config"]

    def panel(local, scan, current, label):
        query = dict(
            op="redraw",
            number=number,
            label=label,
            action="preview",
            style="auto",
            generation=generation,
        )
        redraw.validate(query)
        redraw.verify(folder, query, local, scan)
        recipe = redraw.prepare(folder, query, local, scan, current, records)
        _apply_choice(folder, local, records, recipe)
        return study_panel.create(recipe)

    def resolve(scan, current):
        local = deepcopy(config)
        if not whole:
            return panel(local, scan, current, req["label"])
        layout = canvas.state(local, number, scan)
        figures = []
        for tile in layout["tiles"]:
            label = tile["label"]
            try:
                item = panel(local, scan, current, label)
            except board.Conflict:
                raise
            except ValueError as err:
                raise ValueError(f"图 {number}{label} 无法另存。{err}") from err
            figures.append(item["figures"][0])
        return study_page.create(number, layout, figures)

    def binding(d):
        if whole:
            return study_page.binding(d) if "study_page" in d else None
        if (
            "study_page" not in d
            and len(d["figures"]) == 1
            and "study_panel" in d["figures"][0]
        ):
            return study_panel.binding(d["figures"][0])
        return None

    doc = resolve(files, topics)
    signature = binding(doc)

    def recheck():
        scan = inventory.scan(folder, config, files)
        current, _ = plotdata.project(folder, config, scan, records)
        if scan != files or archive.history(folder) != records:
            raise board.Conflict("资料或归档已变化，请重新核对。")
        other = resolve(scan, current)
        if binding(other) != signature:
            raise board.Conflict("分图或来源发生变化，请刷新后重试。")

    if "check" in req:
        if not isinstance(req["check"], str):
            raise ValueError("请选择要核验的工程。")
        if manuscript:
            from sciplot_core.current.manuscript import verify_release

            digest = req["manifest_sha256"]
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("请提供交接时在包外保存的 manifest_sha256。")
            root = Path(req["check"]).expanduser().absolute()
            archive._check_links(root)
            if not root.is_dir():
                raise ValueError("请指定整页交接目录。")
            release = verify_release(root, digest)
            path = Path(release["project_file"])
        else:
            path = project.project_path(req["check"])
        loaded, gen = project.read(path)
        guards = {path: gen}
        if manuscript:
            if release["generation"] != gen:
                raise board.Conflict("交接工程已改变，请重新核对。")
            guards[root / "manifest.json"] = digest
        if binding(loaded) != signature:
            raise ValueError("工程与当前课题的分图或来源不一致。")
        extra = {}
        if "submission" in req:
            from . import submission_files

            def confirm():
                recheck()
                publication.recheck(guards)

            extra["submission"] = submission_files.prepare(
                req["submission"],
                loaded,
                gen,
                root.resolve(),
                digest,
                figure=canvas._figure(config, number),
                protected=(folder, *map(Path, config["roots"].values())),
                confirm=confirm,
            )
        else:
            recheck()
            if "delivery" in req:
                _verify_delivery(req, path, gen, loaded)
            publication.recheck(guards)
            extra = (
                {"page": study_page.overview(loaded)}
                if whole
                else {"panel": loaded["figures"][0]["name"]}
            )
        return dict(
            **extra,
            generation=generation,
            project_generation=gen,
            verified=True,
            delivery_verified=manuscript or "delivery" in req,
            **({"manifest_sha256": digest} if manuscript else {}),
        )

    dest = publication.destination(req["out"], portable=True)
    if any(dest.is_relative_to(Path(p).resolve()) for p in config["roots"].values()):
        raise ValueError("不能将工程写入原始资料目录。")
    if dest.is_relative_to(folder):
        active = config.get("active")
        if not active:
            raise ValueError("请使用当前工作区的新子目录或课题外的新目录。")
        topic = active["topic"]
        workspace = active["workdir"]
        files_in_work = archive.collect(folder, workspace)
        if (
            dest.parent != folder / workspace
            or dest.name.startswith((".", "~$"))
            or dest.name.casefold() in {"tmp", "temp"}
            or files_in_work
            or topics[topic]["stale"]
            or active["context"] != relay.context(config, topic)
            or any(
                fig["sources"][0]["file"] not in config["topics"][topic]["sources"]
                for fig in doc["figures"]
            )
        ):
            raise ValueError("请在包含本表的有效主题内，使用空工作区的新子目录。")
    result = (study_page if whole else study_panel).publish(
        doc, dest, {}, recheck=recheck
    )
    return dict(generation=generation, folder=str(dest), **result)
