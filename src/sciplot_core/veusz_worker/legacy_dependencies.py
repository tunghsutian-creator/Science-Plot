"""Observe linked imports and visible native artwork, without substituting them."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_document import DocumentError


def dependency_error(facts: list[dict[str, str]], *, changed: bool = False) -> DocumentError:
    code = "legacy_dependency_changed" if changed else "legacy_dependency_unavailable"
    error = DocumentError(code,"A linked original changed during the redraw." if changed else
                         "The saved plot needs linked originals that are missing or unreadable.",issues=facts)
    error.repair = {"action":"restore_exact_legacy_dependencies","issues":facts}
    return error


def _visible(widget: Any) -> bool:
    while widget is not None:
        if getattr(widget.settings,"hide",False):
            return False
        widget = widget.parent
    return True


def legacy_dependencies(loaded: Any) -> list[dict[str, str]]:
    """Check the actual native document's linked datasets and drawn artifact locators."""
    from PyQt6.QtGui import QImage
    from PyQt6.QtSvg import QSvgRenderer

    roles: dict[tuple[str, str], dict[str,str]] = {}
    for linked in loaded.getLinkedFiles():
        literal = str(linked.filename)
        roles[("data",literal)] = {"role":"data","filename":Path(literal).name}

    def inspect(path: str, widget: Any) -> None:
        if widget.typename not in {"imagefile","svgfile"} or not _visible(widget):
            return
        filename = str(widget.settings.filename)
        if filename and filename!="{embedded}":
            roles[(widget.typename,filename)] = {"role":"artwork","filename":Path(filename).name,"widget":path}

    loaded.walkNodes(inspect,nodetypes=("widget",))
    evidence,unavailable = [],[]
    for (kind,literal),fact in roles.items():
        try:
            source = canonical_path(Path(literal))
            if not source.is_file():
                raise FileNotFoundError
            if ((kind=="imagefile" and QImage(str(source)).isNull()) or
                    (kind=="svgfile" and not QSvgRenderer(str(source)).isValid())):
                raise ValueError("Not a readable native linked image.")
            digest = file_sha256(source)
        except (OSError,ValueError):
            unavailable.append(fact)
        else:
            evidence.append({**fact,"path":str(source),"sha256":digest})
    if unavailable:
        raise dependency_error(unavailable)
    return evidence
