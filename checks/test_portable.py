"""Offline single-project handoffs through the same CLI as routine chart work."""

import json
from pathlib import Path
import os
import subprocess

from sciplot_core.current import project

CLI = Path(os.environ.get("SCIPLOT_TEST_COMMAND", Path(__file__).resolve().parents[1] / "sciplot"))


def command(root, *args, request=None, failure=None):
    home = root / "empty-home"
    home.mkdir(exist_ok=True)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "TMPDIR": str(root)}
    if (CLI.parents[2] / "INSTALL.json").is_file():
        env.update(
            PYTHONHOME="/missing-python",
            PYTHONPATH=str(home),
            QT_PLUGIN_PATH="/missing-platforms",
            SCIPLOT_VEUSZ_ROOT="/missing-veusz",
            SCIPLOT_RUNTIME_REPO="/missing-repository",
        )
    p = subprocess.run(
        [CLI, *args, "--json", *(["--request", "-"] if request is not None else [])],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
        input=json.dumps(request) if request else None,
    )
    assert p.stdout, p.stderr[-800:]
    reply = json.loads(p.stdout)
    assert (p.returncode == 0) == reply["ok"] == (failure is None), str(reply)[:480]
    assert reply.get("reason_code") == failure, reply
    return reply


def study(root, op, failure=None, **options):
    return command(root, "study", root, request=dict(op=op, **options), failure=failure)


def test_portable_lifecycle_without_original_inputs(tmp_path):
    from zipfile import ZipFile

    root = tmp_path / "study"
    root.mkdir()
    assert command(root, "doctor")["status"] == "ready"
    study(root, "init")
    source = root / "prepared/curves.csv"
    source.write_text("Strain (%),Tensile stress (MPa)\n0,0\n1,4\n2,6\n")
    req = dict(rule_id="tensile_curve", source="prepared/curves.csv", x=0, y=1)
    p = study(
        root, "propose", kind="create", figures=[dict(req, name="Fig1a"), dict(req, name="Fig1b")]
    )
    assert not (root / "Paper.sciplot").exists()
    study(root, "accept", proposal_id=p["proposal_id"])
    bundle = Path(study(root, "export", archive=True)["path"])
    with ZipFile(bundle) as archive:
        (name,) = [n for n in archive.namelist() if n.endswith("Paper.sciplot")]
        assert archive.read(name) == (root / "Paper.sciplot").read_bytes()
    source.unlink()
    root = root.rename(tmp_path / "moved")
    before = (root / "Paper.sciplot").read_bytes()
    doc, gen = project.unpack(before)
    for f in doc["figures"]:
        row = study(root, "inspect", panel=f["name"], full=True)
        assert (
            row["generation"] == gen
            and row["figure_spec"] == f["spec"]
            and row["datasets"] == f["datasets"]
        )
        assert row["declaration"] == f["declaration"]
    assert (root / "Paper.sciplot").read_bytes() == before


def test_retired_commands_rejected_without_side_effects(tmp_path):
    for action in "ai create open samples bind impact revise remember intent export deliver manuscript check-workbook verify".split():
        command(tmp_path, action, failure="invalid_arguments")
    assert not list(tmp_path.glob("*.sciplot"))


def test_checksum_and_envelope_rejection(tmp_path):
    study(tmp_path, "init")
    file = tmp_path / "Paper.sciplot"
    valid = project.pack(project.new())[0]
    for data in (valid[:-1], valid + b"!", b"SciPlot\x00v3\n" + valid[11:]):
        file.write_bytes(data)
        study(tmp_path, "brief", failure="invalid_request")
        assert file.read_bytes() == data


def test_xls_diagnostics_do_not_break_machine_receipts(tmp_path):
    # A single-sheet BIFF2 file is enough to exercise the reader's on_demand
    # fallback, which writes two diagnostic lines even on a successful save.
    from struct import pack

    def record(tag, payload=b""):
        return pack("<HH", tag, len(payload)) + payload

    raw = record(9, pack("<HH", 2, 0x10)) + record(0x42, pack("<H", 1252))
    raw += record(0, pack("<4H", 0, 4, 0, 2))
    for row, pair in enumerate([("Strain", "Tensile stress"), (0, 0), (1, 11), (2, 8)]):
        for col, value in enumerate(pair):
            cell = pack("<HH3x", row, col)
            if isinstance(value, str):
                raw += record(4, cell + bytes([len(value)]) + value.encode("ascii"))
            else:
                raw += record(3, cell + pack("<d", value))
    study(tmp_path, "init")
    source = tmp_path / "prepared/measurements.xls"
    source.write_bytes(raw + record(10))
    fig = dict(
        source="prepared/measurements.xls",
        rule_id="tensile_curve",
        name="Fig1a",
        sample_id="A",
        x="Strain",
    )
    study(
        tmp_path,
        "propose",
        kind="create",
        figures=[dict(fig, y="missing")],
        failure="invalid_request",
    )
    proposal = study(tmp_path, "propose", kind="create", figures=[dict(fig, y="Tensile stress")])
    study(tmp_path, "accept", proposal_id=proposal["proposal_id"])
    assert study(tmp_path, "brief")["generation"] == project.read(tmp_path / "Paper.sciplot")[1]
