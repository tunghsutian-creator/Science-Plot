"""Audit a Git source release, including archives and binary metadata, without rewriting Git."""

import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

from PIL import Image
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
TREES = {"checks", "development", "docs", "scripts", "benchmarks", "skill", "src", "third_party"}
FILES = {
    ".gitignore",
    "LICENSE",
    "MANIFEST.in",
    "README.md",
    "README_CN.md",
    "pyproject.toml",
    "sciplot",
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def inventory(*, staged=False):
    flags = [] if staged else ["-c", "-o", "--exclude-standard"]
    for raw in git("ls-files", "-z", *flags).split(b"\0"):
        if raw:
            path = Path(os.fsdecode(raw))
            if (ROOT / path).is_symlink():
                raise ValueError("Unexpected source link.")
            yield path


class Audit:
    def __init__(self, policy):
        self.signatures = set(policy["digests"])
        self.printed = {value.encode() for value in self.signatures}
        values = [v for v in policy["terms"] if v]
        if not values or not self.signatures:
            raise ValueError("Supply local private terms and protected file hashes.")
        self.terms = [v.encode().lower() for v in values]
        self.vendor = {
            k: {p.encode().lower() for p in paths}
            for k, paths in policy.get("vendor_binaries", {}).items()
        }
        self.kinds = {}
        self.matches = {}
        self.counts = Counter()

    def inspect(self, name, data, kind="file"):
        self.counts[kind] += 1

        digest = sha256(data).hexdigest()
        vendor_paths = self.vendor.get(digest, set())

        def scan(raw):
            raw = raw.lower()
            homes = set(re.findall(rb"/users/[a-z0-9_-]+/", raw))
            if homes & vendor_paths:
                self.counts["vendor_path_matches"] += 1
            if homes - vendor_paths or any(x in raw for x in self.terms):
                self.matches[name] = "private text"
                self.kinds[name] = kind
            if self.printed.intersection(re.findall(rb"[0-9a-f]{64}", raw)):
                self.matches[name] = "protected digest"
                self.kinds[name] = kind

        scan(name.encode(errors="surrogateescape"))
        # Compressed bytes have no text semantics. Inspect every member and its metadata.
        if not data.startswith(b"PK\x03\x04"):
            scan(data)
        if digest in self.signatures:
            self.matches[name] = "protected file"
            self.kinds[name] = kind
        if data.startswith(b"PK\x03\x04"):
            self.counts["containers"] += 1
            with ZipFile(BytesIO(data)) as z:
                scan(z.comment)
                for info in z.infolist():
                    key = PurePosixPath(info.filename)
                    if key.is_absolute() or ".." in key.parts:
                        raise ValueError("Unsafe member in archive.")
                    scan(info.comment + info.extra)
                    self.inspect(name + "!" + info.filename, z.read(info), "members")
        elif data.startswith(b"%PDF-"):
            self.counts["pdf"] += 1
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                scan(str(doc.metadata).encode() + doc.get_xml_metadata().encode())
                for page in doc:
                    scan(page.get_text().encode())
                for item in doc.embfile_names():
                    self.inspect(name + "!" + item, doc.embfile_get(item), "attachments")
        elif data.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"II*\0", b"MM\0*")):
            self.counts["images"] += 1
            with Image.open(BytesIO(data)) as image:
                scan((str(image.info) + str(dict(image.getexif()))).encode())
        elif (
            name.endswith(".svg")
            or data.lstrip().startswith((b"<svg", b"<?xml"))
            and b"<svg" in data[:1024]
        ):
            self.counts["svg"] += 1
            from xml.etree import ElementTree

            svg = ElementTree.fromstring(data)
            scan("".join(svg.itertext()).encode())
            for el in svg.iter():
                for value in el.attrib.values():
                    scan(value.encode())

    def report(self):
        # Omit paths and matched data from shareable reports.
        return dict(
            scanned=dict(self.counts),
            hits=len(self.matches),
            by_kind=dict(Counter(self.kinds.values())),
            protected=sum(reason == "protected file" for reason in self.matches.values()),
            references=sum(reason == "protected digest" for reason in self.matches.values()),
            findings=sorted(
                sha256(k.encode(errors="surrogateescape")).hexdigest()[:12] for k in self.matches
            ),
        )


def tree_names(payload, oid_bytes):
    """Inspect path components without interpreting binary object IDs as text."""
    names = []
    start = 0
    while start < len(payload):
        end = payload.index(b"\0", start)
        names.append(payload[start:end].split(b" ", 1)[1])
        start = end + 1 + oid_bytes
    if start != len(payload):
        raise ValueError("Truncated Git tree.")
    return b"\0".join(names)


def history(audit):
    # Old unreachable objects are readable until pruned. Include them in release checks.
    audit.inspect("refs", git("for-each-ref", "--format=%(refname)"), "refs")
    with subprocess.Popen(
        ["git", "cat-file", "--batch", "--batch-all-objects", "--unordered"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
    ) as proc:
        while header := proc.stdout.readline():
            key, kind, size = header.split()
            payload = proc.stdout.read(int(size))
            if len(payload) != int(size) or proc.stdout.read(1) != b"\n":
                raise ValueError("Incomplete Git object.")
            if kind == b"tree":
                payload = tree_names(payload, len(key) // 2)
            audit.inspect(key.decode(), payload, kind.decode())
        if proc.wait():
            raise ValueError("Git history audit failed.")


def snapshot(target, audit):
    if git("ls-files", "--others", "--exclude-standard"):
        raise ValueError("Review new source files and add them to the index first.")
    archive = BytesIO()
    with ZipFile(archive, "w") as z:
        for path in inventory(staged=True):
            if path.parts[0] not in TREES and str(path) not in FILES:
                raise ValueError("Unknown top-level release member.")
            full = ROOT / path
            info = ZipInfo("SciPlot/" + path.as_posix())
            info.external_attr = (0o100755 if full.stat().st_mode & 0o111 else 0o100644) << 16
            z.writestr(info, full.read_bytes(), compress_type=ZIP_DEFLATED)
    raw = archive.getvalue()
    audit.inspect(target.name, raw, "snapshot")
    if not audit.matches:
        if target.exists() and target.read_bytes() == raw:
            return
        with target.open("xb") as out:
            out.write(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--package", type=Path)
    parser.add_argument("--snapshot", type=Path)
    opts = parser.parse_args()
    policy = json.loads(opts.policy.read_bytes())
    checks = {"source": Audit(policy)}
    for p in inventory():
        checks["source"].inspect(str(p), (ROOT / p).read_bytes())
    if opts.history:
        checks["history"] = Audit(policy)
        history(checks["history"])
    if opts.package:
        checks["package"] = Audit(policy)
        checks["package"].inspect(opts.package.name, opts.package.read_bytes(), "package")
    blocked = any(a.matches for k, a in checks.items() if k != "history")
    if opts.snapshot and not blocked:
        checks["snapshot"] = Audit(policy)
        snapshot(opts.snapshot, checks["snapshot"])
    print(json.dumps({k: a.report() for k, a in checks.items()}, indent=2))
    if any(a.matches for k, a in checks.items() if k != "history"):
        raise SystemExit(1)
    if opts.history and checks["history"].matches:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
