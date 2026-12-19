"""A valid source snapshot alone cannot certify a PDF or an external export."""

from hashlib import sha256
import json
import sys

import pytest

from sciplot_core.current import dialogue, project, service
from sciplot_core.study import handle
from test_study_curve_http import _rows, _study
from test_study_local_selection import fingerprint
from test_study_panel_project import study  # noqa: F401


pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS PDF output")


def _receipt(path, directory, names=("figure.pdf",)):
    return dict(
        project_generation=project.read(path)[1],
        files={
            name: sha256((directory / name).read_bytes()).hexdigest() for name in names
        },
    )


@pytest.fixture(params=["panel", "page"])
def saved(request, tmp_path):
    if request.param == "panel":
        folder, query = request.getfixturevalue("study")
    else:
        folder = _study(tmp_path, _rows())
        generation = handle(folder, dict(op="trace", number="5"))["generation"]
        query = dict(op="page_project", number="5", generation=generation)
    before = fingerprint(folder)
    out = folder.parent / "candidate"
    reply = handle(folder, dict(query, out=str(out)))
    moved = out.rename(folder.parent / "异址")
    path = moved / "Paper.sciplot"
    receipt = reply["delivery"]
    assert receipt == _receipt(path, moved)
    assert receipt["project_generation"] == reply["project_generation"]
    yield folder, dict(query, check=str(path)), path, receipt
    assert fingerprint(folder) == before


def _verify(folder, query, **fields):
    result = handle(folder, dict(query, **fields))
    assert result["verified"] is True
    assert result["delivery_verified"] is ("delivery" in fields)


def test_edit_receipt_and_replaced_pdf_are_distinct_from_source_checks(saved):
    folder, query, path, receipt = saved
    _verify(folder, query)
    _verify(folder, query, delivery=receipt)
    ref = dialogue.handle(path, dict(op="open", panel="Fig5a"))["ref"]
    dest = folder.parent / "adjusted"
    changed = dialogue.handle(
        path, dict(op="adjust", ref=ref, edits={"y.max": 35}, out=str(dest))
    )
    revision = dest / "Paper.sciplot"
    new = changed["delivery"]
    assert new == _receipt(revision, dest)
    assert new["project_generation"] != receipt["project_generation"]
    assert new["files"] != receipt["files"]
    _verify(folder, query, check=str(revision), delivery=new)
    # The file hashes match exactly here. Only the project generation differs.
    with pytest.raises(ValueError):
        handle(folder, dict(query, delivery=new, artifacts_dir=str(dest)))
    pdf = path.with_name("figure.pdf")
    pdf.write_bytes((dest / "figure.pdf").read_bytes())
    _verify(folder, query)
    with pytest.raises(ValueError):
        handle(folder, dict(query, delivery=receipt))
    pdf.unlink()
    _verify(folder, query)
    with pytest.raises(ValueError):
        handle(folder, dict(query, delivery=receipt))


def test_external_export_checks_all_three_artifacts_and_refuses_links(saved):
    folder, query, path, _ = saved
    out = folder.parent / "export"
    response = service.export(path, out, tiff=True, with_data=True)
    receipt = response["delivery"]
    names = ("figure.pdf", "figure.tiff", "figure.data.json")
    assert receipt == _receipt(path, out, names)
    dest = out.rename(folder.parent / "moved-export")
    check = dict(query, delivery=receipt, artifacts_dir=str(dest))
    _verify(folder, query, delivery=receipt, artifacts_dir=str(dest))
    # A shortened receipt must not quietly skip the TIFF and the data file.
    with pytest.raises(ValueError):
        handle(folder, dict(check, delivery=_receipt(path, dest)))
    with pytest.raises(ValueError):
        handle(folder, dict(query, artifacts_dir=str(dest)))
    for name in names:
        member = dest / name
        original = member.read_bytes()
        member.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with pytest.raises(ValueError):
            handle(folder, check)
        member.unlink()
        with pytest.raises(ValueError):
            handle(folder, check)
        copy = dest.parent / name
        copy.write_bytes(original)
        member.symlink_to(copy)
        with pytest.raises(ValueError):
            handle(folder, check)
        member.unlink()
        copy.rename(member)
    _verify(folder, query, delivery=receipt, artifacts_dir=str(dest))
    out.symlink_to(dest, target_is_directory=True)
    with pytest.raises(ValueError):
        handle(folder, dict(check, artifacts_dir=str(out)))


def test_receipt_cannot_expand_the_set_of_files_to_read(saved):
    folder, query, path, receipt = saved
    pdf = path.with_name("figure.pdf")
    extra = path.with_name("other.pdf")
    extra.write_bytes(pdf.read_bytes())
    for name in ("other.pdf", "Paper.sciplot", "../异址/figure.pdf", str(pdf)):
        # Each path actually exists and its digest is correct.
        digest = sha256((path.parent / name).read_bytes()).hexdigest()
        forged = dict(receipt, files={**receipt["files"], name: digest})
        with pytest.raises(ValueError):
            handle(folder, dict(query, delivery=forged))
    with pytest.raises(ValueError):
        handle(folder, dict(query, delivery=dict(receipt, files={})))
    pdf.unlink()
    pdf.symlink_to(extra)
    with pytest.raises(ValueError):
        handle(folder, dict(query, delivery=receipt))


def test_bad_data_reports_column_and_row_when_readable(saved):
    folder, query, path, receipt = saved
    dest = path.parent / "export"
    reply = service.export(
        path,
        dest,
        expected_generation=receipt["project_generation"],
        tiff=False,
        with_data=True,
    )
    check = dict(query, delivery=reply["delivery"], artifacts_dir=str(dest))
    data = dest / "figure.data.json"
    original = data.read_bytes()
    for field in ("value", "unit", "count"):
        payload = json.loads(original)
        fig = payload["figures"][0] if "figures" in payload else payload
        column = fig["datasets"]["source:0"]["columns"]["y"]
        if field == "value":
            column["values"][0] += 1
        elif field == "count":
            column["values"].append(99)
        else:
            column["unit"] = "wrong"
        data.write_bytes(project.encode(payload))
        with pytest.raises(ValueError) as problem:
            handle(folder, check)
        (issue,) = problem.value.issues
        assert (issue["file"], issue["panel"], issue["column"], issue["field"]) == (
            "figure.data.json",
            fig["name"],
            "y",
            field,
        )
        if field == "value":
            assert issue["row"] == 1
    data.write_bytes(original)
    _verify(folder, query, delivery=reply["delivery"], artifacts_dir=str(dest))
