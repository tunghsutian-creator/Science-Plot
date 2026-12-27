"""Bounded Qt workers and a process-local cache of audited native output."""

from collections import OrderedDict
from hashlib import sha256
from threading import Lock, RLock
from contextlib import contextmanager, ExitStack
from concurrent.futures import ThreadPoolExecutor
import os

import json
from select import select
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from sciplot_core import __version__
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.strict_json import encode_json_line
from sciplot_core.veusz_runtime import veusz_worker_environment


class RenderError(ValueError):
    reason_code = "renderer_failed"


class NativeLayoutConflict(RenderError):
    """Keep the exact native bounds available for a corrected proposal."""

    reason_code = "native_layout_conflict"

    def __init__(self, issues, ir_hash):
        self.issues = issues
        self.ir_hash = ir_hash

        def describe(issue):
            target = issue.get("semantic_id", "panel")
            if issue.get("other_id"):
                target += f" and {issue['other_id']}"
            if "gap_mm" in issue and "threshold_mm" in issue:
                target += f" (gap {issue['gap_mm']} mm, minimum {issue['threshold_mm']} mm)"
            return f"{target} ({issue['code']})"

        objects = ", ".join(describe(i) for i in issues[:6])
        hint = "Increase the available plot area or move the conflicting elements."
        if any(i["code"] == "spectral_clearance" for i in issues):
            hint = (
                "Check the measured pair, gap_mm and threshold_mm. For peak_callout use the default "
                "offset_mm or increase its upward component. Keep the measured peak fixed."
            )
        if any(i["code"] in {"axis_label_clipping", "tick_label_clipping"} for i in issues):
            hint = (
                "Allow space for axis text. For an inset increase placement.margins_mm "
                "[left, top, right, bottom] and size_mm together. For a redundant category "
                "title use axis_layout.x.label_visible=false, retaining the sample labels."
            )
        super().__init__(f"Native layout failed for {objects}. {hint} See issues for bounds in mm.")


class NativeCategoryOmission(RenderError):
    """A native text measurement, never inferred from a renderer log."""

    reason_code = "native_category_labels_omitted"

    def __init__(self, axis, missing, ir_hash):
        self.axis, self.missing, self.ir_hash = axis, missing, ir_hash
        super().__init__(
            f"{axis}: native output omitted category labels {missing}. Increase panel.size in mm or shorten labels."
        )


class _RenderCache:
    """Immutable receipts and bytes only. Never reuse a mutable Qt document."""

    def __init__(self, budget=64 * 1024 * 1024):
        self.entries = OrderedDict()
        self.in_progress = {}
        self.lock = Lock()
        self.size = 0
        self.budget = budget

    @contextmanager
    def flight(self, key):
        with self.lock:
            slot = self.in_progress.setdefault(key, [Lock(), 0])
            slot[1] += 1
        try:
            with slot[0]:
                yield
        finally:
            with self.lock:
                slot[1] -= 1
                if not slot[1]:
                    del self.in_progress[key]

    def get(self, key):
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]

    def put(self, key, payload):
        size = sum(map(len, payload))
        if size > self.budget:
            return
        with self.lock:
            if key in self.entries:
                return
            while self.size + size > self.budget or len(self.entries) >= 128:
                _, old = self.entries.popitem(last=False)
                self.size -= sum(map(len, old))
            self.entries[key] = payload
            self.size += size


_CACHE = _RenderCache()
_TILES = _RenderCache(16 * 1024 * 1024)


def _restore(payload, ir, workspace, tiff):
    # A caller cannot obtain a previous pass by retaining an IR seal on
    # modified measurements. Recheck both input seal and every output digest.
    expected = canonical_json_sha256(
        {k: v for k, v in ir.items() if k != "ir_hash"}, allow_nan=False
    )
    if expected != ir["ir_hash"]:
        raise RenderError("The current drawing differs from its IR hash.")
    receipt, pdf, raster, svg = payload
    result = json.loads(receipt)
    exports = [("pdf", "figure.pdf", pdf)]
    if tiff:
        exports.append(("tiff_300", "figure.tiff", raster))
    if svg:
        exports.append(("svg", "figure.svg", svg))
    for key, name, raw in exports:
        if sha256(raw).hexdigest() != result[key + "_sha256"]:
            raise RenderError("Cached output differs from its audit receipt.")
        path = workspace / name
        with path.open("xb") as file:
            file.write(raw)
        result[key] = str(path)
    with (workspace / "receipt.json").open("xb") as file:
        file.write(encode_json_line(result))
    return result


class Renderer:
    """Send one private directory at a time. Recycle Qt after a bounded number of panels."""

    limit = 64
    timeout = 90

    def __init__(self):
        self.process = None
        self.panels = self.starts = self.cache_hits = 0
        self.lease = RLock()
        self.batch_lock = Lock()
        self.workers = None

    def stats(self):
        return dict(panels=self.panels, worker_starts=self.starts)

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        self._stop(abort=kind is not None)

    def close(self):
        with self.lease:
            self._stop(abort=False)

    def _start(self):
        self.log = TemporaryFile()
        try:
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-P",
                    *(["-S"] if sys.flags.no_site else []),
                    "-m",
                    "sciplot_core.veusz_worker",
                ],
                env=veusz_worker_environment(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self.log,
            )
        except BaseException:
            self.log.close()
            raise
        self.starts += 1
        self._jobs = 0

    def _failure(self, detail):
        self.log.seek(max(0, self.log.tell() - 1600))
        return RenderError(detail + " " + self.log.read(1600).decode(errors="replace").strip())

    def _stop(self, *, abort):
        if self.process is None:
            return
        proc, self.process = self.process, None
        try:
            if abort:
                proc.kill()
            try:
                proc.stdin.close()
            except BrokenPipeError as exc:
                if not abort:
                    raise self._failure("Renderer stopped before shutdown.") from exc
            try:
                code = proc.wait(timeout=5)
            except subprocess.TimeoutExpired as exc:
                raise RenderError("Native renderer did not exit.") from exc
            if code and not abort:
                raise self._failure("Native renderer exited abnormally.")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            self.log.close()

    def paint(self, ir, workspace, tiff, *, watch=None, svg=None):
        key = (
            __version__,
            ir["ir_hash"],
            bool(tiff),
            canonical_json_sha256(svg, allow_nan=False),
            canonical_json_sha256(watch or {}, allow_nan=False),
        )
        with self.lease, _CACHE.flight(key):
            return self._submit(key, ir, workspace, tiff, watch, svg)

    def _submit(self, key, ir, workspace, tiff, watch, svg):
        try:
            payload = _CACHE.get(key)
            if payload is None:
                with (workspace / "current.json").open("xb") as file:
                    file.write(encode_json_line(ir))
                result = self._paint(ir, workspace, tiff, watch, svg)
            else:
                result = _restore(payload, ir, workspace, tiff)
            self._validate(result, ir, workspace, tiff, svg)
            if payload is None:
                _CACHE.put(
                    key,
                    (
                        encode_json_line(result),
                        (workspace / "figure.pdf").read_bytes(),
                        (workspace / "figure.tiff").read_bytes() if tiff else b"",
                        (workspace / "figure.svg").read_bytes() if svg is not None else b"",
                    ),
                )
            else:
                self.cache_hits += 1
            self.panels += 1
            return result
        except NativeLayoutConflict:
            # A complete, validated native rejection leaves the private worker usable.
            raise
        except BaseException:
            # Reap the private worker before removing the interrupted panel directory.
            self._stop(abort=True)
            raise

    def prepare(self):
        """Load Qt in this export's private worker without submitting a panel."""
        if self.process is None:
            self._start()

    def label_width(self, labels, family, size):
        """Measure the longest category in the same isolated Qt font environment."""
        with self.lease, TemporaryDirectory() as directory:
            result = self._exchange(
                Path(directory), dict(op="label_width", labels=labels, family=family, size=size)
            )
            return result["width_mm"]

    def measure(self, ir):
        """Submit one isolated native measurement. Never populate the export cache."""

        with self.lease, TemporaryDirectory() as folder:
            workspace = Path(folder)
            with (workspace / "current.json").open("xb") as stream:
                stream.write(encode_json_line(ir))
            try:
                result = self._paint(ir, workspace, False, None, None, measure=True)
                if (
                    result["kind"] != "sciplot_measurement"
                    or result["ir_hash"] != ir["ir_hash"]
                    or result["scientific_hash"] != ir["scientific_hash"]
                    or result["scientific_audit"]["status"] != "passed"
                ):
                    raise RenderError("Native measurement does not match the input IR.")
                self.panels += 1
                return result["publication_qa"]
            except BaseException:
                self._stop(abort=True)
                raise

    def _paint(self, ir, workspace, tiff, watch, svg, *, measure=False):
        return self._exchange(
            workspace,
            dict(op="measure" if measure else "render", tiff=tiff, watch=watch, svg=svg),
            ir,
        )

    def _exchange(self, workspace, job, ir=None):
        self.prepare()
        proc = self.process
        try:
            proc.stdin.write(encode_json_line(dict(job, directory=str(workspace))))
            proc.stdin.flush()
        except BrokenPipeError as exc:
            raise self._failure("Native renderer stopped.") from exc
        if not select([proc.stdout], [], [], self.timeout)[0]:
            raise RenderError("Native export timed out.")
        status = proc.stdout.read(1)
        if status not in (b"+", b"-"):
            raise self._failure("Native export failed.")
        result = json.loads((workspace / "receipt.json").read_bytes())
        self._jobs += 1
        if self._jobs >= self.limit:
            self.close()
        if status == b"-":
            if ir is None:
                raise RenderError(result["error"])
            if result.get("kind") == NativeLayoutConflict.reason_code:
                issues = result.get("issues")
                if (
                    result.get("ir_hash") != ir["ir_hash"]
                    or not isinstance(issues, list)
                    or not issues
                    or not all(
                        isinstance(i, dict) and isinstance(i.get("code"), str) for i in issues
                    )
                ):
                    raise RenderError("Native failure receipt does not match the plot.")
                raise NativeLayoutConflict(issues, ir["ir_hash"])
            if (
                result.get("kind") != NativeCategoryOmission.reason_code
                or result.get("ir_hash") != ir["ir_hash"]
                or not isinstance(result.get("axis"), str)
                or not isinstance(result.get("missing"), list)
                or not result["missing"]
                or not all(isinstance(item, str) for item in result["missing"])
            ):
                raise RenderError("Native failure receipt does not match the plot.")
            raise NativeCategoryOmission(result["axis"], result["missing"], ir["ir_hash"])
        return result

    def pdf_job(self, op, inputs=(), **options):
        """Use numbered private slots. Only the digest of the manifest goes over stdin."""
        with self.lease, TemporaryDirectory() as folder:
            root = Path(folder)
            hashes = []
            for index, raw in enumerate(inputs):
                hashes.append(sha256(raw).hexdigest())
                (root / f"{index}.pdf").write_bytes(raw)
            manifest = encode_json_line(dict(op=op, options=options, inputs=hashes))
            (root / "request.json").write_bytes(manifest)
            seal = sha256(manifest).hexdigest()
            try:
                result = self._exchange(root, dict(op=op, sha256=seal))
                path = root / "output"
                if path.is_symlink() or result["request"] != seal:
                    raise RenderError("Unexpected PDF worker receipt.")
                data = path.read_bytes()
                if not data or sha256(data).hexdigest() != result["sha256"]:
                    raise RenderError("PDF worker output changed.")
                return data, result["info"]
            except BaseException:
                self._stop(abort=True)
                raise

    def pdf_view(self, pdf_bytes, viewport):
        if (
            not isinstance(viewport, (tuple, list))
            or len(viewport) != 6
            or any(type(n) is not int for n in viewport)
        ):
            raise ValueError("Invalid PDF viewport.")
        key = sha256(pdf_bytes).digest(), tuple(viewport)
        with _TILES.flight(key):
            hit = _TILES.get(key)
            if hit:
                return hit[0]
            raw, _ = self.pdf_job("pdf_png", [pdf_bytes], viewport=viewport)
            _TILES.put(key, (raw,))
            return raw

    def contact_sheet(self, items):
        """Each entry is the panel name, verified PDF bytes, width and height in mm."""
        if not 1 <= len(items) <= 6:
            raise ValueError("Select one to six candidate panels.")
        return self.pdf_job(
            "contact_sheet",
            [pdf for _, pdf, _, _ in items],
            panels=[dict(name=name, size_mm=[width, height]) for name, _, width, height in items],
        )

    def panel_png(self, pdf_bytes, width_mm, height_mm):
        return self.pdf_job(
            "pdf_png",
            [pdf_bytes],
            width_px=round(width_mm * 10),
            height_px=round(height_mm * 10),
            exact=True,
        )[0]

    def pdf_png_300(self, pdf_bytes, width_mm, height_mm):
        return self.pdf_job("pdf_png_300", [pdf_bytes], width=width_mm, height=height_mm)[0]

    def pdf_tiff(self, pdf_bytes, width_mm, height_mm):
        return self.pdf_job("pdf_tiff", [pdf_bytes], width=width_mm, height=height_mm)[0]

    def plate_labels_pdf(self, spec, labels, width_pt, height_pt):
        return self.pdf_job(
            "plate_labels", spec=spec, labels=labels, width=width_pt, height=height_pt
        )[0]

    @staticmethod
    def _validate(result, ir, workspace, tiff, svg=None):
        if (
            result["kind"] != "sciplot_generated_panel_pdf"
            or result["ir_hash"] != ir["ir_hash"]
            or result["scientific_hash"] != ir["scientific_hash"]
            or result["scientific_audit"]["status"] != "passed"
            or result["publication_qa"]["status"] != "passed"
        ):
            raise RenderError("Native receipt does not match the audited plot.")
        for key, ext in (("pdf", "pdf"), ("tiff_300", "tiff"), ("svg", "svg")):
            if key == "svg" and svg is None:
                continue
            if key == "tiff_300" and not tiff:
                continue
            path = workspace / f"figure.{ext}"
            if (
                result.get(key) != str(path)
                or path.is_symlink()
                or file_sha256(path) != result.get(key + "_sha256")
            ):
                raise RenderError(f"The exported {ext} does not match its audited plot.")


class RendererPool:
    """Share immutable receipts in the parent. Each lane owns one private process."""

    def __init__(self, workers=None):
        self.workers = (
            workers if workers is not None else min(4, max(1, (os.cpu_count() or 1) // 2))
        )
        if type(self.workers) is not int or self.workers < 1:
            raise ValueError("Use a positive worker count.")

    def map(self, items, task, *, parent=None):
        items = list(items)
        if not items:
            return []
        size = min(len(items), self.workers)
        with ExitStack() as stack:
            leader = parent if parent is not None else stack.enter_context(Renderer())
            if size == 1:
                return [task(leader, item) for item in items]
            lanes = [leader] + [stack.enter_context(Renderer()) for _ in range(size - 1)]
            results = [None] * len(items)

            def consume(n):
                for i in range(n, len(items), size):
                    results[i] = task(lanes[n], items[i])

            with ThreadPoolExecutor(max_workers=size) as pool:
                list(pool.map(consume, range(size)))
            for lane in lanes[1:]:
                leader.panels += lane.panels
                leader.cache_hits += lane.cache_hits
                leader.starts += lane.starts
            return results
