from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

from scripts.public_release import Audit, tree_names


def test_nested_public_audit():
    data = b"restricted observation"
    policy = dict(terms=["private-name"], digests=[sha256(data).hexdigest()])
    report = Audit(policy)
    stream = BytesIO()
    with ZipFile(stream, "w") as bundle:
        bundle.writestr("private-name.csv", "signal")
        bundle.writestr("copied.bin", data)
        bundle.writestr("record.txt", "sha256=" + sha256(data).hexdigest().upper())
        bundle.writestr("image.svg", "<svg><metadata>Private&#45;Name</metadata></svg>")
    report.inspect("case.zip", stream.getvalue())
    assert len(report.matches) == 4
    assert report.report()["references"] == 1
    assert report.report()["protected"] == 1
    assert "private-name" not in str(report.report())


def test_unknown_build_path_fails():
    payload = b"/" + b"Users" + b"/build/test"
    policy = dict(
        terms=["restricted"],
        digests=["0" * 64],
        vendor_binaries={sha256(payload).hexdigest(): ["/" + "users/build/"]},
    )
    report = Audit(policy)
    report.inspect("vendor", payload)
    assert report.report()["hits"] == 0
    report.inspect("different", payload + b"!")
    assert report.report()["hits"] == 1


def test_git_tree_distinguishes_names_from_binary_ids():
    raw = b"100644 first name\0" + b"private".ljust(20) + b"40000 folder\0" + bytes(20)
    assert tree_names(raw, 20) == b"first name\0folder"
