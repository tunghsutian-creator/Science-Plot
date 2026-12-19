"""A reference pin covers even rows deliberately excluded from the comparison."""

import json
from hashlib import sha256

import pytest
from openpyxl import Workbook, load_workbook

from sciplot_core.current import manuscript, project, service, submission


@pytest.fixture
def reference(tmp_path):
    src = tmp_path / "curve.csv"
    src.write_text("Strain,Tensile stress\n0,0\n1,8\n2,6\n")
    path = tmp_path / "study.sciplot"
    curve = dict(source=str(src), x=0, y=1, sample_id="A", rule_id="tensile_curve")
    state = service.create(dict(project_file=path, figures=[curve]))
    region = dict(
        plot_id=state["plot_id"],
        sheet="Data",
        start="A1",
        row_kind=dict(heading="Kind", include="Reading", exclude=["Copy"]),
    )
    doc, _ = project.read(path)
    rows = submission.block(doc["figures"][0], region)
    book = Workbook()
    page = book.active
    page.title = region["sheet"]
    page.append(next(rows))
    page.append(["Kind", *next(rows)])
    page.append(["Copy", 0, 0])
    for row in rows:
        page.append(["Reading", *row])
    workbook = tmp_path / "reference.xlsx"
    book.save(workbook)
    item = dict(
        file=path.name,
        project_id=state["project_id"],
        panels={"Fig1a": state["plot_id"]},
        reference=workbook.name,
        regions=[region],
    )
    return path, workbook, item, sha256(workbook.read_bytes()).hexdigest()


def reports(path, item):
    config = path.with_name("paper.json")
    config.write_text(json.dumps(dict(projects=[item])))
    return manuscript.inputs(config)[2]


def test_pinned_and_legacy_reports(reference):
    path, workbook, item, digest = reference
    counts = dict(checked_blocks=1, checked_values=9, excluded_rows={"Copy": 1})
    for pin in ({}, {"reference_sha256": digest}):
        mapping = dict(regions=item["regions"], **pin)
        audit = submission.audit(path, workbook, mapping)
        assert audit == dict(
            **counts, generation=project.read(path)[1], reference_sha256=digest
        )
        assert reports(path, {**item, **pin}) == [
            dict(
                **counts,
                project_id=item["project_id"],
                sha256=digest,
                regions=item["regions"],
                compared=["Fig1a"],
                not_mapped=[],
            )
        ]


@pytest.mark.parametrize("pin", [None, "a" * 63, "uppercase", "g" * 64, "0" * 64])
def test_invalid_or_incorrect_digest(reference, pin):
    path, workbook, item, digest = reference
    if pin == "uppercase":
        pin = digest.upper()
    mapping = dict(regions=item["regions"], reference_sha256=pin)
    with pytest.raises(ValueError, match="(?i)reference workbook"):
        submission.audit(path, workbook, mapping)
    with pytest.raises(ValueError, match="(?i)reference workbook"):
        reports(path, dict(item, reference_sha256=pin))


@pytest.mark.parametrize(
    "missing", [("reference",), ("regions",), ("reference", "regions")]
)
def test_pin_requires_workbook_and_regions(reference, missing):
    path, _, item, digest = reference
    for key in missing:
        del item[key]
    with pytest.raises(ValueError, match="(?i)reference workbook"):
        reports(path, dict(item, reference_sha256=digest))


def test_workbook_change_during_check_is_not_signed(reference, monkeypatch):
    path, workbook, item, digest = reference
    compare = submission.check

    def changed(*args):
        result = compare(*args)
        with workbook.open("ab") as f:
            f.write(b"modified")
        return result

    monkeypatch.setattr(submission, "check", changed)
    with pytest.raises(project.Conflict, match="during comparison"):
        submission.audit(
            path, workbook, dict(regions=item["regions"], reference_sha256=digest)
        )


def test_omitted_rows_are_visible_from_first_proof(reference):
    import pymupdf

    path, workbook, item, digest = reference
    root = path.parent
    config = root / "review.json"
    item["reference_sha256"] = digest
    config.write_text(json.dumps(dict(projects=[item])))
    first = root / "first"
    result = manuscript.run(config, output_dir=first)
    prior = dict(since=first, manifest_sha256=result["manifest_sha256"])
    revised = root / "revised"
    manuscript.run(config, output_dir=revised, **prior)
    for folder in (first, revised):
        with pymupdf.open(folder / "proof.pdf") as proof:
            for page in proof:
                assert "1 reference row not compared" in " ".join(
                    page.get_text().split()
                )
        with pymupdf.open(folder / "figures/Fig1a.pdf") as panel:
            assert "not compared" not in panel[0].get_text()
    with workbook.open("ab") as f:
        f.write(b"modified")
    with pytest.raises(ValueError, match="(?i)reference workbook"):
        manuscript.run(config, output_dir=root / "blocked")
    assert not (root / "blocked").exists()


def test_digest_cannot_replace_cell_comparison(reference):
    path, workbook, _, digest = reference
    with pytest.raises(ValueError, match="Map at least one workbook block"):
        submission.audit(path, workbook, dict(reference_sha256=digest))


def test_excluded_row_change_invalidates_original_pin(reference):
    path, workbook, item, digest = reference
    book = load_workbook(workbook)
    book["Data"]["C3"] = 99
    book.save(workbook)
    book.close()
    mapping = dict(regions=item["regions"])
    updated = sha256(workbook.read_bytes()).hexdigest()
    assert updated != digest
    assert submission.audit(path, workbook, mapping)["reference_sha256"] == updated
    assert reports(path, item)[0]["excluded_rows"] == {"Copy": 1}
    with pytest.raises(ValueError, match="(?i)reference workbook"):
        submission.audit(path, workbook, dict(mapping, reference_sha256=digest))
    with pytest.raises(ValueError, match="(?i)reference workbook"):
        reports(path, dict(item, reference_sha256=digest))
