"""Candidate diagnostics use only public relative paths, even for mixed faults."""

from hashlib import sha256

import pytest

from sciplot_core.current.snapshot import DeliveryError
from sciplot_core.study.submission_files import _check

PDF = "figures/Fig5.pdf"
BOOK = "source-data.xlsx"
CONTENTS = {PDF: b"page", BOOK: b"data"}
FILES = {name: sha256(raw).hexdigest() for name, raw in CONTENTS.items()}


@pytest.fixture
def candidate(tmp_path):
    root = tmp_path.resolve() / "candidate"
    (root / "figures").mkdir(parents=True)
    for name, raw in CONTENTS.items():
        (root / name).write_bytes(raw)
    _check(root, PDF, FILES, CONTENTS)
    return root


def _reject(root, file, issue):
    with pytest.raises(DeliveryError) as error:
        _check(root, PDF, FILES, CONTENTS)
    assert error.value.issues == [{"file": file, "issue": issue}]
    assert "private-note" not in str(error.value)
    assert str(root) not in str(error.value)


@pytest.mark.parametrize("name", [PDF, BOOK])
@pytest.mark.parametrize("replacement", [b"", b"edit", b"longer"])
def test_altered_file(candidate, name, replacement):
    (candidate / name).write_bytes(replacement)
    _reject(candidate, name, "file_mismatch")


@pytest.mark.parametrize("name", [PDF, BOOK, "figures"])
def test_missing_file(candidate, name):
    if name == "figures":
        (candidate / name).rename(candidate.parent / "away")
    else:
        (candidate / name).unlink()
    _reject(candidate, BOOK if name == BOOK else PDF, "missing_file")


@pytest.mark.parametrize("directory", [".", "figures"])
@pytest.mark.parametrize("missing", [None, PDF, BOOK])
def test_private_extra_takes_priority(candidate, directory, missing):
    if missing:
        (candidate / missing).unlink()
    (candidate / directory / "private-note.txt").write_bytes(b"internal")
    _reject(candidate, directory, "unexpected_contents")


@pytest.mark.parametrize("name", [PDF, BOOK])
@pytest.mark.parametrize("link", ["hardlink_to", "symlink_to"])
def test_link_is_unsafe_even_with_correct_bytes(candidate, name, link):
    path = candidate / name
    original = path.rename(candidate.parent / path.name)
    getattr(path, link)(original)
    _reject(candidate, name, "missing_or_unsafe")
