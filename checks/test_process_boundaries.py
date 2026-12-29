"""Exercise real protocol callbacks in a fresh interpreter, isolated from test Qt imports."""

import json
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest


@pytest.mark.parametrize("mode", ["serve", "mcp", "cli"])
def test_control_process_has_no_qt(tmp_path, study_home, mode):
    from test_workbench_3_0 import op, seed

    entry = seed(tmp_path)
    op(tmp_path, "accept", proposal_id=entry["proposal_id"])
    if mode == "serve":
        from test_derivation import accept

        op(tmp_path, "milestone", action="create", milestone_id="R0")
        accept(
            tmp_path,
            kind="grid",
            grid=[
                dict(id="Fig1", title="Body", panels=["Fig1a", "Fig1c"]),
                dict(id="R1", title="Controls", panels=["Fig1b"]),
            ],
        )
    subprocess.run([sys.executable, "-B", __file__, mode, str(tmp_path)], check=True, timeout=100)


def exercise(mode, path):
    from sciplot_core.study import mcp
    from sciplot_core.plot_backends.managed import Renderer
    from test_study_workbench import request, running

    assert "PyQt6" not in sys.modules
    if mode == "cli":
        from sciplot_core.cli import main

        job = dict(op="propose", kind="adjust", panel="Fig1a", patch={"panel.size": "90x55"})
        assert main(["study", str(path), "--request", json.dumps(job), "--json"]) == 0
    elif mode == "serve":
        from sciplot_core.study.server import Sidecar
        from sciplot_core.study import daemon

        with Sidecar(path, token="test-only") as isolated:
            assert isolated.focus_review(str(path), panel="Fig1a")["ok"]
            assert isolated.server_address[0] == daemon.HOST
        with running(path) as server:

            def fetch(job):
                route, data = job
                with request(server, route, data) as response:
                    assert response.status == 200
                    raw = response.read()
                    if "viewport" in route:
                        assert raw.startswith(b"\x89PNG")
                        return raw
                    return json.loads(raw)

            state = fetch(("state", None))
            base = dict(
                base_generation=state["generation"], base_grid_hash=state["grid_hash"], group="Fig1"
            )
            base["base_grid_hash"] = fetch(
                ("plate", dict(**base, cells=[dict(kind="panel", panel="Fig1a", col=0, row=0)]))
            )["grid_hash"]
            jobs = [
                ("state", None),
                ("plate/export", base),
                ("export", dict(formats=["pdf", "tiff"])),
            ] + [(f"pdf/Fig1a.pdf?viewport=2400,2200,{i},0,600,550", None) for i in (0, 50, 200, 0)]
            with ThreadPoolExecutor(6) as pool:
                results = list(pool.map(fetch, jobs))
            assert results[-1] == results[-4]
            assert (Path(results[2]["path"]) / "plates/Figure1.tiff").is_file()
            kit = fetch(("export_rebuttal", dict(compare_milestone="R0", compare_panels=["Fig1a"])))
            assert (Path(kit["path"]) / "comparisons/Fig1a.png").is_file()
            assert kit["panels"] == 1 and results[2]["panels"] == 2
    else:
        with Renderer() as worker:

            def tile(x):
                return mcp.call(
                    path,
                    worker,
                    dict(
                        name="sciplot_app",
                        arguments=dict(
                            paper=str(path),
                            action="pdf_view",
                            panel="Fig1a",
                            viewport=[1200, 1100, x, 0, 200, 200],
                        ),
                    ),
                )

            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(tile, [0, 40, 80, 0]))
            assert all(not r.get("isError") and "data:image/png" in str(r) for r in results), (
                results
            )
            assert results[0] == results[-1]
            created = mcp.call(
                path,
                worker,
                dict(
                    name="sciplot_study_propose",
                    arguments=dict(
                        kind="adjust",
                        panel="Fig1a",
                        patch={"panel.size": "90x55"},
                        return_preview=True,
                    ),
                ),
            )
            assert not created["isError"] and created["content"][-1]["type"] == "image", created
            key = created["structuredContent"]["proposal_id"]
            repeated = mcp.call(
                path, worker, dict(name="sciplot_proposal_preview", arguments=dict(proposal_id=key))
            )
            assert repeated["content"][-1] == created["content"][-1]
            (path / "prepared" / "xyz.csv").write_text("X,Y,Z\n1,2,3\n2,3,4\n")
            point = dict(
                name="Fig3a", rule_id="scatter_3d", source="prepared/xyz.csv", x=0, y=1, z=2
            )
            spatial = mcp.call(
                path,
                worker,
                dict(
                    name="sciplot_study_propose",
                    arguments=dict(kind="create", figures=[point], return_preview=True),
                ),
            )
            assert not spatial["isError"] and spatial["content"][-1]["type"] == "image", spatial
    assert not {m.split(".")[0] for m in sys.modules} & {"PyQt6", "veusz"}


if __name__ == "__main__":
    exercise(sys.argv[1], Path(sys.argv[2]))
