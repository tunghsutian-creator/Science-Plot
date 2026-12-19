"""A private, bounded Qt process for one export. No document or process crosses commands."""

import json
from select import select
import subprocess
import sys
from tempfile import TemporaryFile

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.strict_json import encode_json_line
from sciplot_core.veusz_runtime import veusz_worker_environment


class RenderError(ValueError):
    reason_code = "renderer_failed"


class NativeCategoryOmission(RenderError):
    """A native text measurement, never inferred from a renderer log."""

    reason_code = "native_category_labels_omitted"

    def __init__(self, axis, missing, ir_hash):
        self.axis, self.missing, self.ir_hash = axis, missing, ir_hash
        super().__init__(
            f"{axis}: native output omitted category labels {missing}. Widen the panel or shorten labels."
        )


class Renderer:
    """Send one private directory at a time. Recycle Qt after a bounded number of panels."""

    limit = 8
    timeout = 90

    def __init__(self):
        self.process = None
        self.panels = self.starts = 0

    def stats(self):
        return dict(panels=self.panels, worker_starts=self.starts)

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        self._stop(abort=kind is not None)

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

    def _failure(self, detail):
        self.log.seek(max(0, self.log.tell() - 1600))
        return RenderError(
            detail + " " + self.log.read(1600).decode(errors="replace").strip()
        )

    def _stop(self, *, abort):
        if self.process is None:
            return
        proc, self.process = self.process, None
        try:
            if abort:
                proc.kill()
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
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

    def paint(self, ir, workspace, tiff, *, watch=None):
        try:
            return self._paint(ir, workspace, tiff, watch)
        except BaseException:
            # Reap the private worker before removing the interrupted panel directory.
            self._stop(abort=True)
            raise

    def prepare(self):
        """Load Qt in this export's private worker without submitting a panel."""
        if self.process is None:
            self._start()

    def _paint(self, ir, workspace, tiff, watch):
        self.prepare()
        proc = self.process
        (workspace / "current.json").write_bytes(encode_json_line(ir))
        try:
            proc.stdin.write(
                encode_json_line(
                    {"directory": str(workspace), "tiff": tiff, "watch": watch}
                )
            )
            proc.stdin.flush()
        except BrokenPipeError as exc:
            raise self._failure("Native renderer stopped.") from exc
        if not select([proc.stdout], [], [], self.timeout)[0]:
            raise RenderError("Native export timed out.")
        status = proc.stdout.read(1)
        if status not in (b"+", b"-"):
            raise self._failure("Native export failed.")
        result = json.loads((workspace / "receipt.json").read_bytes())
        if status == b"-":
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
        if (
            result["kind"] != "sciplot_generated_panel_pdf"
            or result["ir_hash"] != ir["ir_hash"]
            or result["scientific_hash"] != ir["scientific_hash"]
            or result["scientific_audit"]["status"] != "passed"
            or result["publication_qa"]["status"] != "passed"
        ):
            raise RenderError("Native receipt does not match the audited plot.")
        for key, ext in (("pdf", "pdf"), ("tiff_300", "tiff")):
            if key == "tiff_300" and not tiff:
                continue
            path = workspace / f"figure.{ext}"
            if (
                result.get(key) != str(path)
                or path.is_symlink()
                or file_sha256(path) != result.get(key + "_sha256")
            ):
                raise RenderError(
                    f"The exported {ext} does not match its audited plot."
                )
        self.panels += 1
        if self.panels % self.limit == 0:
            self._stop(abort=False)
        return result
