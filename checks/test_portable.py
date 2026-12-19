"""Offline single-project handoffs through the same CLI as routine chart work."""

from hashlib import sha256
import json
from pathlib import Path
import os
import subprocess

import pytest
from sciplot_core.current import manuscript, project, service
from sciplot_core.current.snapshot import DeliveryError, PROJECT_FILE

CLI = Path(
    os.environ.get(
        "SCIPLOT_TEST_COMMAND", Path(__file__).resolve().parents[1] / "sciplot"
    )
)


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


def hashes(root):
    return {
        str(p.relative_to(root)): sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def source_data(tmp_path):
    src = tmp_path / "measurements.csv"
    src.write_text("Strain,Tensile stress\n0,0\n1,11\n2,8\n")
    return dict(source=str(src), x=0, y=1, rule_id="tensile_curve", sample_id="A")


def test_portable_lifecycle_without_checkout_or_original_inputs(tmp_path):
    report = command(tmp_path, "doctor")
    if (CLI.parents[2] / "INSTALL.json").is_file():
        assert report["runtime"]["mode"] == "bundled"
        assert report["runtime"]["backend"] == "offscreen"
        assert Path(report["python"]).is_relative_to(CLI.resolve().parents[2])
        assert report["runtime"]["native_loaded"] > 0
    src = source_data(tmp_path)
    first = tmp_path / "first"
    built = command(
        tmp_path,
        "create",
        "--publish-to",
        first,
        request=dict(figures=[dict(src, name=k) for k in ("Fig1a", "Fig1b")]),
    )
    assert built["verified"] == 2 and not list(tmp_path.glob("*.sciplot"))
    assert built["producer"]["package_sha256"] == report["package_sha256"]
    Path(src["source"]).rename(tmp_path / "unavailable.csv")
    moved = first.rename(tmp_path / "移动 成品")
    prepared = hashes(moved)
    index = command(tmp_path, "open", moved, "--scope", "index")
    assert index["release"]["manifest_sha256"] == built["manifest_sha256"]
    assert command(tmp_path, "verify", moved)["manifest_pinned"] is False
    command(
        tmp_path,
        "verify",
        moved,
        "--manifest-sha256",
        "0" * 64,
        failure="delivery_mismatch",
    )
    assert len(command(tmp_path, "samples", moved)["entries"]) == 2
    pid = index["figures"][0]["plot_id"]
    request = dict(
        mode="plan",
        expected_generation=index["generation"],
        steps=[
            dict(
                op="intent",
                plot_id=pid,
                target_id="layer:response:0",
                property="style.line.width_pt",
                value=1.01,
            )
        ],
    )
    for target in (moved, moved / PROJECT_FILE):
        command(tmp_path, "revise", target, request=request, failure="invalid_request")
    for invalid in (moved / "nested", tmp_path / "new.sciplot"):
        command(
            tmp_path,
            "revise",
            moved,
            "--publish-to",
            invalid,
            request=request,
            failure="invalid_request",
        )
    second = tmp_path / "second"
    plan = command(tmp_path, "revise", moved, "--publish-to", second, request=request)
    assert (
        plan["delivery"]["reused"] == ["Fig1b"]
        and PROJECT_FILE in plan["delivery"]["shared"]
    )
    assert not second.exists()
    sealed = plan["apply_request"]
    command(
        tmp_path,
        "revise",
        moved,
        request=dict(sealed, publish_to=str(tmp_path / "swapped")),
        failure="project_conflict",
    )
    created = command(tmp_path, "revise", moved, request=sealed)
    assert created["render"] == dict(panels=1, worker_starts=1)
    assert created["generation"] == plan["proposed_generation"]
    assert created["actions"] == dict(Fig1a="presentation", Fig1b="reused")
    assert hashes(moved) == prepared
    final = hashes(second)
    replay = command(
        tmp_path, "revise", moved, request=sealed, failure="project_conflict"
    )
    assert (
        replay["state"] == "already_current"
        and replay["manifest_sha256"] == created["manifest_sha256"]
    )
    assert hashes(second) == final
    snapshot = second / PROJECT_FILE
    saved = snapshot.read_bytes()
    snapshot.write_bytes((moved / PROJECT_FILE).read_bytes())
    command(tmp_path, "open", second, failure="delivery_mismatch")
    snapshot.write_bytes(saved)
    csv = second / "data/Fig1a.csv"
    old = csv.read_bytes()
    csv.write_bytes(old + b"more")
    command(tmp_path, "revise", moved, request=sealed, failure="delivery_mismatch")
    error = command(tmp_path, "verify", second, failure="delivery_mismatch")
    assert error["issues"] == [dict(file="data/Fig1a.csv", issue="file_mismatch")]
    csv.write_bytes(old)
    moved.rename(tmp_path / "outside")
    verified = command(
        tmp_path, "verify", second, "--manifest-sha256", created["manifest_sha256"]
    )
    assert verified["verified"] == 2 and verified["manifest_pinned"] is True
    assert verified["producer"] == created["producer"] and hashes(second) == final
    assert not list(tmp_path.glob(".sciplot-*"))


def test_append_isolated_and_loose_file_coexist(tmp_path):
    series = source_data(tmp_path)
    loose = tmp_path / "loose.sciplot"
    state = service.create(dict(series, project_file=loose, name="Fig1a"))
    before = loose.read_bytes()
    draft = tmp_path / "draft"
    packaged = manuscript.run(
        loose, publish_to=draft, expected_generation=state["generation"]
    )
    assert (draft / PROJECT_FILE).read_bytes() == before
    again = service.create(
        dict(
            series,
            append_to=draft,
            name="Fig1b",
            publish_to=tmp_path / "both",
            expected_generation=packaged["generation"],
        )
    )
    assert again["actions"] == dict(Fig1a="reused", Fig1b="added")
    assert manuscript.verify_release(tmp_path / "both")["verified"] == 2
    assert manuscript.verify_release(draft)["verified"] == 1
    assert loose.read_bytes() == before
    assert service.inspect(tmp_path / "both", index=True)["figure_count"] == 2


@pytest.mark.parametrize("failure", ["abort", "tamper", "occupied", "concurrent"])
def test_no_partial_or_crossed_publication(tmp_path, monkeypatch, failure):
    src = tmp_path / "base.sciplot"
    initial = service.create(
        dict(source_data(tmp_path), name="Fig1a", project_file=src)
    )
    target = tmp_path / "out"
    original = src.read_bytes()
    first = manuscript.journal.write

    def interrupt(stage, *args):
        assert (stage / PROJECT_FILE).is_file() and not target.exists()
        if failure == "abort":
            raise KeyboardInterrupt
        if failure == "tamper":
            # A valid but different snapshot must not be published with these figures.
            doc, _ = project.read(stage / PROJECT_FILE)
            doc["project_id"] = "a" * 32
            (stage / PROJECT_FILE).write_bytes(project.pack(doc)[0])
        if failure == "occupied":
            target.mkdir()
            (target / "other").write_text("not ours")
        if failure == "concurrent":
            edit = dict(
                mode="plan",
                plot_id=initial["plot_id"],
                target_id="layer:response:0",
                property="style.line.width_pt",
                value=1.07,
            )
            service.intent(src, service.intent(src, edit)["apply_request"])
        return first(stage, *args)

    monkeypatch.setattr(manuscript.journal, "write", interrupt)
    error = dict(
        abort=KeyboardInterrupt,
        tamper=DeliveryError,
        occupied=FileExistsError,
        concurrent=project.Conflict,
    )[failure]
    with pytest.raises(error):
        manuscript.run(
            src, publish_to=target, expected_generation=initial["generation"]
        )
    assert (src.read_bytes() == original) == (failure != "concurrent")
    if failure == "occupied":
        assert (target / "other").read_text() == "not ours" and len(
            list(target.iterdir())
        ) == 1
    else:
        assert not target.exists()
    assert not list(tmp_path.glob(".sciplot-*"))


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
    source = tmp_path / "measurements.xls"
    source.write_bytes(raw + record(10))
    project_file = tmp_path / "imported.sciplot"
    args = [
        "create",
        source,
        "--project-file",
        project_file,
        "--rule",
        "tensile_curve",
        "--name",
        "Fig1a",
        "--sample-id",
        "A",
        "--x",
        "Strain",
        "--y",
    ]
    command(tmp_path, *args, "missing", failure="invalid_request")
    assert not project_file.exists()
    response = command(tmp_path, *args, "Tensile stress")
    assert response["generation"] == project.read(project_file)[1]


def test_first_revision_lists_outputs_and_preserves_custom_handoffs(tmp_path):
    path, first = tmp_path / "loose.sciplot", tmp_path / "first"
    made = service.create(dict(source_data(tmp_path), name="Fig1a", project_file=path))
    steps = [
        dict(
            op="intent",
            plot_id=made["plot_id"],
            target_id="layer:response:0",
            property="style.line.width_pt",
            value=1.1,
        )
    ]
    req = dict(mode="plan", expected_generation=made["generation"], steps=steps)
    plan = command(tmp_path, "revise", path, "--publish-to", first, request=req)
    delivery = plan["delivery"]
    assert delivery["baseline_sha256"] is None and not delivery["reused"]
    assert [(e["panel"], e["action"]) for e in delivery["affected"]] == [
        ("Fig1a", "added")
    ]
    assert not first.exists()
    reply = command(tmp_path, "revise", path, request=plan["apply_request"])
    assert reply["verified"] == 1 and reply["actions"] == {"Fig1a": "added"}
    assert set(hashes(first)) == set(delivery["shared"]) | set(
        delivery["affected"][0]["files"].values()
    )
    config = tmp_path / "custom.json"
    config.write_text(
        json.dumps(
            dict(
                projects=[dict(file=path.name, project_id=made["project_id"])],
                titles=dict(Fig1a="Specimen A"),
            )
        )
    )
    old = manuscript.run(config, tmp_path / "custom")
    baseline = dict(directory=old["delivery"], manifest_sha256=old["manifest_sha256"])
    target = tmp_path / "dropped-title"
    command(
        tmp_path,
        "revise",
        path,
        "--publish-to",
        target,
        request=dict(req, baseline=baseline),
        failure="invalid_request",
    )
    command(
        tmp_path,
        "manuscript",
        "--request",
        path,
        "--publish-to",
        target,
        "--since",
        old["delivery"],
        "--manifest-sha256",
        old["manifest_sha256"],
        failure="invalid_request",
    )
    assert not target.exists() and project.read(path)[1] == made["generation"]
