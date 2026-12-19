"""Prove both public files can be reproduced without review-only additions."""

from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unicodedata import normalize
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile

from . import journal, page_release, study_page
from .snapshot import DeliveryError

_PRIVATE = re.compile(
    r"file\s*:|(?:[a-z]:|~)/|//[^/ ]+/|/(?:users|volumes|home|private|tmp|var|mnt|root|opt)/"
    r"|(?:^|[\s(])(?:\.{1,2}/|/[^\s/]+/)"
    r"|(?:^|/)(?:internal/|trace\.xlsx|paper\.sciplot|figure\.data\.json)",
    re.I,
)
UNFINISHED = re.compile(
    r"(?<![a-z0-9])(?:todo|tbd|fixme|placeholder)(?![a-z0-9])|待补|待定|待确认|待核|未完成|占位|仅基准",
    re.I,
)


def _label(value):
    if isinstance(value, str):
        text = normalize("NFKC", unquote(value)).replace("\\", "/")
        if _PRIVATE.search(text) or UNFINISHED.search(text):
            raise ValueError("图表文字含本地路径、内审标记或待补内容，请先核对。")


def _pdf_parts(raw):
    """Leave Quartz drawing objects and xref entries intact. Ignore only volatile fields."""
    body, sep, tail = raw.rpartition(b"/Producer ")
    if not sep:
        return None
    # The producer is ASCII or a PDF-escaped UTF-16BE string on localized macOS.
    m = re.fullmatch(
        rb"\(((?:\\.|[^\\()]){1,512})\)\s+/CreationDate\s+\(D:[0-9Z'+-]+\)"
        rb"\s+/ModDate\s+\(D:[0-9Z'+-]+\)\s+>>\nendobj\n"
        rb"(xref\n.+?trailer\n.+?)/ID \[ <[a-f0-9]{32}>\s+<[a-f0-9]{32}> \] >>\n"
        rb"startxref\n(\d+)\n%%EOF\n",
        tail,
        re.S,
    )
    if not m or int(m[3]) != raw.rfind(b"\nxref\n") + 1:
        return None
    producer = re.sub(
        rb"\\([0-3][0-7]{2}|[()\\])",
        lambda v: v[1] if len(v[1]) == 1 else bytes([int(v[1], 8)]),
        m[1],
    )
    try:
        label = producer.decode(
            "utf-16" if producer.startswith(b"\xfe\xff") else "ascii"
        )
    except UnicodeDecodeError:
        return None
    if not re.fullmatch(r"macOS [\w .()（）-]{1,96} Quartz PDFContext", label):
        return None
    return body, m[2]


def _same_book(original, fresh):
    """Rebuild the native ZIP with only the original timestamps. Compare every byte."""
    result = BytesIO()
    stamp = rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"
    try:
        with (
            ZipFile(BytesIO(original)) as old,
            ZipFile(fresh) as new,
            ZipFile(result, "w") as out,
        ):
            if old.namelist() != new.namelist():
                return False
            for info in new.infolist():
                data = new.read(info)
                prior = old.getinfo(info.filename)
                if info.filename == "docProps/core.xml":
                    if prior.file_size != len(data):
                        return False
                    dates = iter(re.findall(stamp, old.read(prior)))
                    data = re.sub(stamp, lambda _, dates=dates: next(dates), data)
                info.date_time = prior.date_time
                out.writestr(info, data)
    except (BadZipFile, StopIteration, ValueError, RuntimeError):
        return False
    return result.getvalue() == original


def verify(doc, generation, pdf, contents):
    stem = Path(pdf).stem
    panels = page_release.panels_for(doc, generation, stem)
    plan = journal.scope(panels)
    for panel in panels.values():
        # Author text can be reproduced faithfully and still be private.
        for row in journal._block(panel.figure)[2]:
            for value in row:
                _label(value)
    actual = _pdf_parts(contents[pdf])
    if actual is None or actual != _pdf_parts(study_page.render(doc)[0]):
        raise DeliveryError([dict(file=pdf, issue="non_public_pdf")])
    with TemporaryDirectory() as directory:
        stage = Path(directory)
        (stage / "figures").mkdir()
        (stage / pdf).write_bytes(contents[pdf])
        journal.write(
            stage,
            panels,
            plan,
            preview=page_release.previews(stage, stem, doc["study_page"]["tiles"]),
        )
        if not _same_book(contents[journal.PUBLIC], stage / journal.PUBLIC):
            raise DeliveryError(
                [dict(file=journal.PUBLIC, issue="non_public_workbook")]
            )
